from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch
from uuid import UUID, uuid4

from django.conf import settings
from django.core.exceptions import SuspiciousFileOperation
from django.core.files.base import ContentFile
from django.db import models
from django.db.migrations.writer import MigrationWriter
from django.test import SimpleTestCase
from django.utils.module_loading import import_string

from deliveries.storage import PrivateFileStorage


class PrivateFileStorageTests(SimpleTestCase):
    def setUp(self):
        self.storage = PrivateFileStorage()
        self.normal_root = Path(self.storage.location)
        self.temporary = self.enterContext(TemporaryDirectory())
        self.root = Path(self.temporary) / 'private'
        self.enterContext(self.settings(PRIVATE_FILES_ROOT=self.root))
        # Resolve an existing instance after changing the setting, before any write.
        self.assertEqual(Path(self.storage.location), self.root)
        self.assertNotEqual(self.root, self.normal_root)

    def read(self, name):
        with self.storage.open(name) as stored:
            return stored.read()

    def test_server_generated_safe_names_and_bytes_in_temporary_root(self):
        for filename in ('Informe final (1).PDF', 'nombre?#.pdf', 'sin extension'):
            with self.subTest(filename=filename):
                key = self.storage.save(filename, ContentFile(b'contenido ficticio'))
                identifier, extension = Path(key).stem, Path(key).suffix
                self.assertEqual(UUID(identifier).version, 4)
                self.assertEqual(extension, '.pdf' if filename.lower().endswith('.pdf') else '')
                self.assertRegex(key, r'^[0-9a-f]{32}(\.pdf)?$')
                self.assertNotEqual(key, filename)
                self.assertEqual(Path(self.storage.path(key)).parent, self.root)
                self.assertEqual((self.root / key).read_bytes(), b'contenido ficticio')
                self.assertEqual(self.read(key), b'contenido ficticio')

    def test_retries_and_collisions_preserve_existing_bytes(self):
        first = self.storage.save('informe.pdf', ContentFile(b'primero'))
        with patch('deliveries.storage.uuid4', side_effect=[UUID(Path(first).stem), uuid4()]):
            second = self.storage.save('informe.pdf', ContentFile(b'segundo'))
        third = self.storage.save(first, ContentFile(b'reintento'))
        self.assertEqual(len({first, second, third}), 3)
        for key, expected in ((first, b'primero'), (second, b'segundo'), (third, b'reintento')):
            self.assertEqual(self.read(key), expected)

    def test_concurrent_collision_does_not_overwrite(self):
        ready = Barrier(2)
        shared_id = uuid4()
        original_save = self.storage._save

        def synchronized_save(name, content):
            ready.wait(timeout=10)
            return original_save(name, content)

        # Both writers select the same available key before either creates it.
        with patch('deliveries.storage.uuid4', side_effect=[shared_id, shared_id, uuid4()]), \
                patch.object(self.storage, '_save', side_effect=synchronized_save):
            with ThreadPoolExecutor(max_workers=2) as executor:
                futures = [executor.submit(self.storage.save, 'informe.pdf', ContentFile(content))
                           for content in (b'uno', b'dos')]
                names = [future.result(timeout=15) for future in futures]
        self.assertEqual(len(set(names)), 2)
        self.assertEqual([self.read(name) for name in names], [b'uno', b'dos'])

    def test_paths_and_traversal_are_rejected_before_writing(self):
        for name in ('../fuera.pdf', 'carpeta/../../fuera.pdf', '/tmp/fuera.pdf',
                     'carpeta/informe.pdf', 'carpeta/../informe.pdf',
                     r'..\fuera.pdf', r'C:\fuera.pdf', 'C:fuera.pdf',
                     r'\\servidor\carpeta\informe.pdf', '', '.', '..'):
            for operation in (self.storage.generate_filename, self.storage.get_available_name,
                              lambda name: self.storage.save(name, ContentFile(b'rechazado'))):
                with self.subTest(name=name, operation=operation):
                    with self.assertRaises(SuspiciousFileOperation):
                        operation(name)
        self.assertFalse(self.root.exists())
        self.assertEqual(list(Path(self.temporary).iterdir()), [])

    def test_no_public_url_even_when_media_url_is_configured(self):
        with self.settings(MEDIA_URL='/media/'):
            with self.assertRaises(NotImplementedError):
                self.storage.url('informe.pdf')

    def test_filefield_and_migration_serialization_without_absolute_location(self):
        field = models.FileField(storage=self.storage)
        filename = field.generate_filename(None, 'Informe final.PDF')
        key = field.storage.save(filename, ContentFile(b'archivo del campo'),
                                 max_length=field.max_length)
        self.assertEqual(self.read(key), b'archivo del campo')
        with self.assertRaises(SuspiciousFileOperation):
            field.generate_filename(None, '../fuera.pdf')
        path, args, kwargs = self.storage.deconstruct()
        self.assertEqual((path, args, kwargs), ('deliveries.storage.PrivateFileStorage', (), {}))
        self.assertEqual(Path(import_string(path)(*args, **kwargs).location), self.root)
        serialized, imports = MigrationWriter.serialize(field)
        self.assertIn('deliveries.storage.PrivateFileStorage()', serialized)
        self.assertIn('import deliveries.storage', imports)
        self.assertNotIn(str(settings.BASE_DIR), serialized)
        self.assertNotIn(str(self.root), serialized)

    def test_max_length_rejects_short_fields_without_writing(self):
        with self.assertRaises(SuspiciousFileOperation):
            self.storage.save('informe.pdf', ContentFile(b'rechazado'), max_length=35)
        self.assertFalse(self.root.exists())

    def test_existing_instance_follows_setting_changes_after_first_write(self):
        first = self.storage.save('informe.pdf', ContentFile(b'primero'))
        other_root = Path(self.temporary) / 'other'
        with self.settings(PRIVATE_FILES_ROOT=other_root):
            self.assertEqual(Path(self.storage.location), other_root)
            second = self.storage.save('informe.pdf', ContentFile(b'segundo'))
            self.assertEqual((other_root / second).read_bytes(), b'segundo')
            self.assertFalse((self.root / second).exists())
        self.assertEqual(Path(self.storage.location), self.root)
        self.assertEqual(self.read(first), b'primero')
