import uuid

from django.test import Client, TestCase
from django.utils import timezone

from accounts.models import User
from deliveries.models import Comment, DeliveryVersion
from deliveries.test_versions import VersionFixtures
from projects.models import Membership


class CommentAccessTests(VersionFixtures, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_fixtures()
        cls.unassigned_client = User.objects.create_user(
            username='cliente.no.asignado', password=cls.password,
            role=User.Role.CLIENT, organization=cls.organization,
        )
        cls.foreign_client = User.objects.create_user(
            username='cliente.otra.organizacion', password=cls.password,
            role=User.Role.CLIENT, organization=cls.other_organization,
        )
        cls.no_organization = User.objects.create_user(
            username='cliente.sin.organizacion', password=cls.password, role=User.Role.CLIENT,
        )
        cls.inactive = User.objects.create_user(
            username='cuenta.inactiva', password=cls.password,
            role=User.Role.COLLABORATOR, is_active=False,
        )
        Membership.objects.create(project=cls.foreign_project, user=cls.foreign_client)
        # Invalid legacy assignments must not grant access, even with a direct UUID.
        for user in (cls.foreign_client, cls.no_organization, cls.inactive):
            Membership.objects.create(project=cls.project, user=user)

    def setUp(self):
        super().setUp()
        self.version = self.fixture_version('en_revision')

    def url(self, version=None):
        return f'/api/versions/{(version or self.version).pk}/comments/'

    def post_comment(self, data=None, version=None):
        return self.client.post(self.url(version), {'text': 'Comentario'} if data is None else data,
                                content_type='application/json', HTTP_X_CSRFTOKEN=self.token)

    def test_list_detail_and_post_matrix_by_actor_project_and_state(self):
        fixtures = []
        for deliverable in (self.deliverable, self.other_deliverable, self.foreign_deliverable):
            # Keep the approved fixture older than the open versions so this
            # access matrix retains its positive comment cases for every role.
            for number, state in enumerate(reversed(DeliveryVersion.Status.values), 10):
                version = self.fixture_version(state, number=number, deliverable=deliverable)
                public = Comment.objects.create(version=version, author=self.admin,
                                                text='Visible anterior', is_internal=False)
                internal = Comment.objects.create(version=version, author=self.admin,
                                                  text='Interno anterior', is_internal=True)
                fixtures.append((version, public, internal))
        actors = [
            (self.admin, {self.project.pk, self.other_project.pk, self.foreign_project.pk}),
            (self.collaborator, {self.project.pk}),
            (self.client_user, {self.project.pk}),
            (self.outsider, set()),
            (self.unassigned_client, set()),
            (self.foreign_client, {self.foreign_project.pk}),
            (self.no_organization, set()),
            (self.inactive, set()),
            (None, set()),
        ]
        accepted = 0
        for user, projects in actors:
            if user is None or not user.is_active:
                self.client = Client(enforce_csrf_checks=True)
                self.token = self.client.get('/api/auth/csrf/').json()['csrfToken']
                if user:
                    # Even a pre-existing session for an inactive account is denied.
                    self.client.force_login(user)
            else:
                self.authenticate(user)
            for version, public, internal in fixtures:
                is_client = user is not None and user.role == User.Role.CLIENT
                visible = version.deliverable.project_id in projects and not (
                    is_client and version.status == DeliveryVersion.Status.DRAFT)
                expected_read = 200 if visible else (403 if user is None or not user.is_active else 404)
                with self.subTest(user=user.username if user else 'anónimo',
                                  project=version.deliverable.project_id, state=version.status):
                    # Each cell starts with the same two prior comments.
                    before = list(Comment.objects.order_by('pk').values())
                    versions_before = list(DeliveryVersion.objects.order_by('pk').values())
                    detail = self.client.get(self.detail_url(version))
                    listing = self.client.get(self.url(version))
                    self.assertEqual(detail.status_code, expected_read, detail.content)
                    self.assertEqual(listing.status_code, expected_read, listing.content)
                    for response in (detail, listing):
                        self.assertIn('no-store', response['Cache-Control'])
                    if visible:
                        self.assertEqual(detail.json()['id'], str(version.pk))
                        self.assertEqual(detail.json()['status'], version.status)
                        expected_rows = [str(public.pk)] if is_client else [str(public.pk), str(internal.pk)]
                        self.assertEqual(listing.json()['count'], len(expected_rows))
                        self.assertEqual([row['id'] for row in listing.json()['results']], expected_rows)
                        self.assertIsNone(listing.json()['next'])
                        self.assertIsNone(listing.json()['previous'])
                    response = self.post_comment(version=version)
                    expected_post = (409 if version.status == DeliveryVersion.Status.APPROVED else 201) if visible else expected_read
                    self.assertEqual(response.status_code, expected_post, response.content)
                    self.assertIn('no-store', response['Cache-Control'])
                    if expected_post == 201:
                        accepted += 1
                        created = Comment.objects.get(pk=response.json()['id'])
                        self.assertEqual(created.author_id, user.pk)
                        self.assertEqual(created.version_id, version.pk)
                        self.assertEqual(created.is_internal, version.status == DeliveryVersion.Status.DRAFT)
                        created.delete()  # Test isolation between matrix cells, never an API operation.
                    self.assertEqual(list(Comment.objects.order_by('pk').values()), before)
                    self.assertEqual(list(DeliveryVersion.objects.order_by('pk').values()), versions_before)
        self.assertEqual(accepted, 16)  # 9 global admin + 3 collaborator + 2 per assigned client.

    def test_revocation_and_deactivation_apply_to_next_request_for_each_role(self):
        for user in (self.admin, self.collaborator, self.client_user):
            with self.subTest(role=user.role):
                self.authenticate(user)
                self.assertEqual(self.client.get(self.detail_url(self.version)).status_code, 200)
                self.assertEqual(self.client.get(self.url()).status_code, 200)
                self.assertEqual(self.post_comment().status_code, 201)
                before = list(Comment.objects.order_by('pk').values())
                if user.role != User.Role.ADMIN:
                    # Revoke via the existing authorized flow, in a separate session.
                    actor, token = self.client, self.token
                    self.authenticate(self.admin)
                    revoked = self.client.delete(
                        f'/api/projects/{self.project.pk}/participants/{user.pk}/',
                        HTTP_X_CSRFTOKEN=self.token,
                    )
                    self.assertEqual(revoked.status_code, 204)
                    self.client, self.token = actor, token
                    for url in (self.detail_url(self.version), self.url()):
                        self.assertEqual(self.client.get(url).status_code, 404)
                    self.assertEqual(self.post_comment().status_code, 404)
                    Membership.objects.create(project=self.project, user=user)
                    self.assertEqual(self.client.get(self.url()).status_code, 200)
                User.objects.filter(pk=user.pk).update(is_active=False)
                for url in (self.detail_url(self.version), self.url()):
                    self.assertEqual(self.client.get(url).status_code, 403)
                self.assertEqual(self.post_comment().status_code, 403)
                self.assertEqual(list(Comment.objects.order_by('pk').values()), before)
                User.objects.filter(pk=user.pk).update(is_active=True)

    def test_session_csrf_and_server_authorship(self):
        self.assertEqual(self.client.get(self.url()).status_code, 403)
        self.assertEqual(self.post_comment().status_code, 403)
        self.authenticate(self.collaborator)
        self.assertTrue(self.client.cookies['sessionid']['httponly'])
        self.assertEqual(self.client.post(self.url(), {'text': 'Sin CSRF'},
                                         content_type='application/json').status_code, 403)
        self.assertEqual(self.client.post(self.url(), '{JSON inválido',
                                         content_type='application/json').status_code, 403)
        response = self.client.post(self.url(), {'text': 'Origen ajeno'}, content_type='application/json',
                                    HTTP_X_CSRFTOKEN=self.token, HTTP_ORIGIN='https://ajeno.example.test')
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Comment.objects.exists())
        before = timezone.now()
        response = self.post_comment({'text': '  <script>texto escapado</script>\n '})
        after = timezone.now()
        self.assertEqual(response.status_code, 201, response.content)
        comment = Comment.objects.get()
        self.assertEqual(comment.pk.version, 4)
        self.assertEqual(comment.version_id, self.version.pk)
        self.assertEqual(comment.author_id, self.collaborator.pk)
        self.assertEqual(comment.text, '<script>texto escapado</script>')
        self.assertFalse(comment.is_internal)
        self.assertLessEqual(before, comment.created_at)
        self.assertLessEqual(comment.created_at, after)
        data = response.json()
        self.assertEqual(set(data), {'id', 'version', 'author', 'author_name', 'text', 'created_at', 'is_internal'})
        for field, expected in [('id', comment.pk), ('version', self.version.pk), ('author', self.collaborator.pk)]:
            self.assertIsInstance(data[field], str)
            self.assertEqual(data[field], str(expected))
        self.assertEqual(data['author_name'], self.collaborator.first_name)
        self.assertEqual(data['text'], comment.text)
        listing = self.client.get(self.url())
        self.assertEqual(listing.json()['results'], [data])
        for result in [response, listing]:
            for directive in ('private', 'no-store', 'no-cache', 'must-revalidate'):
                self.assertIn(directive, result['Cache-Control'])

    def test_allowed_roles_states_and_trimmed_boundaries(self):
        for user in (self.admin, self.collaborator, self.client_user):
            self.authenticate(user)
            for state in ['en_revision', 'cambios_solicitados']:
                self.version.status = state
                self.version.save(update_fields=['status'])
                for text in [' x ', '  ' + 'á' * 2000 + '\n']:
                    with self.subTest(role=user.role, state=state, length=len(text)):
                        response = self.post_comment({'text': text})
                        self.assertEqual(response.status_code, 201, response.content)
                        self.assertEqual(response.json()['text'], text.strip())
                        self.assertFalse(response.json()['is_internal'])
                        self.assertEqual(response.json()['author'], str(user.pk))
                        self.assertEqual(response.json()['author_name'], user.first_name or user.username)

    def test_invalid_text_and_non_object_input(self):
        self.authenticate(self.collaborator)
        invalid = [{}, {'text': ''}, {'text': ' \t\n'}, {'text': 'a' * 2001}, {'text': None},
                   {'text': 123}, {'text': True}, {'text': []}, {'text': {}}, [], 'texto']
        for data in invalid:
            with self.subTest(data=data):
                response = self.post_comment(data)
                self.assertEqual(response.status_code, 400, response.content)
                self.assertTrue(response.json())
                self.assertFalse(Comment.objects.exists())

    def test_all_server_fields_and_unknown_fields_rejected(self):
        self.authenticate(self.client_user)
        for field, value in {'id': str(uuid.uuid4()), 'version': str(uuid.uuid4()),
                             'author': str(self.admin.pk), 'author_name': 'Suplantado',
                             'created_at': '2000-01-01T00:00:00Z', 'is_internal': False,
                             'unexpected': 'ignorado'}.items():
            for supplied in [value, None, '']:
                with self.subTest(field=field, supplied=supplied):
                    response = self.post_comment({'text': 'Válido', field: supplied})
                    self.assertEqual(response.status_code, 400)
                    self.assertIn(field, response.json())
                    self.assertFalse(Comment.objects.exists())

    def test_hidden_objects_return_404_before_input_or_closed_state(self):
        other = self.fixture_version('aprobada', deliverable=self.other_deliverable)
        foreign = self.fixture_version('en_revision', deliverable=self.foreign_deliverable)
        draft = self.fixture_version('borrador', number=2)
        missing = DeliveryVersion(id=uuid.uuid4())
        for user, versions in [(self.collaborator, [other, foreign, missing]),
                               (self.client_user, [other, foreign, draft, missing]),
                               (self.outsider, [self.version, other, foreign, draft, missing])]:
            self.authenticate(user)
            for version in versions:
                with self.subTest(role=user.role, version=version.pk):
                    self.assertEqual(self.client.get(self.url(version)).status_code, 404)
                    response = self.post_comment({'text': '', 'author': str(self.admin.pk)}, version)
                    self.assertEqual(response.status_code, 404)
                    self.assertEqual(set(response.json()), {'detail'})
                    response = self.client.post(self.url(version), '{JSON inválido',
                                                content_type='application/json', HTTP_X_CSRFTOKEN=self.token)
                    self.assertEqual(response.status_code, 404)
        self.assertFalse(Comment.objects.exists())

    def test_revoked_inactive_and_incompatible_organization(self):
        self.authenticate(self.client_user)
        Membership.objects.filter(project=self.project, user=self.client_user).delete()
        for method in (lambda: self.client.get(self.url()), self.post_comment):
            self.assertEqual(method().status_code, 404)
        Membership.objects.create(project=self.project, user=self.client_user)
        User.objects.filter(pk=self.client_user.pk).update(organization=self.other_organization)
        self.assertEqual(self.client.get(self.url()).status_code, 404)
        self.assertEqual(self.post_comment().status_code, 404)
        User.objects.filter(pk=self.client_user.pk).update(is_active=False)
        self.assertEqual(self.client.get(self.url()).status_code, 403)
        self.assertEqual(self.post_comment().status_code, 403)
        self.assertFalse(Comment.objects.exists())

    def test_draft_comments_remain_internal_after_review_and_approval(self):
        self.version.status = 'borrador'
        self.version.save(update_fields=['status'])
        for user in [self.admin, self.collaborator]:
            self.authenticate(user)
            self.assertEqual(self.client.get(self.url()).status_code, 200)
            response = self.post_comment()
            self.assertEqual(response.status_code, 201)
            self.assertTrue(response.json()['is_internal'])
        internal = list(Comment.objects.order_by('pk').values())
        self.authenticate(self.client_user)
        self.assertEqual(self.client.get(self.url()).status_code, 404)
        self.assertEqual(self.post_comment().status_code, 404)
        for status in ['en_revision', 'cambios_solicitados', 'aprobada']:
            self.version.status = status
            self.version.save(update_fields=['status'])
            self.assertEqual(self.client.get(self.url()).json(),
                             {'count': 0, 'next': None, 'previous': None, 'results': []})
        self.assertEqual(list(Comment.objects.order_by('pk').values()), internal)
        for user in [self.admin, self.collaborator]:
            self.authenticate(user)
            self.assertEqual(self.client.get(self.url()).json()['count'], 2)

    def test_filter_before_pagination_count_and_stable_order(self):
        timestamp = timezone.now()
        for index in range(1, 48):
            Comment.objects.create(id=uuid.UUID(int=index), version=self.version, author=self.admin,
                                   text=f'Comentario {index}', is_internal=index % 2 == 0)
        Comment.objects.update(created_at=timestamp)
        other = self.fixture_version('en_revision', number=2)
        Comment.objects.create(version=other, author=self.admin, text='Otra versión', is_internal=False)
        for user, count, expected in [(self.admin, 47, range(1, 48)),
                                      (self.collaborator, 47, range(1, 48)),
                                      (self.client_user, 24, range(1, 48, 2))]:
            self.authenticate(user)
            rows = []
            for page in range(1, (count + 19) // 20 + 1):
                data = self.client.get(self.url() + f'?page={page}').json()
                self.assertEqual(data['count'], count)
                self.assertEqual(set(data), {'count', 'next', 'previous', 'results'})
                self.assertEqual(len(data['results']), min(20, count - (page - 1) * 20))
                self.assertEqual(data['previous'] is not None, page > 1)
                self.assertEqual(data['next'] is not None, page * 20 < count)
                rows.extend(data['results'])
            self.assertEqual([row['id'] for row in rows], [str(uuid.UUID(int=n)) for n in expected])
            if user == self.client_user:
                self.assertTrue(all(row['is_internal'] is False for row in rows))

    def test_draft_to_review_does_not_disclose_internal_pagination(self):
        # Controlled state fixture in the test database, not a simulated send API.
        self.version.status = DeliveryVersion.Status.DRAFT
        self.version.save(update_fields=['status'])
        Comment.objects.bulk_create([
            Comment(version=self.version, author=self.admin, text=f'Secreto interno {index}', is_internal=True)
            for index in range(43)
        ])
        self.authenticate(self.client_user)
        self.assertEqual(self.client.get(self.url()).status_code, 404)
        self.assertEqual(self.client.get(self.detail_url(self.version)).status_code, 404)
        self.version.status = DeliveryVersion.Status.IN_REVIEW
        self.version.save(update_fields=['status'])
        self.assertEqual(self.client.get(self.detail_url(self.version)).status_code, 200)
        self.assertEqual(self.client.get(self.url()).json(),
                         {'count': 0, 'next': None, 'previous': None, 'results': []})
        self.assertEqual(self.client.get(self.url() + '?page=2').status_code, 404)
        for index in range(20):
            Comment.objects.create(version=self.version, author=self.admin,
                                   text=f'Visible {index}', is_internal=False)
        first = self.client.get(self.url()).json()
        self.assertEqual(first['count'], 20)
        self.assertIsNone(first['next'])
        self.assertIsNone(first['previous'])
        self.assertEqual(len(first['results']), 20)
        # Adding hidden rows cannot change links, count or any visible response field.
        Comment.objects.create(version=self.version, author=self.admin, text='Otro secreto', is_internal=True)
        self.assertEqual(self.client.get(self.url()).json(), first)
        self.assertEqual(self.client.get(self.url() + '?page=2').status_code, 404)
        response = self.post_comment({'text': 'Visible desde el cliente'})
        self.assertEqual(response.status_code, 201)
        first = self.client.get(self.url()).json()
        self.assertEqual(first['count'], 21)
        self.assertTrue(first['next'].endswith('?page=2'))
        self.assertIsNone(first['previous'])
        second = self.client.get(first['next']).json()
        self.assertEqual(second['count'], 21)
        self.assertIsNone(second['next'])
        self.assertIsNotNone(second['previous'])
        self.assertEqual([row['id'] for row in second['results']], [response.json()['id']])
        self.assertTrue(all(not row['is_internal'] for row in first['results'] + second['results']))
        self.assertEqual(Comment.objects.filter(is_internal=True).count(), 44)

    def test_approved_visible_returns_409_before_invalid_input_and_is_immutable(self):
        self.version.status = 'aprobada'
        self.version.save(update_fields=['status'])
        Comment.objects.create(version=self.version, author=self.admin, text='Anterior', is_internal=False)
        before = list(DeliveryVersion.objects.values()), list(Comment.objects.values()), self.file_snapshot()
        for user in [self.admin, self.collaborator, self.client_user]:
            self.authenticate(user)
            self.assertEqual(self.client.get(self.url()).json()['count'], 1)
            for data in [{'text': 'Nuevo'}, {'text': '', 'author': str(self.admin.pk)}]:
                self.assertEqual(self.post_comment(data).status_code, 409)
            response = self.client.post(self.url(), '{JSON inválido', content_type='application/json',
                                        HTTP_X_CSRFTOKEN=self.token)
            self.assertEqual(response.status_code, 409)
        self.assertEqual((list(DeliveryVersion.objects.values()), list(Comment.objects.values()),
                          self.file_snapshot()), before)

    def test_no_patch_delete_or_reassignment_to_new_version(self):
        self.authenticate(self.admin)
        response = self.post_comment()
        comment = Comment.objects.get(pk=response.json()['id'])
        before = list(Comment.objects.values())
        for url in [self.url(), self.url() + f'{comment.pk}/']:
            for method in ['patch', 'put', 'delete']:
                response = getattr(self.client, method)(url, {'text': 'Cambiado'},
                                                       content_type='application/json', HTTP_X_CSRFTOKEN=self.token)
                self.assertIn(response.status_code, [404, 405])
        next_version = self.fixture_version('borrador', number=2)
        self.assertEqual(self.client.get(self.url(next_version)).json()['count'], 0)
        self.assertEqual(list(Comment.objects.values()), before)

    def test_repeating_post_creates_distinct_comments_without_idempotency_promise(self):
        self.authenticate(self.client_user)
        first = self.post_comment().json()
        second = self.post_comment().json()
        self.assertNotEqual(first['id'], second['id'])
        self.assertEqual(Comment.objects.count(), 2)


