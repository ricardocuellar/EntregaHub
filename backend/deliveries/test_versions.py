import io
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, IntegrityError, models, transaction
from django.db.models.deletion import ProtectedError
from django.test import Client, TestCase
from django.utils import timezone
from pypdf import PdfWriter

from accounts.models import User
from deliveries.models import Deliverable, DeliveryVersion
from deliveries.validators import MAX_PDF_SIZE
from projects.models import Membership, Organization, Project


def pdf_bytes(width=72, password=None):
    stream = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=width, height=72)
    if password:
        writer.encrypt(password)
    writer.write(stream)
    return stream.getvalue()


def pdf_upload(content=None, name='informe.PDF'):
    return SimpleUploadedFile(name, pdf_bytes() if content is None else content,
                              content_type='application/pdf')


class VersionFixtures:
    password = 'Versiones-ficticias-482!'

    @classmethod
    def create_fixtures(cls):
        cls.organization = Organization.objects.create(name='Organización ficticia')
        cls.other_organization = Organization.objects.create(name='Otra organización ficticia')
        cls.project = Project.objects.create(organization=cls.organization, title='Asignado')
        cls.other_project = Project.objects.create(organization=cls.organization, title='No asignado')
        cls.foreign_project = Project.objects.create(organization=cls.other_organization, title='Ajeno')
        cls.admin = User.objects.create_user(username='admin.versiones', password=cls.password,
                                             role=User.Role.ADMIN, first_name='Administradora')
        cls.collaborator = User.objects.create_user(username='colaborador.versiones', password=cls.password,
                                                    role=User.Role.COLLABORATOR, first_name='Colaboradora')
        cls.client_user = User.objects.create_user(username='cliente.versiones', password=cls.password,
                                                   role=User.Role.CLIENT, organization=cls.organization)
        cls.outsider = User.objects.create_user(username='ajeno.versiones', password=cls.password,
                                               role=User.Role.COLLABORATOR)
        for user in (cls.collaborator, cls.client_user):
            Membership.objects.create(project=cls.project, user=user)
        # Deliberately invalid legacy membership: organization must still be checked.
        Membership.objects.create(project=cls.foreign_project, user=cls.client_user)
        cls.deliverable = cls.make_deliverable(cls.project)
        cls.other_deliverable = cls.make_deliverable(cls.other_project)
        cls.foreign_deliverable = cls.make_deliverable(cls.foreign_project)

    @classmethod
    def make_deliverable(cls, project):
        return Deliverable.objects.create(project=project, title='Entrega ficticia',
                                           target_date='2026-12-09', created_by=cls.admin)

    def setUp(self):
        super().setUp()
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(self.settings(PRIVATE_FILES_ROOT=self.root))
        self.storage = DeliveryVersion._meta.get_field('pdf').storage
        self.client = Client(enforce_csrf_checks=True)
        self.token = None

    def authenticate(self, user):
        self.client = Client(enforce_csrf_checks=True)
        token = self.client.get('/api/auth/csrf/').json()['csrfToken']
        response = self.client.post('/api/auth/login/', {
            'username': user.username, 'password': self.password,
        }, content_type='application/json', HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 200)
        self.token = response.json()['csrfToken']

    def versions_url(self, deliverable=None):
        return f'/api/deliverables/{(deliverable or self.deliverable).pk}/versions/'

    def detail_url(self, version):
        return f'/api/versions/{version.pk}/'

    def post(self, target=None, **fields):
        return self.client.post(self.versions_url(target), {'pdf': pdf_upload(), **fields},
                                HTTP_X_CSRFTOKEN=self.token)

    def fixture_version(self, status, number=1, deliverable=None, content=None):
        # Prior states are declared fixtures; there are no transition endpoints.
        name = self.storage.save('fixture.pdf', ContentFile(content or pdf_bytes()))
        return DeliveryVersion.objects.create(deliverable=deliverable or self.deliverable,
                                               number=number, author=self.admin, pdf=name, status=status)

    def file_snapshot(self):
        return {p.name: p.read_bytes() for p in self.root.iterdir() if p.is_file()}


class VersionApiTests(VersionFixtures, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_fixtures()

    def test_real_session_csrf_and_server_metadata(self):
        self.authenticate(self.collaborator)
        self.assertTrue(self.client.cookies['sessionid']['httponly'])
        response = self.client.post(self.versions_url(), {'pdf': pdf_upload()})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(DeliveryVersion.objects.exists())
        self.assertEqual(self.file_snapshot(), {})
        before = timezone.now()
        response = self.post()
        after = timezone.now()
        self.assertEqual(response.status_code, 201)
        version = DeliveryVersion.objects.get()
        self.assertEqual(version.pk.version, 4)
        self.assertEqual(version.author_id, self.collaborator.pk)
        self.assertEqual(version.deliverable_id, self.deliverable.pk)
        self.assertEqual(version.number, 1)
        self.assertEqual(version.status, 'borrador')
        self.assertLessEqual(before, version.created_at)
        self.assertLessEqual(version.created_at, after)
        data = response.json()
        self.assertEqual(set(data), {'id', 'deliverable', 'number', 'author', 'author_name', 'created_at',
                                    'status', 'download_url', 'submitted_by', 'submitted_at', 'decision', 'comments_locked'})
        self.assertIs(data['comments_locked'], False)
        self.assertEqual(data['id'], str(version.pk))
        self.assertEqual(data['deliverable'], str(self.deliverable.pk))
        self.assertEqual(data['author'], str(self.collaborator.pk))
        self.assertEqual(data['author_name'], 'Colaboradora')
        self.assertNotIn(version.pdf.name, response.content.decode())
        self.assertNotIn(str(self.root), response.content.decode())
        self.assertEqual(self.file_snapshot(), {version.pdf.name: pdf_bytes()})
        with self.assertRaises(NotImplementedError):
            _ = version.pdf.url
        detail = self.client.get(self.detail_url(version))
        self.assertEqual(detail.json(), data)
        self.assertIn('no-store', detail['Cache-Control'])

    def test_server_fields_rejected_without_changes(self):
        self.authenticate(self.collaborator)
        for field, value in {
            'id': str(uuid.uuid4()), 'deliverable': str(self.other_deliverable.pk), 'number': '7',
            'author': str(self.admin.pk), 'author_name': 'Suplantado',
            'created_at': '2000-01-01T00:00:00Z', 'status': 'aprobada',
            'download_url': '/archivo-recibido.pdf', 'comments_locked': 'false',
            'submitted_by': str(self.admin.pk), 'submitted_at': '2000-01-01T00:00:00Z',
        }.items():
            for supplied in (value, ''):
                with self.subTest(field=field, supplied=supplied):
                    response = self.post(**{field: supplied})
                    self.assertEqual(response.status_code, 400)
                    self.assertIn(field, response.json())
                    self.assertFalse(DeliveryVersion.objects.exists())
                    self.assertEqual(self.file_snapshot(), {})

    def test_invalid_or_missing_pdf_never_writes(self):
        self.authenticate(self.collaborator)
        for upload in (
            pdf_upload(b''), pdf_upload(b'texto'), pdf_upload(b'%PDF-1.7\nroto'),
            pdf_upload(name='informe.txt'), pdf_upload(pdf_bytes(password='secreto-ficticio')),
            pdf_upload(b'x' * (MAX_PDF_SIZE + 1)),
        ):
            with self.subTest(name=upload.name, size=upload.size):
                response = self.post(pdf=upload)
                self.assertEqual(response.status_code, 400)
                self.assertIn('pdf', response.json())
        self.assertEqual(self.client.post(self.versions_url(), {}, HTTP_X_CSRFTOKEN=self.token).status_code, 400)
        self.assertFalse(DeliveryVersion.objects.exists())
        self.assertEqual(self.file_snapshot(), {})

    def test_admin_is_global_and_client_cannot_upload(self):
        self.authenticate(self.admin)
        self.assertEqual(self.post(self.foreign_deliverable).status_code, 201)
        self.assertEqual(DeliveryVersion.objects.get().author_id, self.admin.pk)
        self.authenticate(self.client_user)
        self.assertEqual(self.post().status_code, 403)
        self.authenticate(self.outsider)
        self.assertEqual(self.post().status_code, 404)
        self.authenticate(self.collaborator)
        self.assertEqual(self.post(self.other_deliverable).status_code, 404)
        Membership.objects.filter(user=self.collaborator).delete()
        self.assertEqual(self.post().status_code, 404)
        self.collaborator.is_active = False
        self.collaborator.save(update_fields=['is_active'])
        self.assertEqual(self.post().status_code, 403)
        self.assertEqual(DeliveryVersion.objects.count(), 1)

    def test_access_revalidated_after_validation(self):
        self.authenticate(self.collaborator)
        from deliveries.serializers import DeliveryVersionSerializer
        original = DeliveryVersionSerializer.is_valid

        def revoke(serializer, *args, **kwargs):
            result = original(serializer, *args, **kwargs)
            Membership.objects.filter(user=self.collaborator).delete()
            return result

        with patch.object(DeliveryVersionSerializer, 'is_valid', revoke):
            self.assertEqual(self.post().status_code, 404)
        self.assertFalse(DeliveryVersion.objects.exists())
        self.assertEqual(self.file_snapshot(), {})

    def test_active_flag_revalidated_after_validation(self):
        self.authenticate(self.collaborator)
        from deliveries.serializers import DeliveryVersionSerializer
        original = DeliveryVersionSerializer.is_valid

        def deactivate(serializer, *args, **kwargs):
            result = original(serializer, *args, **kwargs)
            User.objects.filter(pk=self.collaborator.pk).update(is_active=False)
            return result

        with patch.object(DeliveryVersionSerializer, 'is_valid', deactivate):
            self.assertEqual(self.post().status_code, 404)
        self.assertFalse(DeliveryVersion.objects.exists())
        self.assertEqual(self.file_snapshot(), {})

    def test_draft_and_review_conflicts_and_retries_preserve_bytes(self):
        self.authenticate(self.collaborator)
        for state in ('borrador', 'en_revision'):
            with self.subTest(state=state):
                existing = self.fixture_version(state)
                before = self.file_snapshot()
                for _ in range(2):
                    self.assertEqual(self.post().status_code, 409)
                    self.assertEqual(self.file_snapshot(), before)
                existing.refresh_from_db()
                self.assertEqual(existing.status, state)
                existing.delete()  # Fixture teardown only, no deletion API.

    def test_new_version_has_own_identity_author_date_file_and_draft_status(self):
        self.authenticate(self.collaborator)
        old_bytes = pdf_bytes(width=144)
        for state in ('cambios_solicitados', 'aprobada'):
            with self.subTest(state=state):
                deliverable = self.make_deliverable(self.project)
                previous = self.fixture_version(state, number=7, deliverable=deliverable, content=old_bytes)
                earlier = timezone.now() - timezone.timedelta(days=30)
                DeliveryVersion.objects.filter(pk=previous.pk).update(created_at=earlier)
                previous.refresh_from_db()
                snapshot = {f.name: getattr(previous, f.name) for f in previous._meta.fields}
                response = self.post(deliverable)
                self.assertEqual(response.status_code, 201)
                new = DeliveryVersion.objects.get(pk=response.json()['id'])
                self.assertNotEqual(new.pk, previous.pk)
                self.assertNotEqual(new.pdf.name, previous.pdf.name)
                self.assertEqual(new.number, 8)
                self.assertEqual(new.status, 'borrador')
                self.assertEqual(new.author_id, self.collaborator.pk)
                self.assertGreater(new.created_at, previous.created_at)
                previous.refresh_from_db()
                self.assertEqual({f.name: getattr(previous, f.name) for f in previous._meta.fields}, snapshot)
                self.assertEqual((self.root / previous.pdf.name).read_bytes(), old_bytes)
                self.assertEqual((self.root / new.pdf.name).read_bytes(), pdf_bytes())

    def test_any_older_open_version_also_blocks_creation(self):
        self.fixture_version('borrador')
        self.fixture_version('aprobada', number=2)
        self.authenticate(self.collaborator)
        before = self.file_snapshot()
        self.assertEqual(self.post().status_code, 409)
        self.assertEqual(self.file_snapshot(), before)

    def test_database_failure_cleans_only_new_file_and_retry_works(self):
        previous = self.fixture_version('aprobada')
        before = self.file_snapshot()
        self.authenticate(self.collaborator)
        with patch('deliveries.services.DeliveryVersion.objects.create', side_effect=DatabaseError('ruta física')):
            response = self.post()
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('ruta física', response.content.decode())
        self.assertEqual(self.file_snapshot(), before)
        self.assertEqual(list(DeliveryVersion.objects.values_list('pk', flat=True)), [previous.pk])
        self.assertEqual(self.post().status_code, 201)
        self.assertEqual(list(DeliveryVersion.objects.values_list('number', flat=True)), [1, 2])
        self.assertEqual((self.root / previous.pdf.name).read_bytes(), before[previous.pdf.name])

    def test_partial_disk_write_cleans_only_owned_file(self):
        self.fixture_version('aprobada')
        before = self.file_snapshot()
        self.authenticate(self.collaborator)

        def failing_chunks(upload, *args, **kwargs):
            yield b'%PDF-parcial'
            raise OSError('ruta física')

        with patch('django.core.files.uploadedfile.InMemoryUploadedFile.chunks', failing_chunks):
            response = self.post()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.file_snapshot(), before)
        self.assertEqual(DeliveryVersion.objects.count(), 1)

    def test_serialization_failure_rolls_back_and_cleans_new_file(self):
        self.fixture_version('aprobada')
        before = self.file_snapshot()
        self.authenticate(self.collaborator)
        with patch('deliveries.services.DeliveryVersionSerializer.to_representation', side_effect=RuntimeError('fallo')):
            with self.assertRaises(RuntimeError):
                self.post()
        self.assertEqual(self.file_snapshot(), before)
        self.assertEqual(DeliveryVersion.objects.count(), 1)

    def test_client_visibility_pagination_and_count_hide_new_draft(self):
        visible = [self.fixture_version('aprobada', number=n) for n in range(1, 24)]
        self.fixture_version('borrador', number=24)
        draft_only = self.make_deliverable(self.project)
        self.fixture_version('borrador', deliverable=draft_only)
        self.fixture_version('en_revision', deliverable=self.other_deliverable)
        self.fixture_version('cambios_solicitados', deliverable=self.foreign_deliverable)
        self.authenticate(self.client_user)
        first = self.client.get(self.versions_url()).json()
        self.assertEqual(first['count'], 23)
        self.assertEqual(len(first['results']), 20)
        second = self.client.get(first['next']).json()
        self.assertEqual(second['count'], 23)
        self.assertIsNone(second['next'])
        self.assertEqual([row['id'] for row in first['results'] + second['results']], [str(v.pk) for v in visible])
        for row in first['results'] + second['results']:
            self.assertEqual(set(row), {'id', 'deliverable', 'number', 'author', 'author_name', 'created_at',
                                       'status', 'download_url', 'submitted_by', 'submitted_at', 'decision'})
        listing = self.client.get(f'/api/projects/{self.project.pk}/deliverables/').json()
        self.assertEqual(listing['count'], 1)
        self.assertEqual([row['id'] for row in listing['results']], [str(self.deliverable.pk)])
        for deliverable in (draft_only, self.other_deliverable, self.foreign_deliverable):
            self.assertEqual(self.client.get(self.versions_url(deliverable)).status_code, 404)
            self.assertEqual(self.client.get(f'/api/deliverables/{deliverable.pk}/').status_code, 404)
        for version in DeliveryVersion.objects.exclude(pk__in=[v.pk for v in visible]):
            self.assertEqual(self.client.get(self.detail_url(version)).status_code, 404)

    def test_each_visible_state_and_revocation_and_organization_check(self):
        versions = [self.fixture_version(state, number=n) for n, state in enumerate([
            'borrador', 'en_revision', 'cambios_solicitados', 'aprobada',
        ], 1)]
        self.authenticate(self.client_user)
        self.assertEqual([r['status'] for r in self.client.get(self.versions_url()).json()['results']],
                         ['en_revision', 'cambios_solicitados', 'aprobada'])
        for version in versions[1:]:
            self.assertEqual(self.client.get(self.detail_url(version)).status_code, 200)
        User.objects.filter(pk=self.client_user.pk).update(organization=self.other_organization)
        self.assertEqual(self.client.get(self.versions_url()).status_code, 404)
        User.objects.filter(pk=self.client_user.pk).update(organization=self.organization)
        Membership.objects.filter(user=self.client_user, project=self.project).delete()
        self.assertEqual(self.client.get(self.versions_url()).status_code, 404)
        self.assertEqual(self.client.get(self.detail_url(versions[-1])).status_code, 404)

    def test_team_sees_drafts_and_unauthorized_reads_are_hidden(self):
        version = self.fixture_version('borrador')
        for user in (self.admin, self.collaborator):
            self.authenticate(user)
            self.assertEqual(self.client.get(self.detail_url(version)).status_code, 200)
            self.assertEqual(self.client.get(self.versions_url()).json()['count'], 1)
        self.authenticate(self.outsider)
        self.assertEqual(self.client.get(self.versions_url()).status_code, 404)
        self.assertEqual(self.client.get(self.detail_url(version)).status_code, 404)
        self.client = Client(enforce_csrf_checks=True)
        self.assertEqual(self.client.get(self.versions_url()).status_code, 403)
        self.assertEqual(self.client.get(self.detail_url(version)).status_code, 403)

    def test_no_version_mutation_or_alternative_file_endpoint(self):
        version = self.fixture_version('aprobada')
        self.authenticate(self.admin)
        before = self.file_snapshot()
        for url in (self.versions_url(), self.detail_url(version)):
            for method in ('patch', 'put', 'delete'):
                self.assertIn(getattr(self.client, method)(url, {}, content_type='application/json',
                                                          HTTP_X_CSRFTOKEN=self.token).status_code, (403, 405))
        self.assertEqual(self.client.post(self.detail_url(version), {}, HTTP_X_CSRFTOKEN=self.token).status_code, 405)
        for url in (f'/media/{version.pdf.name}', f'/private_files/{version.pdf.name}',
                    self.detail_url(version) + 'pdf/'):
            self.assertEqual(self.client.get(url).status_code, 404)
        version.refresh_from_db()
        self.assertEqual(version.status, 'aprobada')
        self.assertEqual(self.file_snapshot(), before)

    def test_model_uuid_protect_and_database_constraints(self):
        pk = DeliveryVersion._meta.pk
        self.assertIn('id', DeliveryVersion.__dict__)
        self.assertIsInstance(pk, models.UUIDField)
        self.assertIs(pk.default, uuid.uuid4)
        self.assertFalse(pk.editable)
        version = self.fixture_version('aprobada')
        for obj in (self.deliverable, self.admin, self.project):
            with self.assertRaises(ProtectedError):
                obj.delete()
        for number in (0, -1, 1):
            with self.subTest(number=number):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    DeliveryVersion.objects.create(deliverable=self.deliverable, number=number,
                                                   author=self.admin, pdf=version.pdf.name)
