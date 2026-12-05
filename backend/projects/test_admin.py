import json
from uuid import uuid4

from django.test import Client, TestCase

from accounts.models import User
from projects.models import Organization


class AdminApiTests(TestCase):
    password = 'Ficticia-administracion-937!'

    @classmethod
    def setUpTestData(cls):
        cls.organization = Organization.objects.create(name='Organización ficticia')
        cls.admin = User.objects.create_user(
            username='admin.api', password=cls.password, role=User.Role.ADMIN,
        )
        cls.collaborator = User.objects.create_user(
            username='colaborador.api', password=cls.password, role=User.Role.COLLABORATOR,
        )
        cls.client_user = User.objects.create_user(
            username='cliente.api', password=cls.password, first_name='Inicial',
            role=User.Role.CLIENT, organization=cls.organization,
        )

    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)
        self.token = None

    def assert_not_cached(self, response):
        for directive in ('no-cache', 'no-store', 'must-revalidate', 'private'):
            self.assertIn(directive, response.headers['Cache-Control'])
        self.assertIn('Expires', response.headers)

    def authenticate(self, user, client=None):
        client = client or self.client
        token = client.get('/api/auth/csrf/').json()['csrfToken']
        response = client.post('/api/auth/login/', {
            'username': user.username, 'password': self.password,
        }, content_type='application/json', HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 200)
        return response.json()['csrfToken']

    def request(self, method, path, data=None, **headers):
        if self.token:
            headers.setdefault('HTTP_X_CSRFTOKEN', self.token)
        response = self.client.generic(
            method, path, data=json.dumps(data or {}),
            content_type='application/json', **headers,
        )
        self.assert_not_cached(response)
        return response

    def account_data(self, **changes):
        return {
            'username': 'nueva.api', 'first_name': '  Ana  ',
            'role': User.Role.CLIENT, 'organization': str(self.organization.pk),
            'password': self.password, **changes,
        }

    def snapshot(self):
        return (
            list(Organization.objects.order_by('id').values()),
            list(User.objects.order_by('id').values()),
        )

    def test_anonymous_and_other_roles_cannot_manage_either_resource_even_if_staff(self):
        actors = [(None, False)] + [
            (user, staff) for user in (self.collaborator, self.client_user)
            for staff in (False, True)
        ]
        for user, staff in actors:
            with self.subTest(user=user, staff=staff):
                self.client = Client(enforce_csrf_checks=True)
                if user:
                    User.objects.filter(pk=user.pk).update(is_staff=staff)
                    self.token = self.authenticate(user)
                else:
                    self.token = self.client.get('/api/auth/csrf/').json()['csrfToken']
                before = self.snapshot()
                for path, pk, data in (
                    ('/api/clients/', self.organization.pk, {'name': 'No autorizado'}),
                    ('/api/users/', self.client_user.pk, self.account_data()),
                ):
                    for method, url, payload in (
                        ('GET', path, None), ('GET', f'{path}{pk}/', None),
                        ('POST', path, data), ('PATCH', f'{path}{pk}/', data),
                    ):
                        response = self.request(method, url, payload)
                        self.assertEqual(response.status_code, 403)
                self.assertEqual(self.snapshot(), before)

    def test_admin_creates_client_account_with_hashed_private_password(self):
        self.token = self.authenticate(self.admin)
        self.assertFalse(self.admin.is_staff)
        response = self.request('POST', '/api/users/', self.account_data())
        self.assertEqual(response.status_code, 201)
        account = User.objects.get(pk=response.json()['id'])
        self.assertTrue(account.check_password(self.password))
        self.assertNotEqual(account.password, self.password)
        self.assertFalse(account.is_staff)
        self.assertFalse(account.is_superuser)
        expected = {
            'id': str(account.pk), 'username': 'nueva.api', 'first_name': 'Ana',
            'name': 'Ana', 'role': User.Role.CLIENT, 'organization': str(self.organization.pk),
            'organization_name': self.organization.name, 'is_active': True,
        }
        detail = self.request('GET', f'/api/users/{account.pk}/')
        listing = self.request('GET', '/api/users/')
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(response.json(), expected)
        self.assertEqual(detail.json(), expected)
        self.assertIn(expected, listing.json()['results'])
        for result in (response, detail, listing):
            self.assertNotIn('password', result.content.decode())
            self.assertNotIn(self.password, result.content.decode())
            self.assertNotIn(account.password, result.content.decode())

    def test_invalid_accounts_are_rejected_without_creating_records(self):
        self.token = self.authenticate(self.admin)
        before = self.snapshot()
        cases = [
            ({}, 'username'),
            (self.account_data(username=''), 'username'),
            (self.account_data(password=''), 'password'),
            (self.account_data(password='corta'), 'password'),
            (self.account_data(username=self.client_user.username), 'username'),
            (self.account_data(organization=None), 'organization'),
            (self.account_data(organization=999999), 'organization'),
            (self.account_data(organization=str(uuid4())), 'organization'),
            (self.account_data(organization='no-es-uuid'), 'organization'),
            (self.account_data(is_staff=True), 'is_staff'),
            (self.account_data(is_superuser=True), 'is_superuser'),
        ]
        for field in ('password', 'organization'):
            data = self.account_data()
            del data[field]
            cases.append((data, field))
        for data, field in cases:
            with self.subTest(data=data):
                response = self.request('POST', '/api/users/', data)
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.json())
                self.assertEqual(self.snapshot(), before)

    def test_admin_edits_name_and_deactivates_preserving_account_and_blocking_session(self):
        target_client = Client(enforce_csrf_checks=True)
        target_token = self.authenticate(self.client_user, target_client)
        before = User.objects.values().get(pk=self.client_user.pk)
        self.token = self.authenticate(self.admin)
        for attempt in range(2):
            with self.subTest(attempt=attempt):
                response = self.request('PATCH', f'/api/users/{self.client_user.pk}/', {
                    'first_name': '  Editado  ', 'is_active': False,
                })
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['name'], 'Editado')
                self.assertFalse(response.json()['is_active'])
                after = User.objects.values().get(pk=self.client_user.pk)
                self.assertEqual(after, {**before, 'first_name': 'Editado', 'is_active': False})
        self.assertEqual(target_client.get('/api/auth/me/').status_code, 403)
        self.assertEqual(target_client.get('/api/users/').status_code, 403)
        response = target_client.post('/api/clients/', {'name': 'Inactivo'},
                                      content_type='application/json',
                                      HTTP_X_CSRFTOKEN=target_token)
        self.assertEqual(response.status_code, 403)
        detail = self.request('GET', f'/api/users/{self.client_user.pk}/')
        self.assertEqual(detail.status_code, 200)
        self.assertFalse(detail.json()['is_active'])

    def test_account_patch_cannot_change_role_password_or_privileges(self):
        self.token = self.authenticate(self.admin)
        before = self.snapshot()
        for data, field in (
            ({'role': User.Role.ADMIN, 'organization': None}, 'role'),
            ({'password': self.password}, 'password'),
            ({'is_staff': True}, 'is_staff'),
            ({'is_superuser': True}, 'is_superuser'),
            ({'username': ''}, 'username'),
        ):
            with self.subTest(data=data):
                response = self.request('PATCH', f'/api/users/{self.client_user.pk}/', data)
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.json())
                self.assertEqual(self.snapshot(), before)

    def test_admin_creates_reads_and_patches_organization(self):
        self.token = self.authenticate(self.admin)
        response = self.request('POST', '/api/clients/', {'name': '  Nueva ficticia  '})
        self.assertEqual(response.status_code, 201)
        pk = response.json()['id']
        self.assertEqual(response.json(), {'id': pk, 'name': 'Nueva ficticia'})
        for attempt in range(2):
            with self.subTest(attempt=attempt):
                response = self.request('PATCH', f'/api/clients/{pk}/', {'name': '  Editada  '})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), {'id': pk, 'name': 'Editada'})
        self.assertEqual(Organization.objects.get(pk=pk).name, 'Editada')
        self.assertEqual(self.request('GET', f'/api/clients/{pk}/').json(), response.json())
        self.assertEqual(Organization.objects.count(), 2)

    def test_invalid_organization_inputs_do_not_write(self):
        self.token = self.authenticate(self.admin)
        before = self.snapshot()
        for data in ({}, {'name': ''}, {'name': ' \n '}, {'name': None}, {'name': 'x' * 151}):
            for method, url in (
                ('POST', '/api/clients/'),
                ('PATCH', f'/api/clients/{self.organization.pk}/'),
            ):
                if method == 'PATCH' and not data:
                    continue  # Un PATCH vacío conserva el contrato del serializer.
                with self.subTest(method=method, data=data):
                    response = self.request(method, url, data)
                    self.assertEqual(response.status_code, 400)
                    self.assertIn('name', response.json())
                    self.assertEqual(self.snapshot(), before)

    def test_both_lists_have_fixed_twenty_item_pages_in_id_order(self):
        self.token = self.authenticate(self.admin)
        Organization.objects.bulk_create([
            Organization(name=f'Ficticia {index}') for index in range(25)
        ])
        User.objects.bulk_create([
            User(username=f'paginada.{index}', role=User.Role.COLLABORATOR)
            for index in range(25)
        ])
        for path, model in (('/api/clients/', Organization), ('/api/users/', User)):
            with self.subTest(path=path):
                ids = [str(pk) for pk in model.objects.order_by('id').values_list('id', flat=True)]
                response = self.request('GET', path + '?page_size=1000&ordering=-id')
                self.assertEqual(response.status_code, 200)
                page = response.json()
                self.assertEqual(set(page), {'count', 'next', 'previous', 'results'})
                self.assertEqual(page['count'], len(ids))
                self.assertIsNone(page['previous'])
                self.assertIn('page=2', page['next'])
                self.assertEqual([item['id'] for item in page['results']], ids[:20])
                self.assertEqual(self.request('GET', path).json()['results'], page['results'])
                second = self.request('GET', path + '?page=2').json()
                self.assertEqual([item['id'] for item in second['results']], ids[20:])
                self.assertIsNone(second['next'])
                self.assertIsNotNone(second['previous'])
                self.assertEqual(self.request('GET', path + '?page=3').status_code, 404)

    def test_writes_require_session_and_valid_csrf(self):
        prelogin_token = self.client.get('/api/auth/csrf/').json()['csrfToken']
        current_token = self.authenticate(self.admin)
        before = self.snapshot()
        for path, pk, data in (
            ('/api/clients/', self.organization.pk, {'name': 'Sin CSRF'}),
            ('/api/users/', self.client_user.pk, self.account_data()),
        ):
            for method, url in (('POST', path), ('PATCH', f'{path}{pk}/')):
                for headers in (
                    {}, {'HTTP_X_CSRFTOKEN': prelogin_token},
                    {'HTTP_X_CSRFTOKEN': current_token, 'HTTP_ORIGIN': 'https://ajeno.example.test'},
                ):
                    with self.subTest(method=method, url=url, headers=headers):
                        self.assertEqual(self.request(method, url, data, **headers).status_code, 403)
        self.assertEqual(self.snapshot(), before)
        self.token = current_token
        self.assertEqual(self.request('POST', '/api/clients/', {'name': 'Con CSRF'}).status_code, 201)
        self.assertEqual(self.request('PATCH', f'/api/clients/{self.organization.pk}/', {
            'name': 'Con CSRF',
        }).status_code, 200)
        self.client.cookies.pop('sessionid')
        self.assertEqual(self.request('POST', '/api/users/', self.account_data()).status_code, 403)
        self.assertEqual(self.request('PATCH', f'/api/users/{self.client_user.pk}/', {
            'first_name': 'Sin sesión',
        }).status_code, 403)

    def test_inactive_admin_cannot_use_existing_session(self):
        self.token = self.authenticate(self.admin)
        User.objects.filter(pk=self.admin.pk).update(is_active=False)
        before = self.snapshot()
        for path, pk, data in (
            ('/api/clients/', self.organization.pk, {'name': 'Inactivo'}),
            ('/api/users/', self.client_user.pk, self.account_data()),
        ):
            for method, url in (('GET', path), ('GET', f'{path}{pk}/'),
                                ('POST', path), ('PATCH', f'{path}{pk}/')):
                self.assertEqual(self.request(method, url, data).status_code, 403)
        self.assertEqual(self.snapshot(), before)

    def test_delete_put_and_actions_on_wrong_routes_are_not_allowed(self):
        self.token = self.authenticate(self.admin)
        before = self.snapshot()
        for path, pk in (
            ('/api/clients/', self.organization.pk), ('/api/users/', self.client_user.pk),
        ):
            for method, url in (
                ('DELETE', path), ('DELETE', f'{path}{pk}/'),
                ('PUT', path), ('PUT', f'{path}{pk}/'),
                ('PATCH', path), ('POST', f'{path}{pk}/'),
            ):
                with self.subTest(method=method, url=url):
                    response = self.request(method, url)
                    self.assertEqual(response.status_code, 405)
                    self.assertNotIn('DELETE', response.headers['Allow'])
                    self.assertNotIn('PUT', response.headers['Allow'])
        self.assertEqual(self.snapshot(), before)

    def test_unknown_details_return_not_found(self):
        self.token = self.authenticate(self.admin)
        before = self.snapshot()
        for prefix in ('/api/clients/', '/api/users/'):
            for identifier in ('999999', 'no-es-uuid', str(uuid4())):
                for method in ('GET', 'PATCH'):
                    with self.subTest(path=prefix, identifier=identifier, method=method):
                        response = self.client.generic(
                            method, f'{prefix}{identifier}/', json.dumps({'first_name': 'Ausente'}),
                            content_type='application/json', HTTP_X_CSRFTOKEN=self.token,
                        )
                        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.snapshot(), before)
