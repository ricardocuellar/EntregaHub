import uuid
from unittest.mock import patch

from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from accounts.models import User
from deliveries.models import Decision, DeliveryVersion
from deliveries.services import create_decision
from deliveries.test_versions import VersionFixtures
from projects.models import Membership


class DecisionTests(VersionFixtures, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_fixtures()

    def url(self, version):
        return f'/api/versions/{version.pk}/decisions/'

    def decide(self, target, action='aprobar', key=None, **extra):
        return self.client.post(self.url(target), {
            'action': action, 'request_id': str(key or uuid.uuid4()), **extra,
        }, content_type='application/json', HTTP_X_CSRFTOKEN=self.token)

    def test_accept_repeat_conflicts_contract_and_activity(self):
        version = self.fixture_version('en_revision')
        files = self.file_snapshot()
        self.authenticate(self.client_user)
        key = uuid.uuid4()
        before = timezone.now()
        first = self.decide(version, key=key)
        self.assertEqual(first.status_code, 201, first.content)
        data = first.json()
        self.assertEqual(set(data), {'id', 'version', 'actor', 'actor_name', 'action', 'request_id', 'created_at'})
        decision = Decision.objects.get()
        self.assertEqual(decision.pk.version, 4)
        self.assertNotEqual(decision.pk, key)
        self.assertEqual(decision.actor, self.client_user)
        self.assertEqual(data['actor_name'], self.client_user.username)
        self.assertEqual(data['version'], str(version.pk))
        self.assertEqual(data['request_id'], str(key))
        self.assertLessEqual(before, decision.created_at)
        self.assertLessEqual(decision.created_at, timezone.now())
        self.assertIn('no-store', first['Cache-Control'])
        self.assertTrue(self.client.cookies['sessionid']['httponly'])
        repeated = self.decide(version, key=key)
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual(repeated.json(), data)
        self.assertEqual(self.decide(version).status_code, 409)
        self.assertEqual(self.decide(version, action='solicitar_cambios', key=key).status_code, 409)
        other = self.fixture_version('en_revision', number=2)
        self.assertEqual(self.decide(other, key=key).status_code, 409)
        other.refresh_from_db()
        self.assertEqual(other.status, 'en_revision')
        version.refresh_from_db()
        self.assertEqual(version.status, 'aprobada')
        self.assertEqual(Decision.objects.count(), 1)
        self.assertEqual(self.client.get(self.detail_url(version)).json()['decision'], data)
        self.assertEqual(self.client.get(self.versions_url()).json()['results'][0]['decision'], data)
        activity = self.client.get('/api/dashboard/').json()
        events = [r for r in activity['activity']['results'] if r['kind'] == 'decision']
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['id'], data['id'])
        self.assertEqual(events[0]['actor'], data['actor'])
        self.assertEqual(events[0]['created_at'], data['created_at'])
        self.assertEqual(activity['versions_by_status']['aprobada'], 1)
        self.assertEqual(self.file_snapshot(), {**files, other.pdf.name: (self.root / other.pdf.name).read_bytes()})
        with self.assertRaises(ProtectedError):
            version.delete()
        with self.assertRaises(ProtectedError):
            self.client_user.delete()
        for method in ['put', 'patch', 'delete']:
            self.assertEqual(getattr(self.client, method)(self.url(version), {}, content_type='application/json',
                             HTTP_X_CSRFTOKEN=self.token).status_code, 405)

    def test_changes_and_new_version_do_not_inherit_decision(self):
        version = self.fixture_version('en_revision')
        self.authenticate(self.client_user)
        first = self.decide(version, action='solicitar_cambios')
        self.assertEqual(first.status_code, 201)
        version.refresh_from_db()
        self.assertEqual(version.status, 'cambios_solicitados')
        self.authenticate(self.collaborator)
        next_version = self.post()
        self.assertEqual(next_version.status_code, 201)
        self.assertIsNone(next_version.json()['decision'])
        self.assertEqual(self.client.get(self.detail_url(version)).json()['decision'], first.json())

    def test_roles_csrf_active_assignments_organization_and_uuid_scope(self):
        version = self.fixture_version('en_revision')
        self.assertEqual(self.decide(version).status_code, 403)
        for user in [self.admin, self.collaborator, self.outsider]:
            self.authenticate(user)
            self.assertEqual(self.decide(version).status_code, 403)
        self.authenticate(self.client_user)
        self.assertEqual(self.client.post(self.url(version), {}, content_type='application/json').status_code, 403)
        for target in [self.fixture_version('en_revision', deliverable=self.foreign_deliverable),
                       self.fixture_version('en_revision', deliverable=self.other_deliverable),
                       self.fixture_version('borrador', number=2)]:
            self.assertEqual(self.decide(target).status_code, 404)
            # Hidden objects are resolved even for malformed JSON.
            self.assertEqual(self.client.post(self.url(target), '{', content_type='application/json',
                             HTTP_X_CSRFTOKEN=self.token).status_code, 404)
        for pk in ['1', str(uuid.uuid4())]:
            self.assertEqual(self.client.post(f'/api/versions/{pk}/decisions/', {},
                             content_type='application/json', HTTP_X_CSRFTOKEN=self.token).status_code, 404)
        Membership.objects.filter(user=self.client_user, project=self.project).delete()
        self.assertEqual(self.decide(version).status_code, 404)
        User.objects.filter(pk=self.client_user.pk).update(is_active=False)
        self.assertEqual(self.decide(version).status_code, 403)
        self.assertFalse(Decision.objects.exists())

    def test_strict_input_and_no_forged_server_fields(self):
        version = self.fixture_version('en_revision')
        self.authenticate(self.client_user)
        for field in ['id', 'actor', 'actor_name', 'author', 'version', 'status', 'created_at', 'decision']:
            self.assertEqual(self.decide(version, **{field: 'forjado'}).status_code, 400)
        for body in [{}, {'action': 'aprobar'}, {'request_id': str(uuid.uuid4())},
                     {'action': 'aprobada', 'request_id': str(uuid.uuid4())},
                     *[{'action': 'aprobar', 'request_id': value} for value in
                       [None, '', 5, 'incorrecto', str(uuid.uuid1()), '00000000-0000-0000-0000-000000000000']],
                     [], None]:
            self.assertEqual(self.client.post(self.url(version), body, content_type='application/json',
                             HTTP_X_CSRFTOKEN=self.token).status_code, 400, body)
        self.assertFalse(Decision.objects.exists())
        version.refresh_from_db()
        self.assertEqual(version.status, 'en_revision')

    def test_legacy_closed_versions_have_null_decision_and_no_activity_backfill(self):
        self.authenticate(self.client_user)
        for number, state in enumerate(['cambios_solicitados', 'aprobada'], 1):
            version = self.fixture_version(state, number=number)
            self.assertEqual(self.decide(version).status_code, 409)
            self.assertIsNone(self.client.get(self.detail_url(version)).json()['decision'])
        self.assertFalse(Decision.objects.exists())
        events = self.client.get('/api/dashboard/').json()['activity']['results']
        self.assertFalse(any(r['kind'] == 'decision' for r in events))

    def test_retry_reauthorizes_before_request_id_lookup(self):
        version = self.fixture_version('en_revision')
        self.authenticate(self.client_user)
        key = uuid.uuid4()
        self.assertEqual(self.decide(version, key=key).status_code, 201)
        for change in ['assignment', 'active', 'role', 'organization']:
            def revoke(*, version, user, data):
                if change == 'assignment':
                    Membership.objects.filter(user=user).delete()
                else:
                    field, value = {'active': ('is_active', False), 'role': ('role', User.Role.ADMIN),
                                    'organization': ('organization', self.other_organization)}[change]
                    User.objects.filter(pk=user.pk).update(**{field: value})
                return create_decision(version=version, user=user, data=data)
            with patch('deliveries.services.create_decision', side_effect=revoke):
                self.assertEqual(self.decide(version, key=key).status_code, 404)
            User.objects.filter(pk=self.client_user.pk).update(is_active=True, role=User.Role.CLIENT,
                                                            organization=self.organization)
            Membership.objects.get_or_create(project=self.project, user=self.client_user)
        self.assertEqual(self.decide(version, key=key).status_code, 200)
        self.assertEqual(Decision.objects.count(), 1)

    def test_key_is_scoped_to_actor_and_does_not_authorize(self):
        version = self.fixture_version('en_revision')
        key = uuid.uuid4()
        self.authenticate(self.client_user)
        self.assertEqual(self.decide(version, key=key).status_code, 201)
        other = User.objects.create_user(username='segundo', password=self.password, role=User.Role.CLIENT,
                                        organization=self.organization)
        Membership.objects.create(project=self.project, user=other)
        self.authenticate(other)
        self.assertEqual(self.decide(version, key=key).status_code, 409)
        next_version = self.fixture_version('en_revision', number=2)
        self.assertEqual(self.decide(next_version, key=key).status_code, 201)
        self.assertEqual(Decision.objects.count(), 2)
        Membership.objects.filter(user=other).delete()
        self.assertEqual(self.decide(next_version, key=key).status_code, 404)

    def test_constraints_and_atomic_rollback_including_real_integrity_error(self):
        version = self.fixture_version('en_revision')
        self.authenticate(self.client_user)
        original_create = Decision.objects.create
        def duplicate(**kwargs):
            original_create(**kwargs)
            return original_create(**kwargs)  # Real PostgreSQL uniqueness violation.
        with patch.object(Decision.objects, 'create', side_effect=duplicate):
            self.assertEqual(self.decide(version).status_code, 409)
        self.assertFalse(Decision.objects.exists())
        version.refresh_from_db()
        self.assertEqual(version.status, 'en_revision')
        with patch.object(DeliveryVersion, 'save', side_effect=DatabaseError('Fallo fixture')):
            with self.assertRaises(DatabaseError):
                self.decide(version)
        self.assertFalse(Decision.objects.exists())
        version.refresh_from_db()
        self.assertEqual(version.status, 'en_revision')
        key = uuid.uuid4()
        self.assertEqual(self.decide(version, key=key).status_code, 201)
        other = self.fixture_version('en_revision', number=2)
        for target, request_id in [(version, uuid.uuid4()), (other, key)]:
            with self.assertRaises(IntegrityError), transaction.atomic():
                original_create(version=target, actor=self.client_user, action='aprobar', request_id=request_id)
        self.assertEqual(Decision.objects.count(), 1)

    def test_decision_activity_keeps_client_filters_and_counts(self):
        visible = self.fixture_version('en_revision')
        hidden = self.fixture_version('borrador', number=2)
        foreign = self.fixture_version('aprobada', deliverable=self.foreign_deliverable)
        for target in [visible, hidden, foreign]:
            Decision.objects.create(version=target, actor=self.client_user, action='aprobar', request_id=uuid.uuid4())
        self.authenticate(self.client_user)
        dashboard = self.client.get('/api/dashboard/').json()
        self.assertEqual(dashboard['activity']['count'], 2)
        decisions = [r for r in dashboard['activity']['results'] if r['kind'] == 'decision']
        self.assertEqual([r['version'] for r in decisions], [str(visible.pk)])
        self.assertEqual(dashboard['deliverables_count'], 1)
        self.assertEqual(dashboard['versions_by_status']['borrador'], 0)


class DecisionMigrationTests(VersionFixtures, TransactionTestCase):
    def test_additive_migration_preserves_legacy_rows_without_backfill(self):
        from django.db.migrations.executor import MigrationExecutor
        def restore():
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
        self.addCleanup(restore)
        executor = MigrationExecutor(connection)
        executor.migrate([('deliveries', '0004_deliveryversion_submitted_at_and_more')])
        self.create_fixtures()
        versions = [self.fixture_version(state, number=n) for n, state in
                    enumerate(['cambios_solicitados', 'aprobada'], 1)]
        rows = list(DeliveryVersion.objects.order_by('pk').values())
        files = self.file_snapshot()
        executor = MigrationExecutor(connection)
        executor.migrate([('deliveries', '0005_decision')])
        self.assertEqual(list(DeliveryVersion.objects.order_by('pk').values()), rows)
        self.assertEqual(self.file_snapshot(), files)
        self.assertFalse(Decision.objects.exists())
        self.authenticate(self.client_user)
        for version in versions:
            self.assertIsNone(self.client.get(self.detail_url(version)).json()['decision'])
