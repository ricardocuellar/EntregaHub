from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.db import DatabaseError, close_old_connections, connection
from django.test import TransactionTestCase

from deliveries.models import DeliveryVersion
from deliveries.test_versions import VersionFixtures, pdf_bytes, pdf_upload


class VersionTransactionTests(VersionFixtures, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.assertEqual(connection.vendor, 'postgresql')
        self.create_fixtures()

    def test_simultaneous_uploads_use_independent_connections_and_one_conflicts(self):
        clients, tokens = [], []
        for _ in range(2):
            self.authenticate(self.collaborator)
            clients.append(self.client)
            tokens.append(self.token)
        ready = Barrier(2)

        def upload(index):
            close_old_connections()
            try:
                with connection.cursor() as cursor:
                    cursor.execute('SELECT pg_backend_pid()')
                    backend_pid = cursor.fetchone()[0]
                locks = []

                def synchronize(execute, sql, params, many, context):
                    if 'FOR UPDATE' in sql:
                        locks.append(sql)
                        if 'FROM "projects_project"' in sql and 'FROM "deliveries_deliverable"' not in sql:
                            # Both requests reached the transaction before either
                            # acquires its first row lock. Separate DB connections.
                            ready.wait(timeout=15)
                    return execute(sql, params, many, context)

                with connection.execute_wrapper(synchronize):
                    response = clients[index].post(self.versions_url(), {
                        'pdf': pdf_upload(pdf_bytes(width=72 + index)),
                    }, HTTP_X_CSRFTOKEN=tokens[index])
                return index, backend_pid, response.status_code, response.json(), locks
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(upload, index) for index in range(2)]
            results = [future.result(timeout=30) for future in futures]
        self.assertEqual(len({row[1] for row in results}), 2)
        self.assertEqual(sorted(row[2] for row in results), [201, 409])
        for row in results:
            self.assertTrue(any('FROM "deliveries_deliverable"' in sql for sql in row[4]))
        accepted = next(row for row in results if row[2] == 201)
        version = DeliveryVersion.objects.get()
        self.assertEqual(str(version.pk), accepted[3]['id'])
        self.assertEqual(version.number, 1)
        self.assertEqual(version.status, 'borrador')
        self.assertEqual(version.author_id, self.collaborator.pk)
        self.assertEqual(self.file_snapshot(), {version.pdf.name: pdf_bytes(width=72 + accepted[0])})
        self.assertEqual(DeliveryVersion.objects.filter(status__in=['borrador', 'en_revision']).count(), 1)
        self.assertEqual(clients[accepted[0]].post(self.versions_url(), {'pdf': pdf_upload()},
                                                 HTTP_X_CSRFTOKEN=tokens[accepted[0]]).status_code, 409)
        self.assertEqual(DeliveryVersion.objects.count(), 1)

    def test_failure_on_transaction_commit_rolls_back_and_cleans_attempt_file(self):
        previous = self.fixture_version('aprobada')
        before = self.file_snapshot()
        self.authenticate(self.collaborator)
        with patch.object(connection, 'commit', side_effect=DatabaseError('fallo de commit')) as commit:
            response = self.post()
        commit.assert_called_once()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(list(DeliveryVersion.objects.values_list('pk', flat=True)), [previous.pk])
        self.assertEqual(self.file_snapshot(), before)
        self.assertEqual(self.post().status_code, 201)
        self.assertEqual(list(DeliveryVersion.objects.values_list('number', flat=True)), [1, 2])

    def test_commit_failure_with_first_upload_leaves_no_version_or_file(self):
        self.authenticate(self.admin)
        with patch.object(connection, 'commit', side_effect=DatabaseError('fallo de commit')):
            self.assertEqual(self.post().status_code, 503)
        self.assertFalse(DeliveryVersion.objects.exists())
        self.assertEqual(self.file_snapshot(), {})
