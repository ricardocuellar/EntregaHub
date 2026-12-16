from concurrent.futures import ThreadPoolExecutor
from io import BytesIO, StringIO
from threading import Barrier
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, close_old_connections, connection
from django.test import Client, TestCase, TransactionTestCase
from django.utils import timezone
from pypdf import PdfReader

from accounts.models import User
from deliveries.management.commands.seed_delivery_demo import EXAMPLES, example_pdf
from deliveries.models import Deliverable, DeliveryVersion
from deliveries.test_versions import VersionFixtures, pdf_bytes, pdf_upload
from projects.models import Membership, Organization, Project


class HistoryTests(VersionFixtures, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_fixtures()

    def test_v2_preserves_v1_uuid_author_date_status_and_file_without_inheriting_approval(self):
        # Prepared states only: no review/decision operation is implemented.
        for status in ('cambios_solicitados', 'aprobada'):
            with self.subTest(status=status):
                deliverable = self.make_deliverable(self.project)
                v1 = self.fixture_version(status, deliverable=deliverable, content=pdf_bytes(width=144))
                old_row = DeliveryVersion.objects.filter(pk=v1.pk).values().get()
                old_bytes = (self.root / v1.pdf.name).read_bytes()
                self.authenticate(self.client_user)
                before_history = self.client.get(self.versions_url(deliverable)).json()
                old_metadata = self.client.get(self.detail_url(v1)).json()
                self.authenticate(self.collaborator)
                before = timezone.now()
                created = self.client.post(self.versions_url(deliverable), {'pdf': pdf_upload()},
                                           HTTP_X_CSRFTOKEN=self.token)
                after = timezone.now()
                self.assertEqual(created.status_code, 201)
                v2 = DeliveryVersion.objects.get(pk=created.json()['id'])
                self.assertEqual(v1.number, 1)
                self.assertEqual(v2.number, 2)
                self.assertEqual(v2.pk.version, 4)
                self.assertNotEqual(v2.pk, v1.pk)
                self.assertNotEqual(v2.pdf.name, v1.pdf.name)
                self.assertEqual(v2.author_id, self.collaborator.pk)
                self.assertNotEqual(v2.author_id, v1.author_id)
                self.assertLessEqual(before, v2.created_at)
                self.assertLessEqual(v2.created_at, after)
                self.assertNotEqual(v2.created_at, v1.created_at)
                self.assertEqual(v2.status, 'borrador')
                self.assertEqual(DeliveryVersion.objects.filter(pk=v1.pk).values().get(), old_row)
                self.assertEqual((self.root / v1.pdf.name).read_bytes(), old_bytes)
                self.authenticate(self.client_user)
                self.assertEqual(self.client.get(self.detail_url(v1)).json(), old_metadata)
                self.assertEqual(self.client.get(self.versions_url(deliverable)).json(), before_history)
                self.assertEqual(self.client.get(self.detail_url(v2)).status_code, 404)
                self.assertEqual(self.client.get(f'/api/versions/{v2.pk}/download/').status_code, 404)

    def test_client_pages_and_summaries_are_identical_after_hidden_draft_is_added(self):
        visible = [self.fixture_version('cambios_solicitados', number=n) for n in range(1, 22)]
        self.authenticate(self.client_user)
        urls = [self.versions_url(), self.versions_url() + '?page=2',
                f'/api/deliverables/{self.deliverable.pk}/',
                f'/api/projects/{self.project.pk}/deliverables/']
        before = {url: self.client.get(url).json() for url in urls}
        first, second = before[urls[0]], before[urls[1]]
        self.assertEqual(set(first), {'count', 'next', 'previous', 'results'})
        self.assertEqual(first['count'], 21)
        self.assertEqual(len(first['results']), 20)
        self.assertEqual([r['id'] for r in first['results'] + second['results']],
                         [str(v.pk) for v in visible])
        hidden = self.fixture_version('borrador', number=22)
        for url in urls:
            self.assertEqual(self.client.get(url).json(), before[url])
        self.assertEqual(self.client.get(self.versions_url() + '?page=3').status_code, 404)
        for row, version in zip(first['results'], visible):
            self.assertEqual(set(row), {'id', 'deliverable', 'number', 'status', 'author',
                                        'author_name', 'created_at', 'download_url', 'submitted_by', 'submitted_at', 'decision', 'comments_locked'})
            self.assertIs(row['comments_locked'], False)
            self.assertEqual(row['download_url'], f'/api/versions/{version.pk}/download/')
        self.assertNotIn(str(hidden.pk), str(before))
        for user in (self.admin, self.collaborator):
            self.authenticate(user)
            self.assertEqual(self.client.get(self.versions_url()).json()['count'], 22)

    def test_number_one_is_local_to_deliverable_and_uuid_drives_detail_and_download(self):
        a = self.fixture_version('en_revision', content=pdf_bytes(width=144))
        other = self.make_deliverable(self.project)
        b = self.fixture_version('en_revision', deliverable=other, content=pdf_bytes(width=216))
        self.authenticate(self.client_user)
        for version in (a, b):
            row = self.client.get(self.versions_url(version.deliverable)).json()['results'][0]
            self.assertEqual(row['number'], 1)
            self.assertEqual(row['id'], str(version.pk))
            self.assertEqual(self.client.get(self.detail_url(version)).json(), row)
            response = self.client.get(row['download_url'])
            self.assertEqual(response.status_code, 200)
            self.assertEqual(b''.join(response.streaming_content), (self.root / version.pdf.name).read_bytes())
        self.assertNotEqual(a.pk, b.pk)
        self.assertEqual(self.client.get('/api/versions/1/').status_code, 404)

    def test_history_denies_unassigned_wrong_organization_anonymous_and_revoked_access(self):
        version = self.fixture_version('en_revision')
        foreign = self.fixture_version('en_revision', deliverable=self.foreign_deliverable)
        for user, target in ((self.outsider, version), (self.client_user, foreign)):
            self.authenticate(user)
            self.assertEqual(self.client.get(self.versions_url(target.deliverable)).status_code, 404)
            self.assertEqual(self.client.get(self.detail_url(target)).status_code, 404)
        self.authenticate(self.client_user)
        Membership.objects.filter(project=self.project, user=self.client_user).delete()
        self.assertEqual(self.client.get(self.versions_url()).status_code, 404)
        self.client = Client(enforce_csrf_checks=True)
        self.assertEqual(self.client.get(self.versions_url()).status_code, 403)


class SeedDeliveryTests(VersionFixtures, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.create_fixtures()
        self.organization.name = 'Café Aurora'
        self.organization.save(update_fields=['name'])
        self.project.title = 'Identidad visual'
        self.project.save(update_fields=['title'])
        self.collaborator.username = 'colaborador.demo'
        self.collaborator.save(update_fields=['username'])
        self.client_user.username = 'cliente.demo'
        self.client_user.save(update_fields=['username'])
        self.enterContext(self.settings(DEBUG=True))
        self.fixture_version('en_revision')  # Existing unrelated data and private file.

    def seed(self):
        output = StringIO()
        call_command('seed_delivery_demo', stdout=output)
        return output.getvalue()

    def snapshot(self):
        return {model._meta.label: list(model.objects.order_by('pk').values())
                for model in (Organization, User, Project, Membership, Deliverable, DeliveryVersion)}

    def assert_unchanged(self, rows, files):
        self.assertEqual(self.snapshot(), rows)
        self.assertEqual(self.file_snapshot(), files)

    def test_seed_adds_only_two_examples_preserves_existing_rows_and_repeats_without_writing(self):
        rows, files = self.snapshot(), self.file_snapshot()
        output = self.seed()
        self.assertEqual(output.count('Creado:'), 2)
        after = self.snapshot()
        for label, values in rows.items():
            if label not in ('deliveries.Deliverable', 'deliveries.DeliveryVersion'):
                self.assertEqual(after[label], values)
            else:
                self.assertEqual(len(after[label]), len(values) + 2)
                self.assertTrue(all(row in after[label] for row in values))
        self.assertTrue(all(self.file_snapshot()[key] == value for key, value in files.items()))
        for title, status, label in EXAMPLES:
            deliverable = Deliverable.objects.get(title=title)
            version = DeliveryVersion.objects.get(deliverable=deliverable)
            self.assertEqual(deliverable.pk.version, 4)
            self.assertEqual(version.pk.version, 4)
            self.assertEqual(version.number, 1)
            self.assertEqual(version.status, status)
            self.assertEqual(version.author_id, self.collaborator.pk)
            content = (self.root / version.pdf.name).read_bytes()
            self.assertEqual(content, example_pdf(label))
            self.assertLess(len(content), 2048)
            self.assertIn('FICTIONAL FILE EXAMPLE', PdfReader(BytesIO(content), strict=True).pages[0].extract_text())
        files = self.file_snapshot()
        with patch.object(self.storage, 'save', side_effect=AssertionError('No rewriting')):
            self.assertEqual(self.seed().count('Conservado:'), 2)
        self.assert_unchanged(after, files)

    def test_debug_false_never_writes(self):
        rows, files = self.snapshot(), self.file_snapshot()
        with self.settings(DEBUG=False), self.assertRaisesMessage(CommandError, 'DEBUG=True'):
            self.seed()
        self.assert_unchanged(rows, files)

    def assert_incompatible(self, message):
        rows, files = self.snapshot(), self.file_snapshot()
        with self.assertRaisesMessage(CommandError, message):
            self.seed()
        self.assert_unchanged(rows, files)

    def test_missing_assignment_stops_without_creating_it(self):
        Membership.objects.filter(project=self.project, user=self.collaborator).delete()
        self.assert_incompatible('Falta la asignación existente')

    def test_wrong_client_organization_stops_without_reassigning(self):
        User.objects.filter(pk=self.client_user.pk).update(organization=self.other_organization)
        self.assert_incompatible('debe pertenecer a Café Aurora')

    def test_wrong_collaborator_role_stops_without_changing_account(self):
        User.objects.filter(pk=self.collaborator.pk).update(role=User.Role.ADMIN)
        self.assert_incompatible('Falta la cuenta activa colaborador.demo')

    def test_missing_active_account_stops_without_creating_it(self):
        User.objects.filter(pk=self.client_user.pk).update(is_active=False)
        self.assert_incompatible('Falta la cuenta activa cliente.demo')

    def test_ambiguous_project_stops_without_normalizing_data(self):
        Project.objects.create(organization=self.organization, title='Identidad visual')
        self.assert_incompatible('Se requiere un único proyecto')

    def test_ambiguous_organization_stops_without_normalizing_data(self):
        Organization.objects.create(name='Café Aurora')
        self.assert_incompatible('Se requiere un único Café Aurora')

    def test_changed_example_or_pdf_causes_conflict_and_preserves_all_current_values(self):
        self.seed()
        version = DeliveryVersion.objects.get(deliverable__title=EXAMPLES[0][0])
        DeliveryVersion.objects.filter(pk=version.pk).update(status='borrador')
        rows, files = self.snapshot(), self.file_snapshot()
        with self.assertRaisesMessage(CommandError, 'Conflicto'):
            self.seed()
        self.assert_unchanged(rows, files)
        DeliveryVersion.objects.filter(pk=version.pk).update(status=EXAMPLES[0][1])
        (self.root / version.pdf.name).write_bytes(pdf_bytes(width=300))
        rows, files = self.snapshot(), self.file_snapshot()
        with self.assertRaisesMessage(CommandError, 'otros bytes'):
            self.seed()
        self.assert_unchanged(rows, files)

    def test_second_example_conflict_is_checked_before_creating_first(self):
        Deliverable.objects.create(project=self.project, title=EXAMPLES[1][0], target_date='2026-12-20',
                                   created_by=self.admin)
        rows, files = self.snapshot(), self.file_snapshot()
        with self.assertRaisesMessage(CommandError, 'Conflicto'), \
                patch.object(self.storage, 'save', side_effect=AssertionError('Preflight must finish')):
            self.seed()
        self.assert_unchanged(rows, files)

    def test_second_insert_failure_and_commit_failure_roll_back_rows_and_only_new_files(self):
        rows, files = self.snapshot(), self.file_snapshot()
        original_create = DeliveryVersion.objects.create
        calls = 0

        def fail_second(**kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise DatabaseError('Fallo de prueba')
            return original_create(**kwargs)

        with patch.object(DeliveryVersion.objects, 'create', side_effect=fail_second), \
                self.assertRaisesMessage(CommandError, 'Carga revertida'):
            self.seed()
        self.assert_unchanged(rows, files)
        with patch.object(connection, 'commit', side_effect=DatabaseError('Fallo de commit')), \
                self.assertRaisesMessage(CommandError, 'Carga revertida'):
            self.seed()
        self.assert_unchanged(rows, files)
        self.assertEqual(self.seed().count('Creado:'), 2)

    def test_concurrent_seed_retries_create_exactly_two_examples_with_same_uuids(self):
        barrier = Barrier(2)

        def run():
            close_old_connections()
            try:
                with connection.cursor() as cursor:
                    cursor.execute('SELECT pg_backend_pid()')
                    pid = cursor.fetchone()[0]

                def synchronize(execute, sql, params, many, context):
                    if 'FOR UPDATE' in sql and 'FROM "projects_project"' in sql:
                        barrier.wait(timeout=15)
                    return execute(sql, params, many, context)

                with connection.execute_wrapper(synchronize):
                    output = self.seed()
                return pid, output
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: run(), range(2)))
        self.assertNotEqual(results[0][0], results[1][0])
        self.assertEqual(sum(output.count('Creado:') for _, output in results), 2)
        self.assertEqual(sum(output.count('Conservado:') for _, output in results), 2)
        for title, _, _ in EXAMPLES:
            deliverable = Deliverable.objects.get(title=title)
            version = DeliveryVersion.objects.get(deliverable=deliverable)
            self.assertTrue(all(str(deliverable.pk) in output and str(version.pk) in output
                                for _, output in results))
