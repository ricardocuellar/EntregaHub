"""Failed multipart uploads against PostgreSQL and isolated private storage."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.core.files.uploadedfile import InMemoryUploadedFile
from django.db import DatabaseError, connection
from django.test import TransactionTestCase

from deliveries.models import DeliveryVersion
from deliveries.test_versions import VersionFixtures, pdf_bytes, pdf_upload
from deliveries.validators import MAX_PDF_SIZE


class UploadFailureTests(VersionFixtures, TransactionTestCase):
    def setUp(self):
        normal_root = Path(settings.PRIVATE_FILES_ROOT).resolve()
        super().setUp()
        self.assertEqual(connection.vendor, 'postgresql')
        self.assertNotEqual(Path(self.storage.location).resolve(), normal_root)
        self.assertEqual(Path(self.storage.location), self.root)
        upload_root = self.enterContext(TemporaryDirectory())
        self.enterContext(self.settings(FILE_UPLOAD_TEMP_DIR=upload_root))
        self.create_fixtures()
        self.authenticate(self.collaborator)

    def targets(self):
        # Each subcase owns a deliverable; no prior row/file is deleted to retry.
        for state in (None, 'aprobada', 'cambios_solicitados'):
            target = self.make_deliverable(self.project)
            if state is not None:
                self.fixture_version(state, number=7, deliverable=target,
                                     content=pdf_bytes(width=144 if state == 'aprobada' else 216))
            yield state, target

    def snapshot(self):
        # Compare every column, including author/status/identity, and exact bytes.
        return list(DeliveryVersion.objects.order_by('pk').values()), self.file_snapshot()

    def assert_failed(self, response, target, before, status, fields=None):
        self.assertEqual(response.status_code, status, response.content)
        data = response.json()
        self.assertNotIsInstance(data.get('id'), str)
        if fields:
            self.assertEqual(set(data), set(fields))
            for field in fields:
                self.assertTrue(data[field])
                self.assertTrue(all(isinstance(message, str) and message for message in data[field]))
        else:
            self.assertTrue(data['detail'])
        self.assertNotIn('fallo simulado', str(data))
        self.assertNotIn(str(self.root), str(data))
        self.assertEqual(self.snapshot(), before)
        # No failed version is usable through history, detail or download.
        history = self.client.get(self.versions_url(target)).json()
        expected = [row for row in before[0] if row['deliverable_id'] == target.pk]
        self.assertEqual(history['count'], len(expected))
        self.assertEqual({row['id'] for row in history['results']},
                         {str(row['id']) for row in expected})
        for row in expected:
            detail = self.client.get(f'/api/versions/{row["id"]}/').json()
            self.assertEqual(detail['author'], str(row['author_id']))
            self.assertEqual(detail['status'], row['status'])
            download = self.client.get(detail['download_url'])
            self.assertEqual(download.status_code, 200)
            try:
                self.assertEqual(b''.join(download.streaming_content), before[1][row['pdf']])
            finally:
                download.close()

    def assert_invalid_pdf(self, content, *, name='informe.pdf', message):
        for state, target in self.targets():
            with self.subTest(previous=state):
                before = self.snapshot()
                with patch.object(self.storage, 'save', wraps=self.storage.save) as save, \
                        patch.object(self.storage, 'delete', wraps=self.storage.delete) as delete:
                    response = self.post(target, pdf=pdf_upload(content, name=name))
                self.assert_failed(response, target, before, 400, ['pdf'])
                self.assertIn(message, response.json()['pdf'][0])
                save.assert_not_called()
                delete.assert_not_called()

    def test_empty_pdf(self):
        self.assert_invalid_pdf(b'', message='archivo enviado')

    def test_more_than_ten_mib(self):
        content = pdf_bytes()
        self.assert_invalid_pdf(content + b' ' * (MAX_PDF_SIZE + 1 - len(content)), message='10 MiB')

    def test_wrong_extension(self):
        self.assert_invalid_pdf(pdf_bytes(), name='informe.txt', message='.pdf')

    def test_text_renamed_as_pdf(self):
        self.assert_invalid_pdf(b'Texto ficticio renombrado como PDF.', message='firma PDF')

    def test_malformed_structure(self):
        self.assert_invalid_pdf(b'%PDF-1.7\nEstructura rota\n%%EOF\n', message='malformado')

    def test_encrypted_pdf_cannot_be_inspected(self):
        self.assert_invalid_pdf(pdf_bytes(password='clave-ficticia'), message='cifrado')

    def test_manipulated_server_fields(self):
        forged = {'author': str(self.admin.pk), 'status': 'aprobada',
                  'number': '999', 'id': str(uuid4())}
        for state, target in self.targets():
            for fields in ({field: value} for field, value in forged.items()):
                with self.subTest(previous=state, fields=fields):
                    before = self.snapshot()
                    with patch.object(self.storage, 'save', wraps=self.storage.save) as save:
                        response = self.post(target, **fields)
                    self.assert_failed(response, target, before, 400, fields)
                    save.assert_not_called()
            before = self.snapshot()
            self.assert_failed(self.post(target, **forged), target, before, 400, forged)

    def test_storage_failure_before_writing(self):
        for state, target in self.targets():
            with self.subTest(previous=state):
                before = self.snapshot()
                with patch.object(self.storage, 'save', side_effect=OSError('fallo simulado')) as save, \
                        patch.object(self.storage, 'delete', wraps=self.storage.delete) as delete:
                    response = self.post(target)
                save.assert_called_once()
                delete.assert_not_called()
                self.assert_failed(response, target, before, 503)
                self.assert_retry(target, before)

    def test_partial_storage_write_cleans_only_attempt_file(self):
        for state, target in self.targets():
            with self.subTest(previous=state):
                before = self.snapshot()
                partial = b'%PDF-parcial'
                owned = []

                def failing_chunks(upload, *args, **kwargs):
                    yield partial
                    created = set(self.file_snapshot()) - set(before[1])
                    self.assertEqual(len(created), 1)
                    owned.extend(created)
                    raise OSError('fallo simulado')

                with patch.object(InMemoryUploadedFile, 'chunks', failing_chunks), \
                        patch.object(self.storage, 'delete', wraps=self.storage.delete) as delete:
                    response = self.post(target)
                delete.assert_called_once_with(owned[0])
                self.assert_failed(response, target, before, 503)
                self.assert_retry(target, before)

    def metadata_failure(self, stage):
        for state, target in self.targets():
            with self.subTest(previous=state, stage=stage):
                before = self.snapshot()
                saved_names, inserted_ids = [], []
                original_save = self.storage.save
                original_create = DeliveryVersion.objects.create

                def save(*args, **kwargs):
                    name = original_save(*args, **kwargs)
                    saved_names.append(name)
                    self.assertEqual((self.root / name).read_bytes(), pdf_bytes())
                    return name

                def create(**kwargs):
                    if stage == 'before_insert':
                        raise DatabaseError('fallo simulado al guardar')
                    version = original_create(**kwargs)
                    inserted_ids.append(version.pk)
                    if stage == 'after_insert':
                        raise DatabaseError('fallo simulado tras guardar')
                    return version

                with patch.object(self.storage, 'save', side_effect=save), \
                        patch.object(self.storage, 'delete', wraps=self.storage.delete) as delete, \
                        patch('deliveries.services.DeliveryVersion.objects.create', side_effect=create):
                    if stage == 'commit':
                        # Fail before PostgreSQL confirms. A lost acknowledgement
                        # after a successful COMMIT is a different, uncertain case.
                        with patch.object(connection, 'commit',
                                          side_effect=DatabaseError('fallo simulado de commit')) as commit:
                            response = self.post(target)
                        commit.assert_called_once()
                    else:
                        response = self.post(target)
                self.assertEqual(len(saved_names), 1)
                delete.assert_called_once_with(saved_names[0])
                self.assert_failed(response, target, before, 503)
                for identifier in inserted_ids:
                    self.assertEqual(self.client.get(f'/api/versions/{identifier}/').status_code, 404)
                    self.assertEqual(self.client.get(f'/api/versions/{identifier}/download/').status_code, 404)
                self.assert_retry(target, before)

    def test_metadata_save_failure(self):
        self.metadata_failure('before_insert')

    def test_failure_after_metadata_insert(self):
        self.metadata_failure('after_insert')

    def test_metadata_commit_failure(self):
        self.metadata_failure('commit')

    def assert_retry(self, target, before):
        # Recovery has no idempotency guarantee: this is a new explicit request.
        response = self.post(target)
        self.assertEqual(response.status_code, 201, response.content)
        version = DeliveryVersion.objects.get(pk=response.json()['id'])
        self.assertEqual(version.pk.version, 4)
        self.assertEqual(version.author_id, self.collaborator.pk)
        self.assertEqual(version.status, 'borrador')
        prior_numbers = [row['number'] for row in before[0] if row['deliverable_id'] == target.pk]
        self.assertGreater(version.number, max(prior_numbers, default=0))
        self.assertEqual((self.root / version.pdf.name).read_bytes(), pdf_bytes())
        self.assertEqual(list(DeliveryVersion.objects.exclude(pk=version.pk).order_by('pk').values()),
                         before[0])
        self.assertEqual({name: data for name, data in self.file_snapshot().items()
                          if name != version.pdf.name}, before[1])

    def test_conflict_retries_preserve_open_and_older_versions(self):
        for state in ('borrador', 'en_revision'):
            with self.subTest(state=state):
                target = self.make_deliverable(self.project)
                self.fixture_version('aprobada', deliverable=target, content=pdf_bytes(width=144))
                self.fixture_version(state, number=2, deliverable=target, content=pdf_bytes(width=216))
                before = self.snapshot()
                with patch.object(self.storage, 'save', wraps=self.storage.save) as save:
                    for _ in range(2):
                        self.assert_failed(self.post(target), target, before, 409)
                save.assert_not_called()
