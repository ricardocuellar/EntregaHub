from unittest.mock import patch
from uuid import uuid4

from django.http import FileResponse
from django.test import Client, TestCase

from accounts.models import User
from deliveries.models import DeliveryVersion
from deliveries.test_versions import VersionFixtures, pdf_bytes, pdf_upload
from projects.models import Membership


class VersionDownloadTests(VersionFixtures, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_fixtures()

    def setUp(self):
        super().setUp()
        self.draft = self.fixture_version(DeliveryVersion.Status.DRAFT)
        # Explicit prior-state fixture, without adding a transition operation.
        self.review = self.fixture_version(
            DeliveryVersion.Status.IN_REVIEW, number=2, content=pdf_bytes(width=144),
        )

    def download_url(self, version):
        return self.detail_url(version) + 'download/'

    def body(self, response):
        # The test client closes streaming responses when iteration finishes.
        return b''.join(response.streaming_content) if response.streaming else response.content

    def assert_download(self, version, method='get', url=None):
        expected = (self.root / version.pdf.name).read_bytes()
        response = getattr(self.client, method)(url or self.download_url(version))
        self.assertEqual(response.status_code, 200)
        self.assertIsInstance(response, FileResponse)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertEqual(response['Content-Disposition'],
                         f'attachment; filename="version-{version.pk}.pdf"')
        self.assertEqual(response['Content-Length'], str(len(expected)))
        self.assertEqual(response['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        self.assertNotIn(version.pdf.name, str(response.headers))
        self.assertNotIn(str(self.root), str(response.headers))
        self.assertEqual(self.body(response), b'' if method == 'head' else expected)
        return dict(response.headers)

    def assert_denied(self, version, status=404, method='get', url=None):
        response = getattr(self.client, method)(url or self.download_url(version))
        self.assertEqual(response.status_code, status)
        self.assertNotIn('Content-Disposition', response)
        body = self.body(response)
        for value in (b'%PDF-', version.pdf.name.encode(), str(self.root).encode(),
                      b'private_files', b'Traceback', b'FileNotFoundError', b'DeliveryVersion'):
            self.assertNotIn(value, body)
        if method == 'head':
            self.assertEqual(body, b'')
        return body

    def test_admin_global_and_assigned_collaborator_download_exact_bytes_in_all_states(self):
        versions = [self.draft, self.review] + [
            self.fixture_version(state, number=number, content=pdf_bytes(width=72 * number))
            for number, state in enumerate([
                DeliveryVersion.Status.CHANGES_REQUESTED, DeliveryVersion.Status.APPROVED,
            ], 3)
        ]
        for user in (self.admin, self.collaborator):
            self.authenticate(user)
            for version in versions:
                with self.subTest(user=user.role, state=version.status):
                    self.assert_download(version)
        foreign = self.fixture_version(DeliveryVersion.Status.IN_REVIEW,
                                       deliverable=self.foreign_deliverable)
        self.authenticate(self.admin)  # No assignment or organization required for admin.
        self.assert_download(foreign)

    def test_client_downloads_explicit_review_and_other_visible_states(self):
        versions = [self.review] + [
            self.fixture_version(state, number=number)
            for number, state in enumerate([
                DeliveryVersion.Status.CHANGES_REQUESTED, DeliveryVersion.Status.APPROVED,
            ], 3)
        ]
        self.authenticate(self.client_user)
        for version in versions:
            with self.subTest(state=version.status):
                self.assert_download(version)

    def test_head_matches_get_headers_and_has_no_body_for_each_authorized_role(self):
        for user, version in ((self.admin, self.draft), (self.collaborator, self.draft),
                              (self.client_user, self.review)):
            with self.subTest(role=user.role):
                self.authenticate(user)
                get_headers = self.assert_download(version)
                head_headers = self.assert_download(version, method='head')
                for header in ('Content-Type', 'Content-Disposition', 'Content-Length',
                               'X-Content-Type-Options', 'Cache-Control'):
                    self.assertEqual(head_headers[header], get_headers[header])

    def test_client_cannot_download_or_discover_draft_and_file_is_never_opened(self):
        self.authenticate(self.client_user)
        with patch.object(self.storage, 'open') as opening:
            for method in ('get', 'head'):
                self.assert_denied(self.draft, method=method)
                self.assertEqual(getattr(self.client, method)(self.detail_url(self.draft)).status_code, 404)
            opening.assert_not_called()
        listing = self.client.get(self.versions_url()).json()
        self.assertEqual([row['id'] for row in listing['results']], [str(self.review.pk)])
        self.assertNotIn(self.download_url(self.draft), str(listing))

    def test_outsider_same_organization_unassigned_and_wrong_organization_never_open_file(self):
        unassigned = self.fixture_version(DeliveryVersion.Status.IN_REVIEW,
                                          deliverable=self.other_deliverable)
        foreign = self.fixture_version(DeliveryVersion.Status.IN_REVIEW,
                                       deliverable=self.foreign_deliverable)
        # The client has a legacy membership in foreign, but its organization differs.
        for user, version in ((self.outsider, self.review), (self.collaborator, unassigned),
                              (self.client_user, unassigned), (self.client_user, foreign)):
            with self.subTest(user=user.role, project=version.deliverable_id):
                self.authenticate(user)
                with patch.object(self.storage, 'open') as opening:
                    for method in ('get', 'head'):
                        self.assert_denied(version, method=method)
                        self.assertEqual(getattr(self.client, method)(self.detail_url(version)).status_code,
                                         404)
                    self.assertEqual(self.client.get(self.versions_url(version.deliverable)).status_code, 404)
                    opening.assert_not_called()

    def test_anonymous_and_deactivated_sessions_never_open_file(self):
        with patch.object(self.storage, 'open') as opening:
            for method in ('get', 'head'):
                self.assert_denied(self.review, status=403, method=method)
            opening.assert_not_called()
        for user in (self.admin, self.collaborator, self.client_user):
            with self.subTest(role=user.role):
                self.authenticate(user)
                self.assert_download(self.review)
                User.objects.filter(pk=user.pk).update(is_active=False)
                with patch.object(self.storage, 'open') as opening:
                    for method in ('get', 'head'):
                        self.assert_denied(self.review, status=403, method=method)
                    opening.assert_not_called()

    def test_membership_revocation_blocks_next_get_head_and_metadata(self):
        for user in (self.collaborator, self.client_user):
            with self.subTest(role=user.role):
                self.authenticate(user)
                self.assert_download(self.review)
                Membership.objects.filter(project=self.project, user=user).delete()
                with patch.object(self.storage, 'open') as opening:
                    for method in ('get', 'head'):
                        self.assert_denied(self.review, method=method)
                    opening.assert_not_called()
                self.assertEqual(self.client.get(self.detail_url(self.review)).status_code, 404)
                self.assertEqual(self.client.get(self.versions_url()).status_code, 404)

    def test_organization_change_blocks_next_get_and_head(self):
        self.authenticate(self.client_user)
        self.assert_download(self.review)
        User.objects.filter(pk=self.client_user.pk).update(organization=self.other_organization)
        with patch.object(self.storage, 'open') as opening:
            for method in ('get', 'head'):
                self.assert_denied(self.review, method=method)
            opening.assert_not_called()

    def test_missing_file_returns_same_generic_404_as_inaccessible_version(self):
        (self.root / self.review.pdf.name).unlink()  # Temporary fixture file only.
        for user in (self.admin, self.collaborator, self.client_user):
            with self.subTest(role=user.role):
                self.authenticate(user)
                missing = self.assert_denied(self.review)
                self.assertEqual(missing, self.assert_denied(
                    self.review, url=f'/api/versions/{uuid4()}/download/',
                ))
                self.assert_denied(self.review, method='head')
                self.assertEqual(missing, self.assert_denied(
                    self.review, url=self.download_url(self.review),
                ))
        self.authenticate(self.outsider)
        self.assertEqual(missing, self.assert_denied(self.review))

    def test_storage_failure_is_sanitized_without_leaking_internal_exception(self):
        self.authenticate(self.admin)
        with patch.object(self.storage, 'open', side_effect=PermissionError(str(self.root / self.review.pdf.name))):
            self.assert_denied(self.review)
            self.assert_denied(self.review, method='head')

    def test_visible_metadata_has_only_relative_download_url_without_calling_pdf_url(self):
        for user, visible in ((self.admin, [self.draft, self.review]),
                              (self.collaborator, [self.draft, self.review]),
                              (self.client_user, [self.review])):
            with self.subTest(role=user.role):
                self.authenticate(user)
                with patch.object(self.storage, 'url', side_effect=AssertionError('No public URL')), \
                        patch.object(self.storage, 'open') as opening:
                    listing = self.client.get(self.versions_url()).json()
                    self.assertEqual([row['id'] for row in listing['results']], [str(v.pk) for v in visible])
                    for version, row in zip(visible, listing['results']):
                        self.assertEqual(row['download_url'], self.download_url(version))
                        self.assertEqual(self.client.get(self.detail_url(version)).json(), row)
                        self.assertNotIn('pdf', row)
                        self.assertNotIn(version.pdf.name, str(row))
                        self.assertNotIn(str(self.root), str(row))
                    opening.assert_not_called()

    def test_upload_and_query_names_cannot_control_download_headers_or_path(self):
        self.authenticate(self.collaborator)
        target = self.make_deliverable(self.project)
        with patch.object(self.storage, 'url', side_effect=AssertionError('No public URL')):
            response = self.client.post(self.versions_url(target), {
                'pdf': pdf_upload(name='nombre "recibido"; confidencial.PDF'),
            }, HTTP_X_CSRFTOKEN=self.token)
        self.assertEqual(response.status_code, 201)
        version = DeliveryVersion.objects.get(pk=response.json()['id'])
        self.assertEqual(response.json()['download_url'], self.download_url(version))
        url = self.download_url(version) + '?filename=otro.pdf&path=../../otro.pdf'
        for method in ('get', 'head'):
            self.assert_download(version, method=method, url=url)

    def test_numeric_and_alternative_physical_file_routes_do_not_serve_pdf(self):
        name = self.review.pdf.name
        urls = [
            '/api/versions/1/download/', '/api/versions/999/download/',
            f'/api/versions/{name}/download/', f'/api/versions/{name}/',
            self.detail_url(self.review) + 'pdf/',
        ] + [f'{prefix}/{name}' for prefix in (
            '/media', '/static', '/private_files', '/backend/private_files',
            '/api/media', '/api/private_files',
        )]
        for user in (self.admin, self.client_user, None):
            if user:
                self.authenticate(user)
            else:
                self.client = Client(enforce_csrf_checks=True)
            for url in urls:
                for method in ('get', 'head'):
                    with self.subTest(user=user, url=url, method=method):
                        with patch.object(self.storage, 'open') as opening:
                            response = getattr(self.client, method)(url)
                            self.assertEqual(response.status_code, 404)
                            self.assertNotIn(b'%PDF-', self.body(response))
                            opening.assert_not_called()

    def test_repeated_downloads_and_rejected_writes_preserve_metadata_and_files(self):
        self.authenticate(self.admin)
        before_files = self.file_snapshot()
        before_rows = list(DeliveryVersion.objects.values())
        for _ in range(2):
            self.assert_download(self.review)
            self.assert_download(self.review, method='head')
        for method in ('post', 'put', 'patch', 'delete'):
            response = getattr(self.client, method)(self.download_url(self.review), {},
                                                    content_type='application/json',
                                                    HTTP_X_CSRFTOKEN=self.token)
            self.assertEqual(response.status_code, 405 if method == 'post' else 403)
        self.assertEqual(list(DeliveryVersion.objects.values()), before_rows)
        self.assertEqual(self.file_snapshot(), before_files)
