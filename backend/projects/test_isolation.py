from uuid import uuid4

from django.db import connection
from django.test import Client, TestCase

from accounts.models import User
from projects.models import Membership, Organization, Project


class ProjectIsolationTests(TestCase):
    password = 'Ficticia-aislamiento-482!'
    list_url = '/api/projects/'

    @classmethod
    def setUpTestData(cls):
        cls.aurora = Organization.objects.create(name='Aurora aislamiento')
        cls.nube = Organization.objects.create(name='Nube reservada')
        cls.client_user = User.objects.create_user(
            username='cliente.aislamiento', password=cls.password,
            role=User.Role.CLIENT, organization=cls.aurora,
        )
        cls.unassigned_client = User.objects.create_user(
            username='cliente.sin.membership', password=cls.password,
            role=User.Role.CLIENT, organization=cls.aurora,
        )
        # Intercalar objetos ocultos detecta una paginación anterior al filtro.
        cls.unassigned = Project.objects.create(
            organization=cls.aurora, title='Campaña oculta',
            description='Descripción sin asignación',
        )
        cls.assigned = []
        for index in range(23):
            if index == 10:
                cls.foreign = Project.objects.create(
                    organization=cls.nube, title='Sitio ajeno',
                    description='Descripción de otra organización',
                )
            cls.assigned.append(Project.objects.create(
                organization=cls.aurora, title=f'Asignado {23 - index:02d}',
                description=f'Descripción autorizada {index:02d}',
            ))
        Membership.objects.bulk_create([
            Membership(project=project, user=cls.client_user) for project in cls.assigned
        ])
        cls.assigned.sort(key=lambda project: project.pk)

    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)

    def authenticate(self, user):
        token = self.client.get('/api/auth/csrf/').json()['csrfToken']
        response = self.client.post('/api/auth/login/', {
            'username': user.username, 'password': self.password,
        }, content_type='application/json', HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 200)

    def assert_no_hidden_data(self, response):
        for value in (
            self.unassigned.title, self.unassigned.description,
            self.foreign.title, self.foreign.description, self.nube.name,
        ):
            self.assertNotIn(value, response.content.decode())

    def get_page(self, url):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assert_no_hidden_data(response)
        data = response.json()
        self.assertEqual(set(data), {'count', 'next', 'previous', 'results'})
        return data

    def assert_two_isolated_pages(self):
        first = self.get_page(self.list_url)
        self.assertEqual(first['count'], 23)
        self.assertEqual(len(first['results']), 20)
        self.assertIsNone(first['previous'])
        self.assertEqual(
            first['next'], 'http://testserver/api/projects/?page=2')

        # Seguir los enlaces reales comprueba también sus destinos y su alcance.
        second = self.get_page(first['next'])
        self.assertEqual(second['count'], 23)
        self.assertEqual(len(second['results']), 3)
        self.assertIsNone(second['next'])
        self.assertEqual(second['previous'], 'http://testserver/api/projects/')
        self.assertEqual(self.get_page(second['previous']), first)
        self.assertEqual(self.get_page(first['next']), second)

        expected_ids = [str(project.pk) for project in self.assigned]
        self.assertEqual([row['id']
                         for row in first['results']], expected_ids[:20])
        self.assertEqual([row['id']
                         for row in second['results']], expected_ids[20:])
        for row, project in zip(first['results'] + second['results'], self.assigned):
            self.assertEqual(row, {
                'id': str(project.pk), 'organization': str(self.aurora.pk),
                'organization_name': self.aurora.name, 'title': project.title,
                'description': project.description,
                'created_at': project.created_at.isoformat().replace('+00:00', 'Z'),
            })
        response = self.client.get(self.list_url + '?page=3')
        self.assertEqual(response.status_code, 404)
        self.assert_no_hidden_data(response)

    def test_database_is_postgresql(self):
        self.assertEqual(connection.vendor, 'postgresql')

    def test_exactly_twenty_three_assigned_projects_have_stable_isolated_pages(self):
        self.authenticate(self.client_user)
        self.assert_two_isolated_pages()

    def test_inconsistent_foreign_membership_does_not_change_pages_or_links(self):
        Membership.objects.create(project=self.foreign, user=self.client_user)
        self.authenticate(self.client_user)
        self.assert_two_isolated_pages()

    def test_same_organization_without_membership_has_empty_page_and_no_links(self):
        self.assertFalse(Membership.objects.filter(
            user=self.unassigned_client).exists())
        self.authenticate(self.unassigned_client)
        self.assertEqual(self.get_page(self.list_url), {
            'count': 0, 'next': None, 'previous': None, 'results': [],
        })
        self.assertEqual(self.client.get(
            self.list_url + '?page=2').status_code, 404)

    def test_client_without_organization_cannot_use_inconsistent_membership(self):
        user = User.objects.create_user(
            username='cliente.sin.organizacion', password=self.password, role=User.Role.CLIENT,
        )
        membership = Membership.objects.create(
            project=self.assigned[0], user=user)
        self.assertIsNone(User.objects.get(pk=user.pk).organization_id)
        self.assertTrue(Membership.objects.filter(pk=membership.pk).exists())
        self.authenticate(user)
        self.assertEqual(self.get_page(self.list_url), {
            'count': 0, 'next': None, 'previous': None, 'results': [],
        })
        self.assertEqual(self.client.get(self.list_url + '999999/').status_code, 404)
        missing = self.client.get(f'{self.list_url}{uuid4()}/').json()
        for project in (self.assigned[0], self.unassigned, self.foreign):
            with self.subTest(project=project.pk):
                response = self.client.get(f'{self.list_url}{project.pk}/')
                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.json(), missing)
                self.assert_no_hidden_data(response)
                self.assertNotIn(project.title, response.content.decode())

    def test_deactivated_assigned_client_cannot_reuse_session_or_page_links(self):
        self.authenticate(self.client_user)
        next_url = self.get_page(self.list_url)['next']
        User.objects.filter(pk=self.client_user.pk).update(is_active=False)
        for url in (self.list_url, next_url, f'{self.list_url}{self.assigned[0].pk}/'):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 403)
                self.assertEqual(set(response.json()), {'detail'})
                self.assert_no_hidden_data(response)
                for project in self.assigned:
                    self.assertNotIn(project.title, response.content.decode())
