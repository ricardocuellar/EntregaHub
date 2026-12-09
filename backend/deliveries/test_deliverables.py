import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.conf import settings
from django.contrib.sessions.models import Session
from django.db import close_old_connections, connection, models, transaction
from django.db.models.deletion import ProtectedError
from django.test import Client, TestCase, TransactionTestCase
from django.utils import timezone

from accounts.models import User
from deliveries.models import Deliverable
from projects.models import Membership, Organization, Project


class DeliverableApiTests(TestCase):
    password = 'Ficticia-entregables-482!'

    @classmethod
    def setUpTestData(cls):
        cls.organization = Organization.objects.create(name='Organización ficticia')
        cls.other_organization = Organization.objects.create(name='Organización ajena')
        cls.project = Project.objects.create(organization=cls.organization, title='Asignado')
        cls.unassigned = Project.objects.create(organization=cls.organization, title='Sin asignar')
        cls.foreign = Project.objects.create(organization=cls.other_organization, title='Ajeno')
        cls.admin = User.objects.create_user(
            username='admin.entregables', password=cls.password, role=User.Role.ADMIN,
        )
        cls.collaborator = User.objects.create_user(
            username='colaborador.entregables', password=cls.password, role=User.Role.COLLABORATOR,
        )
        cls.client_user = User.objects.create_user(
            username='cliente.entregables', password=cls.password,
            role=User.Role.CLIENT, organization=cls.organization,
        )
        cls.outsider = User.objects.create_user(
            username='ajeno.entregables', password=cls.password, role=User.Role.COLLABORATOR,
        )
        for user in (cls.collaborator, cls.client_user):
            Membership.objects.create(project=cls.project, user=user)
        cls.deliverable = Deliverable.objects.create(
            project=cls.project, title='Existente', description='Descripción privada',
            target_date='2000-01-01', created_by=cls.admin,
        )
        cls.hidden = Deliverable.objects.create(
            project=cls.foreign, title='Entregable ajeno', target_date='2000-01-01',
            created_by=cls.admin,
        )

    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)
        self.token = None

    def list_url(self, project=None):
        return f'/api/projects/{(project or self.project).pk}/deliverables/'

    def detail_url(self, deliverable=None):
        return f'/api/deliverables/{(deliverable or self.deliverable).pk}/'

    def authenticate(self, user):
        self.client = Client(enforce_csrf_checks=True)
        token = self.client.get('/api/auth/csrf/').json()['csrfToken']
        response = self.client.post('/api/auth/login/', {
            'username': user.username, 'password': self.password,
        }, content_type='application/json', HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 200)
        self.token = response.json()['csrfToken']

    def request(self, method, url=None, data=None, **headers):
        if self.token:
            headers.setdefault('HTTP_X_CSRFTOKEN', self.token)
        response = self.client.generic(
            method, url or self.list_url(), data=json.dumps(data or {}),
            content_type='application/json', **headers,
        )
        for directive in ('no-cache', 'no-store', 'must-revalidate', 'private'):
            self.assertIn(directive, response.headers['Cache-Control'])
        return response

    def data(self, **changes):
        return {'title': '  Entregable nuevo  ', 'description': '  Texto nuevo  ',
                'target_date': '2000-01-01', **changes}

    def snapshot(self, include_deliverables=True):
        existing = (User, Organization, Project, Membership, Session)
        return {
            model._meta.label: list(model.objects.order_by('pk').values())
            for model in existing + ((Deliverable,) if include_deliverables else ())
        }

    def test_admin_and_assigned_collaborator_create_with_server_authorship_and_preserve_data(self):
        for user in (self.admin, self.collaborator):
            with self.subTest(role=user.role):
                self.authenticate(user)
                before = self.snapshot(include_deliverables=False)
                existing = list(Deliverable.objects.order_by('pk').values())
                started = timezone.now()
                response = self.request('POST', data=self.data())
                self.assertEqual(response.status_code, 201)
                row = response.json()
                deliverable = Deliverable.objects.get(pk=row['id'])
                self.assertEqual(uuid.UUID(row['id']).version, 4)
                self.assertEqual(deliverable.project_id, self.project.pk)
                self.assertEqual(deliverable.created_by_id, user.pk)
                self.assertGreaterEqual(deliverable.created_at, started)
                self.assertLessEqual(deliverable.created_at, timezone.now())
                self.assertEqual(row, {
                    'id': str(deliverable.pk), 'project': str(self.project.pk),
                    'title': 'Entregable nuevo', 'description': 'Texto nuevo',
                    'target_date': '2000-01-01', 'created_by': str(user.pk),
                    'created_at': deliverable.created_at.isoformat().replace('+00:00', 'Z'),
                })
                for field in ('id', 'project', 'created_by'):
                    self.assertIsInstance(row[field], str)
                    self.assertEqual(str(uuid.UUID(row[field])), row[field])
                # Una fecha pasada no limita consulta ni creación.
                self.assertEqual(self.request('GET', self.detail_url(deliverable)).json(), row)
                self.assertIn(row, self.request('GET').json()['results'])
                self.assertEqual(self.snapshot(include_deliverables=False), before)
                self.assertEqual(list(Deliverable.objects.exclude(pk=deliverable.pk)
                                      .order_by('pk').values()), existing)

    def test_admin_can_create_in_unassigned_project(self):
        self.authenticate(self.admin)
        response = self.request('POST', self.list_url(self.foreign), self.data())
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['project'], str(self.foreign.pk))
        self.assertEqual(response.json()['created_by'], str(self.admin.pk))

    def test_client_cannot_create_and_outsider_cannot_access_or_create(self):
        for user, expected in ((self.client_user, 403), (self.outsider, 404)):
            self.authenticate(user)
            before = self.snapshot()
            for attempt in range(2):
                with self.subTest(user=user.username, attempt=attempt):
                    response = self.request('POST', data=self.data())
                    self.assertEqual(response.status_code, expected)
                    self.assertEqual(self.snapshot(), before)
            self.assertEqual(self.request('GET', self.detail_url()).status_code, 404)
        self.assertEqual(self.request('GET').status_code, 404)

    def test_hidden_and_missing_projects_and_details_return_404(self):
        self.authenticate(self.collaborator)
        before = self.snapshot()
        missing = self.request('GET', f'/api/deliverables/{uuid.uuid4()}/')
        self.assertEqual(missing.status_code, 404)
        hidden = self.request('GET', self.detail_url(self.hidden))
        self.assertEqual(hidden.status_code, 404)
        self.assertEqual(hidden.json(), missing.json())
        for project_id in (self.unassigned.pk, self.foreign.pk, uuid.uuid4()):
            for method in ('GET', 'POST'):
                with self.subTest(project=project_id, method=method):
                    response = self.request(
                        method, f'/api/projects/{project_id}/deliverables/', self.data(),
                    )
                    self.assertEqual(response.status_code, 404)
                    self.assertNotIn(self.hidden.title, response.content.decode())
        self.assertEqual(self.snapshot(), before)

    def test_client_has_empty_list_and_no_detail_without_visible_versions(self):
        self.authenticate(self.client_user)
        before = self.snapshot()
        response = self.request('GET')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            'count': 0, 'next': None, 'previous': None, 'results': [],
        })
        detail = self.request('GET', self.detail_url())
        self.assertEqual(detail.status_code, 404)
        self.assertNotIn(self.deliverable.title, detail.content.decode())
        self.assertEqual(self.request('GET', self.list_url() + '?page=2').status_code, 404)
        # Ni siquiera una asignación inconsistente cruza la organización.
        Membership.objects.create(project=self.foreign, user=self.client_user)
        self.assertEqual(self.request('GET', self.list_url(self.foreign)).status_code, 404)
        self.assertEqual(self.request('GET', self.detail_url(self.hidden)).status_code, 404)
        Membership.objects.filter(project=self.foreign, user=self.client_user).delete()
        self.assertEqual(self.snapshot(), before)

    def test_revocation_and_deactivation_block_subsequent_requests(self):
        self.authenticate(self.collaborator)
        self.assertEqual(self.request('GET', self.detail_url()).status_code, 200)
        Membership.objects.filter(user=self.collaborator, project=self.project).delete()
        before = self.snapshot()
        for method, url in (('GET', self.list_url()), ('POST', self.list_url()),
                            ('GET', self.detail_url())):
            self.assertEqual(self.request(method, url, self.data()).status_code, 404)
        self.assertEqual(self.snapshot(), before)
        self.authenticate(self.admin)
        User.objects.filter(pk=self.admin.pk).update(is_active=False)
        before = self.snapshot()
        for method, url in (('GET', self.list_url()), ('POST', self.list_url()),
                            ('GET', self.detail_url())):
            self.assertEqual(self.request(method, url, self.data()).status_code, 403)
        self.assertEqual(self.snapshot(), before)

    def test_anonymous_requests_are_rejected(self):
        before = self.snapshot()
        for method, url in (('GET', self.list_url()), ('POST', self.list_url()),
                            ('GET', self.detail_url())):
            self.assertEqual(self.request(method, url, self.data()).status_code, 403)
        self.assertEqual(self.snapshot(), before)

    def test_authenticated_writes_require_csrf_and_trusted_origin(self):
        self.authenticate(self.collaborator)
        before = self.snapshot()
        token, self.token = self.token, None
        for headers in ({}, {'HTTP_X_CSRFTOKEN': 'invalido'},
                        {'HTTP_X_CSRFTOKEN': token, 'HTTP_ORIGIN': 'https://ajeno.example.test'}):
            with self.subTest(headers=headers):
                self.assertEqual(self.request('POST', data=self.data(), **headers).status_code, 403)
        self.assertEqual(self.snapshot(), before)

    def test_validation_rejects_invalid_values_without_changes(self):
        self.authenticate(self.admin)
        before = self.snapshot()
        for field, invalid_values in (
            ('title', ('', ' \n\t ', None, 'x' * 151, [], {})),
            ('description', (None, 'x' * 2001, [], {})),
            ('target_date', ('', None, '2026-02-30', 'no-fecha', '2026-12-08T12:00:00Z', [], {})),
        ):
            for value in invalid_values:
                with self.subTest(field=field, value=value):
                    response = self.request('POST', data=self.data(**{field: value}))
                    self.assertEqual(response.status_code, 400)
                    self.assertIn(field, response.json())
        for field in ('title', 'target_date'):
            data = self.data()
            del data[field]
            response = self.request('POST', data=data)
            self.assertEqual(response.status_code, 400)
            self.assertIn(field, response.json())
        self.assertEqual(self.snapshot(), before)

    def test_trimmed_boundaries_optional_and_blank_description(self):
        self.authenticate(self.collaborator)
        response = self.request('POST', data=self.data(
            title=' \t' + 'x' * 150 + '\n ', description=' ' + 'y' * 2000 + ' ',
        ))
        self.assertEqual(response.status_code, 201)
        deliverable = Deliverable.objects.get(pk=response.json()['id'])
        self.assertEqual(deliverable.title, 'x' * 150)
        self.assertEqual(deliverable.description, 'y' * 2000)
        for description in ('', ' \t\n ', None):
            data = self.data(title=' x ')
            if description is None:
                del data['description']
            else:
                data['description'] = description
            response = self.request('POST', data=data)
            self.assertEqual(response.status_code, 201)
            deliverable = Deliverable.objects.get(pk=response.json()['id'])
            self.assertEqual(deliverable.title, 'x')
            self.assertEqual(deliverable.description, '')

    def test_server_fields_are_rejected_even_with_same_values_or_null(self):
        self.authenticate(self.collaborator)
        before = self.snapshot()
        for field, values in (
            ('id', (str(uuid.uuid4()), None)),
            ('project', (str(self.project.pk), str(self.foreign.pk), None)),
            ('created_by', (str(self.collaborator.pk), str(self.admin.pk), None)),
            ('created_at', ('2000-01-01T00:00:00Z', None)),
        ):
            for value in values:
                for attempt in range(2):
                    with self.subTest(field=field, value=value, attempt=attempt):
                        response = self.request('POST', data=self.data(**{field: value}))
                        self.assertEqual(response.status_code, 400)
                        self.assertIn(field, response.json())
                        self.assertEqual(self.snapshot(), before)

    def test_pagination_filters_before_count_and_orders_by_created_at_then_uuid(self):
        self.authenticate(self.collaborator)
        rows = [self.deliverable] + Deliverable.objects.bulk_create([
            Deliverable(project=self.project, title=f'Paginado {index}', target_date='2000-01-01',
                        created_by=self.admin) for index in range(22)
        ])
        # Intercalar IDs y empatar fechas comprueba el segundo criterio de orden.
        same_time = timezone.now()
        Deliverable.objects.filter(project=self.project).update(created_at=same_time)
        first_id = max(row.pk for row in rows)
        Deliverable.objects.filter(pk=first_id).update(created_at=self.deliverable.created_at)
        expected = [str(first_id)] + sorted(str(row.pk) for row in rows if row.pk != first_id)
        first = self.request('GET').json()
        self.assertEqual(set(first), {'count', 'next', 'previous', 'results'})
        self.assertEqual(first['count'], 23)
        self.assertEqual(len(first['results']), 20)
        self.assertIsNone(first['previous'])
        self.assertEqual(first['next'], 'http://testserver' + self.list_url() + '?page=2')
        second = self.request('GET', first['next']).json()
        self.assertEqual(second['count'], 23)
        self.assertEqual(len(second['results']), 3)
        self.assertIsNone(second['next'])
        self.assertEqual(second['previous'], 'http://testserver' + self.list_url())
        self.assertEqual([row['id'] for row in first['results'] + second['results']], expected)
        self.assertEqual(self.request('GET', second['previous']).json(), first)
        self.assertEqual(self.request('GET', first['next']).json(), second)
        self.assertEqual(self.request('GET', self.list_url() + '?page_size=100&ordering=-id')
                         .json()['results'], first['results'])
        self.assertEqual(self.request('GET', self.list_url() + '?page=3').status_code, 404)
        self.assertNotIn(str(self.hidden.pk), expected)

    def test_endpoints_do_not_allow_edit_delete_or_detail_creation(self):
        self.authenticate(self.admin)
        before = self.snapshot()
        for url, methods in ((self.list_url(), ('PUT', 'PATCH', 'DELETE')),
                             (self.detail_url(), ('PUT', 'PATCH', 'DELETE', 'POST'))):
            for method in methods:
                with self.subTest(url=url, method=method):
                    expected = 405 if method == 'POST' else 403
                    self.assertEqual(self.request(method, url, self.data()).status_code, expected)
        self.assertEqual(self.snapshot(), before)

    def test_url_converters_require_uuid(self):
        self.authenticate(self.admin)
        for url in ('/api/projects/123/deliverables/', '/api/projects/no-uuid/deliverables/',
                    '/api/deliverables/123/', '/api/deliverables/no-uuid/'):
            self.assertEqual(self.client.get(url).status_code, 404)

    def test_uuid_model_relations_and_protected_deletion(self):
        self.assertEqual(connection.vendor, 'postgresql')
        self.assertEqual(settings.AUTH_USER_MODEL, 'accounts.User')
        self.assertEqual(Deliverable.__bases__, (models.Model,))
        for model in (User, Organization, Project, Membership, Deliverable):
            field = model._meta.pk
            self.assertIsInstance(field, models.UUIDField)
            self.assertIs(field.default, uuid.uuid4)
            self.assertFalse(field.editable)
            self.assertIn(field, model._meta.local_fields)
        self.assertEqual(Deliverable._meta.get_field('created_by').remote_field.model, User)
        for instance in (self.project, self.admin):
            before = self.snapshot()
            with self.assertRaises(ProtectedError), transaction.atomic():
                instance.delete()
            self.assertEqual(self.snapshot(), before)
        self.admin.is_active = False
        self.admin.save(update_fields=['is_active'])
        self.deliverable.refresh_from_db()
        self.assertEqual(self.deliverable.created_by_id, self.admin.pk)


class ConcurrentDeliverableCreationTests(TransactionTestCase):
    def test_simultaneous_creations_have_distinct_uuid_and_preserve_project_and_author(self):
        organization = Organization.objects.create(name='Organización concurrencia')
        project = Project.objects.create(organization=organization, title='Concurrente')
        user = User.objects.create_user(username='colaborador.concurrente', role=User.Role.COLLABORATOR)
        membership = Membership.objects.create(project=project, user=user)
        clients = [Client(enforce_csrf_checks=True) for _ in range(2)]
        tokens = []
        for client in clients:
            client.force_login(user)
            tokens.append(client.get('/api/auth/csrf/').json()['csrfToken'])
        before = {model: list(model.objects.order_by('pk').values())
                  for model in (User, Organization, Project, Membership)}
        ready = Barrier(2)

        def create(index):
            close_old_connections()
            try:
                ready.wait(timeout=10)
                response = clients[index].post(f'/api/projects/{project.pk}/deliverables/', {
                    'title': 'Mismo título permitido', 'target_date': '2000-01-01',
                }, content_type='application/json', HTTP_X_CSRFTOKEN=tokens[index])
                return response.status_code, response.json()
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            responses = list(executor.map(create, range(2)))
        self.assertEqual([status for status, _ in responses], [201, 201])
        ids = {row['id'] for _, row in responses}
        self.assertEqual(len(ids), 2)
        self.assertTrue(all(uuid.UUID(value).version == 4 for value in ids))
        self.assertEqual(Deliverable.objects.count(), 2)
        for deliverable in Deliverable.objects.all():
            self.assertEqual(deliverable.project_id, project.pk)
            self.assertEqual(deliverable.created_by_id, user.pk)
        self.assertTrue(Membership.objects.filter(pk=membership.pk).exists())
        self.assertEqual({model: list(model.objects.order_by('pk').values()) for model in before}, before)
