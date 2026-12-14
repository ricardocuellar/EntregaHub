from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.db import close_old_connections, connection
from django.db.models.deletion import ProtectedError
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from accounts.models import User
from deliveries.models import Comment, DeliveryVersion
from deliveries.services import submit_review
from deliveries.test_versions import VersionFixtures
from projects.models import Membership


class SubmissionTests(VersionFixtures, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_fixtures()

    def url(self, version):
        return f'/api/versions/{version.pk}/submit-review/'

    def submit(self, version, body=None):
        options = {'HTTP_X_CSRFTOKEN': self.token, 'data': '', 'content_type': 'application/json'}
        if body is not None:
            options.update(data=body, content_type='application/json')
        return self.client.post(self.url(version), **options)

    def test_server_metadata_repeat_visibility_and_open_review_blocks_upload(self):
        version = self.fixture_version('borrador')
        Comment.objects.create(version=version, author=self.admin, text='Solo equipo', is_internal=True)
        before_files = self.file_snapshot()
        self.authenticate(self.client_user)
        self.assertEqual(self.client.get(self.detail_url(version)).status_code, 404)
        self.authenticate(self.collaborator)
        self.assertEqual(self.client.post(self.url(version), data='', content_type='application/json').status_code, 403)
        before = timezone.now()
        response = self.submit(version)
        self.assertEqual(response.status_code, 200)
        version.refresh_from_db()
        self.assertEqual(version.submitted_by_id, self.collaborator.pk)
        self.assertLessEqual(before, version.submitted_at)
        self.assertLessEqual(version.submitted_at, timezone.now())
        self.assertEqual(response.json()['submitted_by'], str(self.collaborator.pk))
        self.assertEqual(response.json()['status'], 'en_revision')
        self.assertIn('no-store', response['Cache-Control'])
        self.authenticate(self.admin)
        self.assertEqual(self.submit(version).json(), response.json())
        self.assertEqual(self.post().status_code, 409)
        self.assertEqual(self.file_snapshot(), before_files)
        self.authenticate(self.client_user)
        self.assertEqual(self.client.get(self.detail_url(version)).status_code, 200)
        self.assertEqual(self.client.get(f'/api/versions/{version.pk}/comments/').json()['count'], 0)
        dashboard = self.client.get('/api/dashboard/').json()
        events = [r for r in dashboard['activity']['results'] if r['kind'] == 'submission']
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['actor'], str(self.collaborator.pk))
        self.assertEqual(events[0]['created_at'], response.json()['submitted_at'])

    def test_closed_and_legacy_states_never_get_retroactive_metadata(self):
        self.authenticate(self.admin)
        for number, state in enumerate(['en_revision', 'cambios_solicitados', 'aprobada'], 1):
            version = self.fixture_version(state, number=number)
            original = DeliveryVersion.objects.filter(pk=version.pk).values().get()
            self.assertEqual(self.submit(version).status_code, 200 if state == 'en_revision' else 409)
            self.assertEqual(DeliveryVersion.objects.filter(pk=version.pk).values().get(), original)
            self.assertIsNone(self.client.get(self.detail_url(version)).json()['submitted_at'])
        activity = self.client.get('/api/dashboard/').json()['activity']['results']
        self.assertFalse(any(r['kind'] == 'submission' for r in activity))

    def test_partial_legacy_metadata_produces_no_submission_activity(self):
        version = self.fixture_version('en_revision')
        self.authenticate(self.admin)
        for actor, date in [(self.collaborator, None), (None, timezone.now())]:
            DeliveryVersion.objects.filter(pk=version.pk).update(submitted_by=actor, submitted_at=date)
            before = self.client.get(self.detail_url(version)).json()
            self.assertEqual(self.submit(version).json(), before)
            activity = self.client.get('/api/dashboard/').json()['activity']['results']
            self.assertFalse(any(row['kind'] == 'submission' for row in activity))
        DeliveryVersion.objects.filter(pk=version.pk).update(submitted_by=self.collaborator)
        with self.assertRaises(ProtectedError):
            self.collaborator.delete()

    def test_inactive_actor_and_global_admin(self):
        version = self.fixture_version('borrador', deliverable=self.foreign_deliverable)
        self.authenticate(self.collaborator)
        self.assertEqual(self.submit(version).status_code, 404)
        self.authenticate(self.admin)
        User.objects.filter(pk=self.admin.pk).update(is_active=False)
        self.assertEqual(self.submit(version).status_code, 403)
        version.refresh_from_db()
        self.assertIsNone(version.submitted_at)
        User.objects.filter(pk=self.admin.pk).update(is_active=True)
        self.assertEqual(self.submit(version).status_code, 200)

    def test_roles_assignments_and_empty_body(self):
        version = self.fixture_version('borrador')
        self.assertEqual(self.client.post(self.url(version), data='', content_type='application/json').status_code, 403)
        for user, status in [(self.client_user, 403), (self.outsider, 404)]:
            self.authenticate(user)
            self.assertEqual(self.submit(version).status_code, status)
        self.authenticate(self.collaborator)
        for body in ['{}', '{"status":"en_revision"}', '{"submitted_by":null}',
                     '{"submitted_at":null}', '[]', 'null']:
            self.assertEqual(self.submit(version, body).status_code, 400)
        Membership.objects.filter(user=self.collaborator).delete()
        self.assertEqual(self.submit(version).status_code, 404)
        self.authenticate(self.admin)
        self.assertEqual(self.submit(version).status_code, 200)

    def test_revalidates_actor_and_assignment_inside_transaction(self):
        version = self.fixture_version('borrador')
        self.authenticate(self.collaborator)
        for change in ['assignment', 'active', 'role']:
            def revoke(*, version, user):
                if change == 'assignment':
                    Membership.objects.filter(user=user).delete()
                elif change == 'active':
                    User.objects.filter(pk=user.pk).update(is_active=False)
                else:
                    User.objects.filter(pk=user.pk).update(role=User.Role.CLIENT)
                return submit_review(version=version, user=user)
            with patch('deliveries.services.submit_review', side_effect=revoke):
                self.assertEqual(self.submit(version).status_code, 404)
            User.objects.filter(pk=self.collaborator.pk).update(is_active=True, role=User.Role.COLLABORATOR)
            Membership.objects.get_or_create(project=self.project, user=self.collaborator)
        version.refresh_from_db()
        self.assertEqual(version.status, 'borrador')
        self.assertIsNone(version.submitted_at)


class ConcurrentSubmissionTests(VersionFixtures, TransactionTestCase):
    def test_simultaneous_submissions_keep_first_actor_and_time(self):
        self.create_fixtures()
        version = self.fixture_version('borrador')
        clients = []
        for user in [self.admin, self.collaborator]:
            self.authenticate(user)
            clients.append((self.client, self.token))
        barrier = Barrier(2)

        def submit(index):
            close_old_connections()
            try:
                with connection.cursor() as cursor:
                    cursor.execute('SELECT pg_backend_pid()')
                    pid = cursor.fetchone()[0]
                locks = []
                def synchronize(execute, sql, params, many, context):
                    if 'FOR UPDATE' in sql:
                        locks.append(sql)
                        if 'FROM "projects_project"' in sql and 'FROM "deliveries_deliverable"' not in sql:
                            barrier.wait(timeout=15)
                    return execute(sql, params, many, context)
                with connection.execute_wrapper(synchronize):
                    client, token = clients[index]
                    response = client.post(f'/api/versions/{version.pk}/submit-review/', data='', content_type='application/json', HTTP_X_CSRFTOKEN=token)
                return pid, response.status_code, response.json(), locks
            finally:
                connection.close()
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(submit, range(2)))
        self.assertEqual(len({r[0] for r in results}), 2)
        self.assertEqual([r[1] for r in results], [200, 200])
        self.assertEqual(results[0][2], results[1][2])
        for result in results:
            self.assertEqual(len(result[3]), 4)
            for sql, table in zip(result[3], ['projects_project', 'accounts_user', 'deliveries_deliverable', 'deliveries_deliveryversion']):
                self.assertIn(f'FROM "{table}"', sql)
        version.refresh_from_db()
        self.assertIn(str(version.submitted_by_id), [str(self.admin.pk), str(self.collaborator.pk)])
