import json
from uuid import uuid4

from django.test import Client, TestCase

from accounts.models import User
from projects.models import Membership, Organization, Project


class ProjectApiTests(TestCase):
    password = 'Ficticia-proyectos-482!'

    @classmethod
    def setUpTestData(cls):
        cls.aurora = Organization.objects.create(name='Aurora')
        cls.nube = Organization.objects.create(name='Nube')
        cls.assigned = Project.objects.create(
            organization=cls.aurora, title='Aurora asignado', description='Detalle de Aurora',
        )
        cls.unassigned = Project.objects.create(
            organization=cls.aurora, title='Aurora sin asignación', description='Detalle reservado',
        )
        cls.foreign = Project.objects.create(
            organization=cls.nube, title='Nube reservado', description='Detalle de Nube',
        )
        cls.admin = User.objects.create_user(
            username='admin.proyectos', password=cls.password, role=User.Role.ADMIN,
        )
        cls.collaborator = User.objects.create_user(
            username='colaborador.proyectos', password=cls.password, role=User.Role.COLLABORATOR,
        )
        cls.client_user = User.objects.create_user(
            username='cliente.proyectos', password=cls.password,
            role=User.Role.CLIENT, organization=cls.aurora,
        )
        cls.unassigned_client = User.objects.create_user(
            username='sin.asignacion', password=cls.password,
            role=User.Role.CLIENT, organization=cls.aurora,
        )
        Membership.objects.create(project=cls.assigned, user=cls.collaborator)
        Membership.objects.create(project=cls.foreign, user=cls.collaborator)
        Membership.objects.create(project=cls.assigned, user=cls.client_user)

    def setUp(self):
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

    def request(self, method, path='/api/projects/', data=None, **headers):
        if self.token:
            headers.setdefault('HTTP_X_CSRFTOKEN', self.token)
        response = self.client.generic(
            method, path, data=json.dumps(data or {}),
            content_type='application/json', **headers,
        )
        for directive in ('no-cache', 'no-store', 'must-revalidate', 'private'):
            self.assertIn(directive, response.headers['Cache-Control'])
        self.assertIn('Expires', response.headers)
        return response

    def snapshot(self):
        return list(Project.objects.order_by('id').values())

    def project_data(self, **changes):
        return {
            'organization': str(self.aurora.pk), 'title': '  Proyecto nuevo  ',
            'description': '  Descripción nueva  ', **changes,
        }

    def test_lists_and_direct_ids_follow_explicit_memberships(self):
        projects = (self.assigned, self.unassigned, self.foreign)
        for user, visible in (
            (self.admin, projects),
            (self.collaborator, (self.assigned, self.foreign)),
            (self.client_user, (self.assigned,)),
            (self.unassigned_client, ()),
        ):
            with self.subTest(user=user.username):
                self.authenticate(user)
                response = self.request('GET')
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['count'], len(visible))
                self.assertEqual(
                    [item['id'] for item in response.json()['results']],
                    sorted(str(project.pk) for project in visible),
                )
                self.assertEqual(self.client.get('/api/projects/999999/').status_code, 404)
                missing = self.request('GET', f'/api/projects/{uuid4()}/')
                self.assertEqual(missing.status_code, 404)
                for project in projects:
                    detail = self.request('GET', f'/api/projects/{project.pk}/')
                    if project in visible:
                        self.assertEqual(detail.status_code, 200)
                        self.assertEqual(detail.json(), {
                            'id': str(project.pk), 'organization': str(project.organization_id),
                            'organization_name': project.organization.name,
                            'title': project.title, 'description': project.description,
                            'created_at': project.created_at.isoformat().replace('+00:00', 'Z'),
                        })
                    else:
                        self.assertEqual(detail.status_code, 404)
                        self.assertEqual(detail.json(), missing.json())
                        self.assertNotIn(project.title, detail.content.decode())
                        self.assertNotIn(project.description, detail.content.decode())

    def test_inconsistent_membership_cannot_expose_another_organization(self):
        membership = Membership.objects.create(project=self.foreign, user=self.client_user)
        self.assertTrue(Membership.objects.filter(pk=membership.pk).exists())
        self.authenticate(self.client_user)
        response = self.request('GET')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['count'], 1)
        self.assertEqual([row['id'] for row in response.json()['results']], [str(self.assigned.pk)])
        direct = self.request('GET', f'/api/projects/{self.foreign.pk}/')
        self.assertEqual(direct.status_code, 404)
        self.assertEqual(direct.json(), self.request('GET', f'/api/projects/{uuid4()}/').json())
        for result in (response, direct):
            self.assertNotIn(self.foreign.title, result.content.decode())
            self.assertNotIn(self.foreign.description, result.content.decode())
            self.assertNotIn(self.nube.name, result.content.decode())

    def test_revoking_membership_removes_access_on_next_request(self):
        for user in (self.collaborator, self.client_user):
            with self.subTest(user=user.username):
                self.authenticate(user)
                path = f'/api/projects/{self.assigned.pk}/'
                self.assertEqual(self.request('GET', path).status_code, 200)
                Membership.objects.filter(project=self.assigned, user=user).delete()
                self.assertEqual(self.request('GET', path).status_code, 404)
                self.assertNotIn(str(self.assigned.pk), [
                    row['id'] for row in self.request('GET').json()['results']
                ])

    def test_admin_can_create_and_edit_with_organization_and_timestamp_preserved(self):
        self.authenticate(self.admin)
        self.assertFalse(self.admin.is_staff)
        response = self.request('POST', data=self.project_data())
        self.assertEqual(response.status_code, 201)
        project = Project.objects.get(pk=response.json()['id'])
        self.assertEqual(project.organization_id, self.aurora.pk)
        self.assertEqual(project.title, 'Proyecto nuevo')
        self.assertEqual(project.description, 'Descripción nueva')
        self.assertFalse(Membership.objects.filter(project=project).exists())
        self.assertEqual(self.request('GET', f'/api/projects/{project.pk}/').json(), response.json())
        created_at = project.created_at
        for attempt in range(2):
            with self.subTest(attempt=attempt):
                response = self.request('PATCH', f'/api/projects/{project.pk}/', {
                    'title': '  Editado  ', 'description': '  Texto editado  ',
                    'created_at': '2000-01-01T00:00:00Z',
                    'organization_name': 'Nombre suplantado',
                })
                self.assertEqual(response.status_code, 200)
                project.refresh_from_db()
                self.assertEqual(project.title, 'Editado')
                self.assertEqual(project.description, 'Texto editado')
                self.assertEqual(project.organization_id, self.aurora.pk)
                self.assertEqual(project.created_at, created_at)
                self.assertEqual(response.json()['organization_name'], 'Aurora')
        self.assertEqual(Project.objects.count(), 4)
        same = self.request('PATCH', f'/api/projects/{project.pk}/', {'organization': str(self.aurora.pk)})
        self.assertEqual(same.status_code, 200)

    def test_admin_cannot_reassign_project_to_another_organization(self):
        self.authenticate(self.admin)
        before = self.snapshot()
        response = self.request('PATCH', f'/api/projects/{self.assigned.pk}/', {
            'organization': str(self.nube.pk), 'title': 'No debe guardarse',
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn('organization', response.json())
        self.assertEqual(self.snapshot(), before)

    def test_invalid_inputs_are_rejected_without_writes(self):
        self.authenticate(self.admin)
        before = self.snapshot()
        for data, field in (
            ({}, 'title'),
            ({'title': 'Sin organización'}, 'organization'),
            (self.project_data(title=' \n '), 'title'),
            (self.project_data(organization=999999), 'organization'),
            (self.project_data(organization=str(uuid4())), 'organization'),
            (self.project_data(organization='no-es-uuid'), 'organization'),
        ):
            with self.subTest(data=data):
                response = self.request('POST', data=data)
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.json())
        response = self.request('PATCH', f'/api/projects/{self.assigned.pk}/', {'title': ''})
        self.assertEqual(response.status_code, 400)
        self.assertIn('title', response.json())
        self.assertEqual(self.snapshot(), before)

    def test_non_admin_writes_are_rejected_even_with_staff_and_valid_csrf(self):
        before = self.snapshot()
        for user in (self.collaborator, self.client_user, self.unassigned_client):
            for staff in (False, True):
                with self.subTest(user=user.username, staff=staff):
                    User.objects.filter(pk=user.pk).update(is_staff=staff)
                    self.authenticate(user)
                    self.assertEqual(self.request('POST', data=self.project_data()).status_code, 403)
                    for project in (self.assigned, self.unassigned, self.foreign):
                        response = self.request('PATCH', f'/api/projects/{project.pk}/', {
                            'title': 'No autorizado',
                        })
                        self.assertEqual(response.status_code, 403)
                    self.assertEqual(self.snapshot(), before)

    def test_anonymous_and_inactive_sessions_cannot_access_projects(self):
        before = self.snapshot()
        for inactive in (False, True):
            with self.subTest(inactive=inactive):
                if inactive:
                    self.authenticate(self.admin)
                    User.objects.filter(pk=self.admin.pk).update(is_active=False)
                for method, path in (
                    ('GET', '/api/projects/'), ('GET', f'/api/projects/{self.assigned.pk}/'),
                    ('POST', '/api/projects/'), ('PATCH', f'/api/projects/{self.assigned.pk}/'),
                ):
                    self.assertEqual(self.request(method, path, self.project_data()).status_code, 403)
        self.assertEqual(self.snapshot(), before)

    def test_admin_writes_require_valid_csrf(self):
        self.authenticate(self.admin)
        before = self.snapshot()
        token = self.token
        self.token = None
        for method, path in (('POST', '/api/projects/'), ('PATCH', f'/api/projects/{self.assigned.pk}/')):
            for headers in (
                {}, {'HTTP_X_CSRFTOKEN': 'invalido'},
                {'HTTP_X_CSRFTOKEN': token, 'HTTP_ORIGIN': 'https://ajeno.example.test'},
            ):
                with self.subTest(method=method, headers=headers):
                    self.assertEqual(self.request(method, path, self.project_data(), **headers).status_code, 403)
        self.assertEqual(self.snapshot(), before)

    def test_pagination_is_twenty_in_id_order_and_counts_only_visible_projects(self):
        extra = Project.objects.bulk_create([
            Project(organization=self.aurora, title=f'Paginado {index}') for index in range(23)
        ])
        Membership.objects.bulk_create([
            Membership(project=project, user=user)
            for project in extra for user in (self.collaborator, self.client_user)
        ])
        Membership.objects.create(project=self.foreign, user=self.client_user)
        for user, base in (
            (self.admin, [self.assigned, self.unassigned, self.foreign]),
            (self.collaborator, [self.assigned, self.foreign]),
            (self.client_user, [self.assigned]),
        ):
            with self.subTest(user=user.username):
                self.authenticate(user)
                expected = sorted(str(project.pk) for project in base + extra)
                response = self.request('GET', '/api/projects/?page_size=1000&ordering=-id')
                self.assertEqual(response.status_code, 200)
                first = response.json()
                self.assertEqual(first['count'], len(expected))
                self.assertIsNone(first['previous'])
                self.assertIn('page=2', first['next'])
                self.assertEqual([row['id'] for row in first['results']], expected[:20])
                self.assertEqual(self.request('GET').json()['results'], first['results'])
                response = self.request('GET', '/api/projects/?page=2')
                self.assertEqual(response.status_code, 200)
                second = response.json()
                self.assertEqual(second['count'], len(expected))
                self.assertEqual([row['id'] for row in second['results']], expected[20:])
                self.assertIsNone(second['next'])
                self.assertIsNotNone(second['previous'])
                self.assertEqual(self.request('GET', '/api/projects/?page=3').status_code, 404)

    def test_no_delete_put_or_actions_on_wrong_routes(self):
        self.authenticate(self.admin)
        before = self.snapshot()
        for method, path in (
            ('DELETE', '/api/projects/'), ('DELETE', f'/api/projects/{self.assigned.pk}/'),
            ('PUT', f'/api/projects/{self.assigned.pk}/'), ('PATCH', '/api/projects/'),
            ('POST', f'/api/projects/{self.assigned.pk}/'),
        ):
            with self.subTest(method=method, path=path):
                response = self.request(method, path, self.project_data())
                self.assertEqual(response.status_code, 405)
                self.assertNotIn('DELETE', response.headers['Allow'])
                self.assertNotIn('PUT', response.headers['Allow'])
        self.assertEqual(self.snapshot(), before)
