from django.test import TestCase
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from deliveries.models import Comment, DeliveryVersion
from deliveries.test_versions import VersionFixtures


class CommentJourneyTests(VersionFixtures, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_fixtures()

    def comments_url(self, version):
        return f'/api/versions/{version.pk}/comments/'

    def publish(self, version, text, **fields):
        return self.client.post(
            self.comments_url(version), {'text': text, **fields},
            content_type='application/json', HTTP_X_CSRFTOKEN=self.token,
        )

    def assert_no_cache(self, response):
        for directive in ('no-store', 'no-cache', 'must-revalidate'):
            self.assertIn(directive, response['Cache-Control'])

    def listing(self, version, expected):
        response = self.client.get(self.comments_url(version))
        self.assertEqual(response.status_code, 200, response.content)
        self.assert_no_cache(response)
        self.assertEqual(response.json(), {
            'count': len(expected), 'next': None, 'previous': None, 'results': expected,
        })

    def publish_as(self, user, version, text):
        self.authenticate(user)  # Existing fixture uses real login with CSRF checks.
        self.assertTrue(self.client.cookies['sessionid']['httponly'])
        before = timezone.now()
        response = self.publish(version, f'  {text}\n')
        after = timezone.now()
        self.assertEqual(response.status_code, 201, response.content)
        self.assert_no_cache(response)
        data = response.json()
        saved = Comment.objects.get(pk=data['id'])
        self.assertEqual(saved.version_id, version.pk)
        self.assertEqual(saved.author_id, user.pk)
        self.assertEqual(saved.text, text)
        self.assertLessEqual(before, saved.created_at)
        self.assertLessEqual(saved.created_at, after)
        self.assertEqual(parse_datetime(data['created_at']), saved.created_at)
        self.assertEqual(data, {
            'id': str(saved.pk), 'version': str(version.pk), 'author': str(user.pk),
            'author_name': user.first_name or user.username, 'text': text,
            'created_at': data['created_at'],
            'is_internal': version.status == DeliveryVersion.Status.DRAFT,
        })
        self.assertEqual(saved.is_internal, data['is_internal'])
        return data

    def test_three_roles_reload_review_comments_without_revealing_draft_comment(self):
        version = self.fixture_version(DeliveryVersion.Status.DRAFT)
        internal = self.publish_as(self.admin, version, 'Nota interna del borrador')
        self.assertTrue(internal['is_internal'])
        internal_before = Comment.objects.filter(pk=internal['id']).values().get()
        self.authenticate(self.client_user)
        self.assertEqual(self.client.get(self.detail_url(version)).status_code, 404)
        self.assertEqual(self.client.get(self.comments_url(version)).status_code, 404)
        self.assertEqual(self.publish(version, 'No permitido en borrador').status_code, 404)

        # Controlled state fixture in the test DB only; no submit-review or decision API.
        version.status = DeliveryVersion.Status.IN_REVIEW
        version.save(update_fields=['status'])
        versions_before = list(DeliveryVersion.objects.values())
        files_before = self.file_snapshot()
        self.listing(version, [])

        public = []
        for user, text in (
            (self.admin, 'Comentario de administración'),
            (self.collaborator, 'Comentario de colaboración'),
            (self.client_user, 'Comentario del cliente'),
        ):
            with self.subTest(role=user.role):
                public.append(self.publish_as(user, version, text))
                self.assertFalse(public[-1]['is_internal'])
                expected = public if user == self.client_user else [internal, *public]
                self.listing(version, expected)
                self.listing(version, expected)  # Reload, not the POST response.

        comments_before = list(Comment.objects.order_by('pk').values())
        for user in (self.admin, self.collaborator, self.client_user):
            with self.subTest(reloaded_role=user.role):
                self.authenticate(user)  # New HTTP client and session.
                detail = self.client.get(self.detail_url(version))
                self.assertEqual(detail.status_code, 200)
                self.assertEqual(detail.json()['status'], 'en_revision')
                self.assert_no_cache(detail)
                self.listing(version, public if user == self.client_user else [internal, *public])
        self.assertEqual(Comment.objects.filter(pk=internal['id']).values().get(), internal_before)
        self.assertEqual(list(Comment.objects.order_by('pk').values()), comments_before)
        self.assertEqual(list(DeliveryVersion.objects.values()), versions_before)
        self.assertEqual(self.file_snapshot(), files_before)

    def test_session_csrf_and_forged_metadata_cannot_publish(self):
        version = self.fixture_version(DeliveryVersion.Status.IN_REVIEW)
        self.assertEqual(self.client.get(self.comments_url(version)).status_code, 403)
        self.assertEqual(self.publish(version, 'Sin sesión').status_code, 403)
        token = self.client.get('/api/auth/csrf/').json()['csrfToken']
        credentials = {'username': self.admin.username, 'password': self.password}
        login = self.client.post('/api/auth/login/', credentials, content_type='application/json')
        self.assertEqual(login.status_code, 403)
        self.assertNotIn('sessionid', self.client.cookies)
        self.token = token
        self.assertEqual(self.publish(version, 'CSRF sin sesión').status_code, 403)

        for user in (self.admin, self.collaborator, self.client_user):
            self.authenticate(user)
            with self.subTest(role=user.role):
                for headers in ({}, {'HTTP_X_CSRFTOKEN': 'x' * 32}, {
                    'HTTP_X_CSRFTOKEN': self.token, 'HTTP_ORIGIN': 'https://ajeno.example.test',
                }):
                    denied = self.client.post(self.comments_url(version), {'text': 'Sin CSRF válido'},
                                              content_type='application/json', **headers)
                    self.assertEqual(denied.status_code, 403)
                    self.assert_no_cache(denied)
                for field, value in (
                    ('author', str(self.outsider.pk)), ('created_at', '2000-01-01T00:00:00Z'),
                ):
                    denied = self.publish(version, 'Autoría falsa', **{field: value})
                    self.assertEqual(denied.status_code, 400)
                    self.assertIn(field, denied.json())
                self.listing(version, [])
        self.assertFalse(Comment.objects.exists())

    def test_foreign_organization_and_unassigned_user_cannot_read_or_publish(self):
        version = self.fixture_version(DeliveryVersion.Status.IN_REVIEW)
        foreign = self.fixture_version(DeliveryVersion.Status.IN_REVIEW,
                                       deliverable=self.foreign_deliverable)
        own = self.publish_as(self.admin, version, 'Comentario del proyecto asignado')
        other = self.publish_as(self.admin, foreign, 'Comentario de otra organización')
        before = list(Comment.objects.order_by('pk').values())
        # client_user has a deliberately incompatible legacy assignment to foreign.
        # outsider has no assignment; sharing an organization alone is also insufficient.
        unassigned = self.fixture_version(DeliveryVersion.Status.IN_REVIEW,
                                          deliverable=self.other_deliverable)
        versions_before = list(DeliveryVersion.objects.order_by('pk').values())
        files_before = self.file_snapshot()
        for user, targets in ((self.client_user, (foreign, unassigned)),
                              (self.outsider, (version, foreign, unassigned))):
            self.authenticate(user)
            for target in targets:
                with self.subTest(user=user.username, version=target.pk):
                    for url in (self.detail_url(target), self.comments_url(target),
                                self.versions_url(target.deliverable)):
                        denied = self.client.get(url)
                        self.assertEqual(denied.status_code, 404)
                        self.assert_no_cache(denied)
                        self.assertNotIn(own['text'], denied.content.decode())
                        self.assertNotIn(other['text'], denied.content.decode())
                    denied = self.publish(target, 'Publicación ajena')
                    self.assertEqual(denied.status_code, 404)
                    self.assert_no_cache(denied)
        self.assertEqual(list(Comment.objects.order_by('pk').values()), before)
        self.assertEqual(list(DeliveryVersion.objects.order_by('pk').values()), versions_before)
        self.assertEqual(self.file_snapshot(), files_before)

    def test_selecting_versions_with_same_number_keeps_comments_by_uuid(self):
        second_deliverable = self.make_deliverable(self.project)
        first = self.fixture_version(DeliveryVersion.Status.IN_REVIEW)
        second = self.fixture_version(DeliveryVersion.Status.IN_REVIEW, deliverable=second_deliverable)
        self.assertEqual((first.number, second.number), (1, 1))
        self.assertNotEqual(first.pk, second.pk)
        first_comment = self.publish_as(self.collaborator, first, 'Solo primera entrega V1')
        second_comment = self.publish_as(self.client_user, second, 'Solo segunda entrega V1')
        before = list(Comment.objects.order_by('pk').values())
        versions_before = list(DeliveryVersion.objects.order_by('pk').values())
        files_before = self.file_snapshot()
        for user in (self.admin, self.collaborator, self.client_user):
            self.authenticate(user)
            for selected, expected in ((first, first_comment), (second, second_comment),
                                       (first, first_comment), (second, second_comment)):
                with self.subTest(role=user.role, selected=selected.pk):
                    versions = self.client.get(self.versions_url(selected.deliverable))
                    self.assertEqual(versions.status_code, 200)
                    self.assertEqual([row['id'] for row in versions.json()['results']], [str(selected.pk)])
                    detail = self.client.get(self.detail_url(selected))
                    self.assertEqual(detail.status_code, 200)
                    self.assertEqual(detail.json()['id'], str(selected.pk))
                    self.assertEqual(detail.json()['number'], 1)
                    self.listing(selected, [expected])
        self.assertEqual(list(Comment.objects.order_by('pk').values()), before)
        self.assertEqual(list(DeliveryVersion.objects.order_by('pk').values()), versions_before)
        self.assertEqual(self.file_snapshot(), files_before)
