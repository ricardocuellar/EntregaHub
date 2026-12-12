import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from django.conf import settings
from django.db import DatabaseError, IntegrityError, close_old_connections, connection, models, transaction
from django.db.models.deletion import ProtectedError
from django.test import Client, TestCase, TransactionTestCase
from django.utils import timezone

from accounts.models import User
from deliveries.models import Comment, Deliverable, DeliveryVersion
from deliveries.test_versions import VersionFixtures
from projects.models import Membership, Project


class CommentModelTests(VersionFixtures, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_fixtures()

    def setUp(self):
        super().setUp()
        self.version = self.fixture_version(DeliveryVersion.Status.DRAFT)

    def make_comment(self, **overrides):
        fields = {
            'version': self.version,
            # No versions, deliverables or memberships refer to this author.
            'author': self.outsider,
            'text': 'Comentario ficticio de prueba',
            'is_internal': True,
        }
        fields.update(overrides)
        return Comment.objects.create(**fields)

    def test_direct_uuid4_primary_key(self):
        pk = Comment._meta.pk
        self.assertIn('id', Comment.__dict__)
        self.assertEqual(pk.name, 'id')
        self.assertIsInstance(pk, models.UUIDField)
        self.assertIs(pk.default, uuid.uuid4)
        self.assertFalse(pk.editable)
        first, second = self.make_comment(), self.make_comment()
        for comment in (first, second):
            comment.refresh_from_db()
            self.assertIsInstance(comment.pk, uuid.UUID)
            self.assertEqual(comment.pk.version, 4)
        self.assertNotEqual(first.pk, second.pk)

    def test_required_relations_and_persisted_content(self):
        before = timezone.now()
        comment = self.make_comment()
        after = timezone.now()
        comment.refresh_from_db()
        self.assertEqual(comment.version, self.version)
        self.assertEqual(comment.author, self.outsider)
        self.assertEqual(comment.text, 'Comentario ficticio de prueba')
        self.assertLessEqual(before, comment.created_at)
        self.assertLessEqual(comment.created_at, after)
        for name, related in (('version', self.version), ('author', self.outsider)):
            with self.subTest(field=name):
                field = Comment._meta.get_field(name)
                self.assertIsInstance(field, models.ForeignKey)
                self.assertIs(field.remote_field.on_delete, models.PROTECT)
                self.assertIs(field.remote_field.model, type(related))
                self.assertIs(field.target_field, related._meta.pk)
                self.assertFalse(field.null)
        self.assertEqual(Comment._meta.get_field('author').swappable_setting, 'AUTH_USER_MODEL')
        self.assertEqual(self.outsider._meta.label, settings.AUTH_USER_MODEL)
        text = Comment._meta.get_field('text')
        self.assertIsInstance(text, models.TextField)
        self.assertEqual(text.max_length, 2000)
        self.assertFalse(text.blank)
        self.assertTrue(Comment._meta.get_field('created_at').auto_now_add)

    def test_visibility_is_required_without_default_and_not_editable(self):
        field = Comment._meta.get_field('is_internal')
        self.assertIsInstance(field, models.BooleanField)
        self.assertFalse(field.null)
        self.assertFalse(field.blank)
        self.assertFalse(field.editable)
        self.assertFalse(field.has_default())
        fields = {'version': self.version, 'author': self.outsider, 'text': 'Prueba'}
        for visibility in ({}, {'is_internal': None}):
            with self.subTest(visibility=visibility):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    Comment.objects.create(**fields, **visibility)
        self.assertFalse(Comment.objects.exists())

    def test_explicit_visibility_snapshot_survives_version_state_changes(self):
        # Explicit test fixtures; the future write flow must derive visibility
        # from the authorized version's state when creating the comment.
        internal = self.make_comment()
        expected = Comment.objects.filter(pk=internal.pk).values().get()
        for status in (DeliveryVersion.Status.IN_REVIEW,
                       DeliveryVersion.Status.CHANGES_REQUESTED,
                       DeliveryVersion.Status.APPROVED):
            with self.subTest(status=status):
                self.version.status = status
                self.version.save(update_fields=['status'])
                internal.refresh_from_db()
                self.assertTrue(internal.is_internal)
                self.assertEqual(Comment.objects.filter(pk=internal.pk).values().get(), expected)
        for number, status in enumerate((DeliveryVersion.Status.IN_REVIEW,
                                         DeliveryVersion.Status.CHANGES_REQUESTED), 2):
            version = self.fixture_version(status, number=number)
            public = self.make_comment(version=version, is_internal=False)
            version.status = DeliveryVersion.Status.APPROVED
            version.save(update_fields=['status'])
            public.refresh_from_db()
            self.assertFalse(public.is_internal)
            self.assertEqual(public.version_id, version.pk)
        self.assertEqual(internal.version_id, self.version.pk)

    def test_ordering_by_created_at_then_uuid_breaks_timestamp_ties(self):
        higher = self.make_comment(id=uuid.UUID('00000000-0000-4000-8000-000000000002'))
        lower = self.make_comment(id=uuid.UUID('00000000-0000-4000-8000-000000000001'))
        earlier = self.make_comment(id=uuid.UUID('00000000-0000-4000-8000-000000000003'))
        timestamp = timezone.now()
        Comment.objects.filter(pk__in=[higher.pk, lower.pk]).update(created_at=timestamp)
        Comment.objects.filter(pk=earlier.pk).update(created_at=timestamp - timezone.timedelta(days=1))
        self.assertEqual(Comment._meta.ordering, ['created_at', 'id'])
        self.assertEqual(list(Comment.objects.values_list('pk', flat=True)),
                         [earlier.pk, lower.pk, higher.pk])

    def test_comment_protects_version_and_preserves_pdf(self):
        comment = self.make_comment()
        files = self.file_snapshot()
        with self.assertRaises(ProtectedError) as error:
            self.version.delete()
        self.assertEqual(set(error.exception.protected_objects), {comment})
        self.assertTrue(DeliveryVersion.objects.filter(pk=self.version.pk).exists())
        self.assertTrue(Comment.objects.filter(pk=comment.pk, version=self.version).exists())
        self.assertEqual(self.file_snapshot(), files)

    def test_comment_alone_protects_its_author(self):
        comment = self.make_comment()
        with self.assertRaises(ProtectedError) as error:
            self.outsider.delete()
        self.assertEqual(set(error.exception.protected_objects), {comment})
        self.assertTrue(type(self.outsider).objects.filter(pk=self.outsider.pk).exists())
        self.assertTrue(Comment.objects.filter(pk=comment.pk, author=self.outsider).exists())


class CommentApiTests(VersionFixtures, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_fixtures()

    def setUp(self):
        super().setUp()
        self.version = self.fixture_version('en_revision')

    def url(self, version=None):
        return f'/api/versions/{(version or self.version).pk}/comments/'

    def post_comment(self, data=None, version=None):
        return self.client.post(self.url(version), {'text': 'Comentario'} if data is None else data,
                                content_type='application/json', HTTP_X_CSRFTOKEN=self.token)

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


class CommentTransactionTests(VersionFixtures, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.assertEqual(connection.vendor, 'postgresql')
        self.create_fixtures()
        self.version = self.fixture_version('en_revision')
        self.authenticate(self.collaborator)

    def post_comment(self):
        return self.client.post(f'/api/versions/{self.version.pk}/comments/', {'text': 'Concurrente'},
                                content_type='application/json', HTTP_X_CSRFTOKEN=self.token)

    def race(self, change, *, initial='en_revision'):
        self.version.status = initial
        self.version.save(update_fields=['status'])
        reached_lock = Event()

        def worker():
            close_old_connections()
            locks = []
            try:
                def observe(execute, sql, params, many, context):
                    if 'FOR UPDATE' in sql:
                        table = sql.split('FROM "', 1)[1].split('"', 1)[0]
                        locks.append(table)
                        if table == 'projects_project':
                            reached_lock.set()
                    return execute(sql, params, many, context)
                with connection.execute_wrapper(observe):
                    response = self.post_comment()
                return response.status_code, response.json(), locks
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                Project.objects.select_for_update().get(pk=self.project.pk)
                User.objects.select_for_update().get(pk=self.collaborator.pk)
                Deliverable.objects.select_for_update().get(pk=self.deliverable.pk)
                DeliveryVersion.objects.select_for_update().get(pk=self.version.pk)
                future = pool.submit(worker)
                self.assertTrue(reached_lock.wait(timeout=10), 'El POST no alcanzó el bloqueo del proyecto.')
                change()
            return future.result(timeout=20)

    def test_locked_state_sets_visibility_and_lock_order(self):
        result = self.race(lambda: DeliveryVersion.objects.filter(pk=self.version.pk).update(status='en_revision'),
                           initial='borrador')
        self.assertEqual(result[0], 201, result[1])
        self.assertFalse(result[1]['is_internal'])
        self.assertFalse(Comment.objects.get().is_internal)
        self.assertEqual(result[2], ['projects_project', 'accounts_user', 'deliveries_deliverable',
                                     'deliveries_deliveryversion'])

    def test_concurrent_approval_prevents_comment(self):
        result = self.race(lambda: DeliveryVersion.objects.filter(pk=self.version.pk).update(status='aprobada'))
        self.assertEqual(result[0], 409)
        self.assertFalse(Comment.objects.exists())

    def test_concurrent_revocation_prevents_comment(self):
        result = self.race(lambda: Membership.objects.filter(project=self.project, user=self.collaborator).delete())
        self.assertEqual(result[0], 404)
        self.assertFalse(Comment.objects.exists())

    def test_concurrent_deactivation_prevents_comment(self):
        result = self.race(lambda: User.objects.filter(pk=self.collaborator.pk).update(is_active=False))
        self.assertEqual(result[0], 404)
        self.assertFalse(Comment.objects.exists())

    def test_concurrent_role_change_hides_draft(self):
        result = self.race(lambda: User.objects.filter(pk=self.collaborator.pk).update(
            role=User.Role.CLIENT, organization=self.organization), initial='borrador')
        self.assertEqual(result[0], 404)
        self.assertFalse(Comment.objects.exists())

    def test_concurrent_organization_change_prevents_comment(self):
        User.objects.filter(pk=self.collaborator.pk).update(role=User.Role.CLIENT, organization=self.organization)
        result = self.race(lambda: User.objects.filter(pk=self.collaborator.pk).update(organization=self.other_organization))
        self.assertEqual(result[0], 404)
        self.assertFalse(Comment.objects.exists())

    def test_commit_failure_rolls_back_comment(self):
        before = list(DeliveryVersion.objects.values()), self.file_snapshot()
        client = Client(enforce_csrf_checks=True, raise_request_exception=False)
        client.cookies = self.client.cookies
        with patch.object(connection, 'commit', side_effect=DatabaseError('fallo simulado')):
            response = client.post(f'/api/versions/{self.version.pk}/comments/', {'text': 'No confirmado'},
                                   content_type='application/json', HTTP_X_CSRFTOKEN=self.token)
        self.assertEqual(response.status_code, 500)
        self.assertFalse(Comment.objects.exists())
        self.assertEqual((list(DeliveryVersion.objects.values()), self.file_snapshot()), before)
