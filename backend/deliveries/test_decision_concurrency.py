import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.db import DatabaseError, close_old_connections, connection
from django.test import TransactionTestCase

from accounts.models import User
from deliveries import services
from deliveries.models import Decision, DeliveryVersion
from deliveries.test_versions import VersionFixtures
from projects.models import Membership


class DecisionTransactionTests(VersionFixtures, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.assertEqual(connection.vendor, 'postgresql')
        self.create_fixtures()

    def decide(self, version, key, action='aprobar'):
        return self.client.post(f'/api/versions/{version.pk}/decisions/', {
            'action': action, 'request_id': str(key),
        }, content_type='application/json', HTTP_X_CSRFTOKEN=self.token)

    def race(self, versions, actors, keys, actions):
        clients = []
        for actor in actors:
            self.authenticate(actor)
            clients.append((self.client, self.token))
        files = self.file_snapshot()
        ready = Barrier(2)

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
                            self.assertIn('FROM "projects_project"', sql)
                            # Before execute: neither request holds its first row
                            # lock while waiting for the other at this barrier.
                            ready.wait(timeout=15)
                    return execute(sql, params, many, context)

                client, token = clients[index]
                with connection.execute_wrapper(synchronize):
                    response = client.post(f'/api/versions/{versions[index].pk}/decisions/', {
                        'action': actions[index], 'request_id': str(keys[index]),
                    }, content_type='application/json', HTTP_X_CSRFTOKEN=token)
                self.assertIn('no-store', response['Cache-Control'])
                return pid, response.status_code, response.json(), locks
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(run, index) for index in range(2)]
            results = [future.result(timeout=30) for future in futures]
        self.assertEqual(len({row[0] for row in results}), 2)
        for row in results:
            self.assertEqual(len(row[3]), 4)
            for sql, table in zip(row[3], ['projects_project', 'accounts_user',
                                         'deliveries_deliverable', 'deliveries_deliveryversion']):
                self.assertIn(f'FROM "{table}"', sql)
        self.assertEqual(self.file_snapshot(), files)
        return results

    def assert_single_effect(self, results):
        accepted = next(row[2] for row in results if row[1] == 201)
        decision = Decision.objects.get()
        self.assertEqual(str(decision.pk), accepted['id'])
        self.assertEqual(str(decision.actor_id), accepted['actor'])
        self.assertEqual(str(decision.version_id), accepted['version'])
        self.assertEqual(str(decision.request_id), accepted['request_id'])
        self.assertEqual(decision.action, accepted['action'])
        version = DeliveryVersion.objects.get(pk=decision.version_id)
        self.assertEqual(version.status, 'aprobada' if decision.action == 'aprobar' else 'cambios_solicitados')
        response = self.client.get('/api/dashboard/')
        self.assertEqual(response.status_code, 200)
        events = [row for row in response.json()['activity']['results'] if row['kind'] == 'decision']
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['id'], accepted['id'])
        self.assertEqual(events[0]['version'], accepted['version'])
        self.assertEqual(events[0]['actor'], accepted['actor'])
        self.assertEqual(events[0]['created_at'], accepted['created_at'])
        return decision

    def test_distinct_clients_and_keys_incompatible_actions_first_wins(self):
        version = self.fixture_version('en_revision')
        second = User.objects.create_user(username='segundo', password=self.password, role=User.Role.CLIENT,
                                         organization=self.organization)
        Membership.objects.create(project=self.project, user=second)
        results = self.race([version] * 2, [self.client_user, second], [uuid.uuid4(), uuid.uuid4()],
                            ['aprobar', 'solicitar_cambios'])
        self.assertEqual(sorted(row[1] for row in results), [201, 409])
        decision = self.assert_single_effect(results)
        # A fresh key cannot repeat even the winning action on a closed review.
        self.assertEqual(self.decide(version, uuid.uuid4(), decision.action).status_code, 409)
        self.assert_single_effect(results)

    def test_same_actor_key_version_and_action_create_then_replay(self):
        version = self.fixture_version('en_revision')
        key = uuid.uuid4()
        results = self.race([version] * 2, [self.client_user] * 2, [key] * 2, ['aprobar'] * 2)
        self.assertEqual(sorted(row[1] for row in results), [200, 201])
        self.assertEqual(results[0][2], results[1][2])
        self.assert_single_effect(results)

    def test_same_actor_key_different_versions_conflict(self):
        versions = [self.fixture_version('en_revision'), self.fixture_version('en_revision', number=2)]
        key = uuid.uuid4()
        results = self.race(versions, [self.client_user] * 2, [key] * 2, ['aprobar'] * 2)
        self.assertEqual(sorted(row[1] for row in results), [201, 409])
        decision = self.assert_single_effect(results)
        other = next(version for version in versions if version.pk != decision.version_id)
        other.refresh_from_db()
        self.assertEqual(other.status, 'en_revision')
        self.assertFalse(Decision.objects.filter(version=other).exists())
        self.assertEqual(self.decide(other, key).status_code, 409)

    def test_same_actor_key_different_actions_conflict(self):
        version = self.fixture_version('en_revision')
        key = uuid.uuid4()
        results = self.race([version] * 2, [self.client_user] * 2, [key] * 2,
                            ['aprobar', 'solicitar_cambios'])
        self.assertEqual(sorted(row[1] for row in results), [201, 409])
        decision = self.assert_single_effect(results)
        opposite = 'solicitar_cambios' if decision.action == 'aprobar' else 'aprobar'
        self.assertEqual(self.decide(version, key, opposite).status_code, 409)
        self.assert_single_effect(results)

    def test_accepted_key_does_not_bypass_revoked_access(self):
        version = self.fixture_version('en_revision')
        self.authenticate(self.client_user)
        key = uuid.uuid4()
        accepted = self.decide(version, key)
        self.assertEqual(accepted.status_code, 201)
        for change, expected in [('assignment', 404), ('organization', 404), ('active', 403)]:
            with self.subTest(change=change):
                if change == 'assignment':
                    Membership.objects.filter(user=self.client_user, project=self.project).delete()
                else:
                    fields = {'organization': self.other_organization} if change == 'organization' else {'is_active': False}
                    User.objects.filter(pk=self.client_user.pk).update(**fields)
                replay = self.decide(version, key)
                self.assertEqual(replay.status_code, expected)
                self.assertNotIn('id', replay.json())
                self.assertIn('no-store', replay['Cache-Control'])
                self.assertEqual(self.client.get(self.detail_url(version)).status_code, expected)
                User.objects.filter(pk=self.client_user.pk).update(is_active=True, organization=self.organization)
                Membership.objects.get_or_create(project=self.project, user=self.client_user)
        self.authenticate(self.client_user)
        self.assertEqual(self.decide(version, key).json(), accepted.json())
        self.assertEqual(Decision.objects.count(), 1)

    def test_failures_after_insert_after_status_write_and_on_commit_roll_back_both(self):
        version = self.fixture_version('en_revision')
        self.authenticate(self.client_user)
        key = uuid.uuid4()
        files = self.file_snapshot()
        original_save = DeliveryVersion.save

        def save_then_fail(row, *args, **kwargs):
            original_save(row, *args, **kwargs)
            self.assertTrue(Decision.objects.filter(version=version, request_id=key).exists())
            self.assertEqual(DeliveryVersion.objects.get(pk=version.pk).status, 'aprobada')
            raise DatabaseError('Fallo después de guardar estado')

        failures = [patch.object(DeliveryVersion, 'save', side_effect=DatabaseError('Fallo antes del estado')),
                    patch.object(DeliveryVersion, 'save', new=save_then_fail),
                    patch.object(connection, 'commit', side_effect=DatabaseError('Fallo de commit'))]
        for failure in failures:
            with failure, self.assertRaises(DatabaseError):
                self.decide(version, key)
            self.assertFalse(connection.in_atomic_block)
            self.assertFalse(connection.needs_rollback)
            self.assertFalse(Decision.objects.exists())
            version.refresh_from_db()
            self.assertEqual(version.status, 'en_revision')
            events = self.client.get('/api/dashboard/').json()['activity']['results']
            self.assertFalse(any(row['kind'] == 'decision' for row in events))
            self.assertEqual(self.file_snapshot(), files)
        self.assertEqual(self.decide(version, key).status_code, 201)
        self.assertEqual(self.decide(version, key).status_code, 200)
        self.assertEqual(Decision.objects.count(), 1)

    def test_real_integrity_error_is_recovered_outside_broken_atomic_block(self):
        version = self.fixture_version('en_revision')
        self.authenticate(self.client_user)
        key = uuid.uuid4()
        original_create = Decision.objects.create
        original_decide = services._decide_locked
        boundaries = []

        def duplicate(**kwargs):
            original_create(**kwargs)
            return original_create(**kwargs)  # PostgreSQL raises the real unique violation.

        def observe(**kwargs):
            boundaries.append((kwargs.get('recovering', False), connection.in_atomic_block,
                               connection.needs_rollback))
            return original_decide(**kwargs)

        with patch.object(Decision.objects, 'create', side_effect=duplicate), \
                patch.object(services, '_decide_locked', side_effect=observe):
            self.assertEqual(self.decide(version, key).status_code, 409)
        self.assertEqual(boundaries, [(False, False, False), (True, False, False)])
        self.assertFalse(Decision.objects.exists())
        version.refresh_from_db()
        self.assertEqual(version.status, 'en_revision')
        self.assertEqual(self.decide(version, key).status_code, 201)
        self.assertEqual(self.decide(version, key).status_code, 200)
        self.assertEqual(Decision.objects.count(), 1)
