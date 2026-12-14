import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.db import DatabaseError, IntegrityError, close_old_connections, connection, transaction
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


class ConcurrentDecisionTests(VersionFixtures, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.create_fixtures()

    def race(self, versions, actors, keys, actions):
        clients = []
        for user in actors:
            self.authenticate(user)
            clients.append((self.client, self.token))
        barrier = Barrier(2)
        def run(index):
            close_old_connections()
            try:
                with connection.cursor() as cursor:
                    cursor.execute('SELECT pg_backend_pid()')
                    pid = cursor.fetchone()[0]
                locks = []
                def synchronize(execute, sql, params, many, context):
                    if 'FOR UPDATE' in sql:
                        locks.append(sql)
                        if len(locks) == 1:
                            barrier.wait(timeout=15)
                    return execute(sql, params, many, context)
                client, token = clients[index]
                with connection.execute_wrapper(synchronize):
                    response = client.post(f'/api/versions/{versions[index].pk}/decisions/', {
                        'action': actions[index], 'request_id': str(keys[index]),
                    }, content_type='application/json', HTTP_X_CSRFTOKEN=token)
                return pid, response.status_code, response.json(), locks
            finally:
                connection.close()
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(run, range(2)))
        self.assertEqual(len({r[0] for r in results}), 2)
        for result in results:
            self.assertEqual(len(result[3]), 4)
            for sql, table in zip(result[3], ['projects_project', 'accounts_user', 'deliveries_deliverable', 'deliveries_deliveryversion']):
                self.assertIn(f'FROM "{table}"', sql)
        return results

    def test_same_key_returns_one_record_concurrently(self):
        version = self.fixture_version('en_revision')
        key = uuid.uuid4()
        results = self.race([version]*2, [self.client_user]*2, [key]*2, ['aprobar']*2)
        self.assertEqual(sorted(r[1] for r in results), [200, 201])
        self.assertEqual(results[0][2], results[1][2])
        self.assertEqual(Decision.objects.count(), 1)

    def test_distinct_clients_and_keys_incompatible_actions_first_wins(self):
        version = self.fixture_version('en_revision')
        second = User.objects.create_user(username='segundo', password=self.password, role=User.Role.CLIENT,
                                         organization=self.organization)
        Membership.objects.create(project=self.project, user=second)
        results = self.race([version]*2, [self.client_user, second], [uuid.uuid4(), uuid.uuid4()],
                            ['aprobar', 'solicitar_cambios'])
        self.assertEqual(sorted(r[1] for r in results), [201, 409])
        decision = Decision.objects.get()
        version.refresh_from_db()
        self.assertEqual(version.status, 'aprobada' if decision.action == 'aprobar' else 'cambios_solicitados')

    def test_same_key_incompatible_versions_first_wins(self):
        versions = [self.fixture_version('en_revision'), self.fixture_version('en_revision', number=2)]
        key = uuid.uuid4()
        results = self.race(versions, [self.client_user]*2, [key]*2, ['aprobar']*2)
        self.assertEqual(sorted(r[1] for r in results), [201, 409])
        self.assertEqual(Decision.objects.count(), 1)
        self.assertEqual(DeliveryVersion.objects.filter(status='en_revision').count(), 1)

    def test_same_key_incompatible_actions_first_wins(self):
        version = self.fixture_version('en_revision')
        key = uuid.uuid4()
        results = self.race([version]*2, [self.client_user]*2, [key]*2, ['aprobar', 'solicitar_cambios'])
        self.assertEqual(sorted(r[1] for r in results), [201, 409])
        self.assertEqual(Decision.objects.count(), 1)

    def test_commit_failure_rolls_back_decision_and_status(self):
        version = self.fixture_version('en_revision')
        with patch.object(connection, 'commit', side_effect=DatabaseError('Fallo de commit')):
            with self.assertRaises(DatabaseError):
                create_decision(version=version, user=self.client_user,
                                data={'action': 'aprobar', 'request_id': str(uuid.uuid4())})
        self.assertFalse(Decision.objects.exists())
        version.refresh_from_db()
        self.assertEqual(version.status, 'en_revision')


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
