import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from uuid import uuid4

from django.db import close_old_connections, connection, transaction
from django.test import Client, TestCase, TransactionTestCase
from rest_framework.test import APIClient

from accounts.models import User
from projects.models import Membership, Organization, Project


class MembershipApiTests(TestCase):
    password = 'Ficticia-participantes-482!'

    @classmethod
    def setUpTestData(cls):
        cls.organization = Organization.objects.create(name='Organización participantes')
        cls.other_organization = Organization.objects.create(name='Organización ajena')
        cls.project = Project.objects.create(organization=cls.organization, title='Proyecto participantes')
        cls.other_project = Project.objects.create(organization=cls.organization, title='Sin asignación')
        cls.admin = User.objects.create_user(
            username='admin.participantes', password=cls.password, role=User.Role.ADMIN,
        )
        cls.collaborator = User.objects.create_user(
            username='colaborador.participantes', password=cls.password, role=User.Role.COLLABORATOR,
        )
        cls.customer = User.objects.create_user(
            username='cliente.participantes', first_name='Ana', password=cls.password,
            role=User.Role.CLIENT, organization=cls.organization,
        )
        cls.foreign = User.objects.create_user(
            username='cliente.ajeno', role=User.Role.CLIENT, organization=cls.other_organization,
        )
        cls.inactive = User.objects.create_user(
            username='inactivo.participantes', role=User.Role.COLLABORATOR, is_active=False,
        )
        cls.no_organization = User.objects.create_user(username='sin.organizacion', role=User.Role.CLIENT)

    def setUp(self):
        self.client, self.token = self.session(self.admin)

    def session(self, user):
        client = Client(enforce_csrf_checks=True)
        token = client.get('/api/auth/csrf/').json()['csrfToken']
        response = client.post('/api/auth/login/', {
            'username': user.username, 'password': self.password,
        }, content_type='application/json', HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(client.session['_auth_user_id'], str(user.pk))
        return client, response.json()['csrfToken']

    def url(self, user=None, project=None):
        path = f'/api/projects/{project or self.project.pk}/participants/'
        return path if user is None else f'{path}{user}/'

    def write(self, method, path, data=None, **headers):
        headers.setdefault('HTTP_X_CSRFTOKEN', self.token)
        return self.client.generic(method, path, json.dumps(data or {}),
                                   content_type='application/json', **headers)

    def assign(self, user):
        return self.write('POST', self.url(), {'user': str(user.pk)})

    def test_admin_without_membership_assigns_lists_and_revokes_each_eligible_role(self):
        self.assertFalse(Membership.objects.filter(user=self.admin).exists())
        for user in (self.customer, self.collaborator):
            with self.subTest(role=user.role):
                visitor, _ = self.session(user)
                detail = f'/api/projects/{self.project.pk}/'
                self.assertEqual(visitor.get(detail).status_code, 404)
                response = self.assign(user)
                self.assertEqual(response.status_code, 201)
                membership = Membership.objects.get(project=self.project, user=user)
                expected = {
                    'id': str(membership.pk), 'user': str(user.pk), 'username': user.username,
                    'name': user.first_name or user.username, 'role': user.role, 'is_active': True,
                }
                self.assertEqual(response.json(), expected)
                listing = self.client.get(self.url())
                self.assertEqual(listing.status_code, 200)
                self.assertIn('no-store', listing.headers['Cache-Control'])
                self.assertEqual(listing.json(), {
                    'count': 1, 'next': None, 'previous': None, 'results': [expected],
                })
                self.assertEqual(self.client.head(self.url()).status_code, 200)
                self.assertEqual(Membership.objects.filter(project=self.project).count(), 1)
                self.assertEqual(visitor.get(detail).status_code, 200)
                self.assertEqual(visitor.get(f'/api/projects/{self.other_project.pk}/').status_code, 404)
                self.assertEqual(visitor.get('/api/projects/').json()['count'], 1)
                self.assertEqual(self.write('DELETE', self.url(user.pk)).status_code, 204)
                self.assertFalse(Membership.objects.filter(pk=membership.pk).exists())
                # La misma sesión pierde el acceso en la siguiente petición directa.
                self.assertEqual(visitor.get(detail).status_code, 404)
                self.assertEqual(visitor.get('/api/projects/').json()['count'], 0)
        self.assertEqual(self.client.get(f'/api/projects/{self.project.pk}/').status_code, 200)

    def test_ineligible_accounts_and_duplicate_retry_are_rejected_without_changes(self):
        for user in (self.foreign, self.inactive, self.admin, self.no_organization):
            with self.subTest(user=user.username):
                before = list(User.objects.order_by('pk').values())
                response = self.assign(user)
                self.assertEqual(response.status_code, 400)
                self.assertIn('user', response.json())
                self.assertFalse(Membership.objects.exists())
                self.assertEqual(list(User.objects.order_by('pk').values()), before)
        self.assertEqual(self.assign(self.customer).status_code, 201)
        before = list(Membership.objects.values())
        self.assertEqual(self.assign(self.customer).status_code, 400)
        self.assertEqual(list(Membership.objects.values()), before)

    def test_invalid_identifiers_never_raise_server_errors(self):
        for data in ({}, {'user': None}, {'user': True}, {'user': []}, {'user': {}},
                     {'user': 'invalido'}, {'user': -1}, {'user': 0},
                     {'user': 999999}, {'user': 10**100}, {'user': str(uuid4())},
                     {'user': '00000000-0000-0000-0000-00000000000z'}):
            with self.subTest(data=data):
                self.assertEqual(self.write('POST', self.url(), data).status_code, 400)
        for user in ('invalido', '-1', '0', '999999', str(10**100), str(uuid4())):
            with self.subTest(user=user):
                self.assertEqual(self.write('DELETE', self.url(user)).status_code, 404)
        for project in ('invalido', '-1', '999999', str(10**100), str(uuid4())):
            with self.subTest(project=project):
                path = self.url(project=project)
                self.assertEqual(self.client.get(path).status_code, 404)
                self.assertEqual(self.write('POST', path, {'user': str(self.customer.pk)}).status_code, 404)
                self.assertEqual(self.write('DELETE', f'{path}{self.customer.pk}/').status_code, 404)
        self.assertFalse(Membership.objects.exists())

    def test_revocation_is_scoped_to_project_and_repeat_returns_not_found(self):
        membership = Membership.objects.create(project=self.other_project, user=self.customer)
        self.assertEqual(self.write('DELETE', self.url(self.customer.pk)).status_code, 404)
        self.assertTrue(Membership.objects.filter(pk=membership.pk).exists())
        path = self.url(self.customer.pk, self.other_project.pk)
        self.assertEqual(self.write('DELETE', path).status_code, 204)
        self.assertEqual(self.write('DELETE', path).status_code, 404)

    def test_non_admin_cannot_list_assign_or_revoke_even_when_assigned_and_staff(self):
        for user in (self.collaborator, self.customer):
            Membership.objects.create(project=self.project, user=user)
            User.objects.filter(pk=user.pk).update(is_staff=True, is_superuser=True)
            self.client, self.token = self.session(user)
            before = list(Membership.objects.order_by('pk').values())
            for project in (self.project, self.other_project):
                with self.subTest(role=user.role, project=project.pk):
                    path = self.url(project=project.pk)
                    self.assertEqual(self.client.get(path).status_code, 403)
                    self.assertEqual(self.write('POST', path, {'user': str(self.customer.pk)}).status_code, 403)
                    self.assertEqual(self.write('DELETE', f'{path}{user.pk}/').status_code, 403)
            self.assertEqual(list(Membership.objects.order_by('pk').values()), before)

    def test_anonymous_and_deactivated_admin_cannot_manage_participants(self):
        for client in (Client(enforce_csrf_checks=True), self.client):
            if client is self.client:
                User.objects.filter(pk=self.admin.pk).update(is_active=False)
            for method, path in (('GET', self.url()), ('POST', self.url()),
                                 ('DELETE', self.url(self.customer.pk))):
                with self.subTest(method=method, authenticated=client is self.client):
                    response = client.generic(method, path, json.dumps({'user': str(self.customer.pk)}),
                                              content_type='application/json', HTTP_X_CSRFTOKEN=self.token)
                    self.assertEqual(response.status_code, 403)
        self.assertFalse(Membership.objects.exists())

    def test_assigned_account_organization_cannot_change_until_all_memberships_revoked(self):
        self.assertEqual(self.assign(self.customer).status_code, 201)
        for organization in (str(self.other_organization.pk), None):
            response = self.write('PATCH', f'/api/users/{self.customer.pk}/', {'organization': organization})
            self.assertEqual(response.status_code, 400)
            self.assertIn('organization', response.json())
            self.customer.refresh_from_db()
            self.assertEqual(self.customer.organization_id, self.organization.pk)
        self.assertEqual(self.write('DELETE', self.url(self.customer.pk)).status_code, 204)
        response = self.write('PATCH', f'/api/users/{self.customer.pk}/', {
            'organization': str(self.other_organization.pk),
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.assign(self.customer).status_code, 400)

    def test_real_session_writes_require_csrf_and_preserve_memberships(self):
        membership = Membership.objects.create(project=self.project, user=self.customer)
        for method, path, data in (
            ('POST', self.url(), {'user': str(self.collaborator.pk)}),
            ('DELETE', self.url(self.customer.pk), {}),
        ):
            for headers in ({}, {'HTTP_X_CSRFTOKEN': 'invalido'}, {
                'HTTP_X_CSRFTOKEN': self.token, 'HTTP_ORIGIN': 'https://ajeno.example.test',
            }):
                with self.subTest(method=method, headers=headers):
                    response = self.client.generic(method, path, json.dumps(data),
                                                   content_type='application/json', **headers)
                    self.assertEqual(response.status_code, 403)
                    self.assertEqual(list(Membership.objects.values_list('pk', flat=True)), [membership.pk])

    def test_list_paginates_in_id_order_and_includes_inactive_participants(self):
        memberships = []
        for index in range(21):
            user = User.objects.create_user(username=f'participante.{index}', role=User.Role.COLLABORATOR)
            memberships.append(Membership.objects.create(project=self.project, user=user))
        memberships.sort(key=lambda membership: membership.pk)
        User.objects.filter(pk=memberships[0].user_id).update(is_active=False)
        first = self.client.get(self.url()).json()
        self.assertEqual(first['count'], 21)
        self.assertEqual([row['id'] for row in first['results']], [str(item.pk) for item in memberships[:20]])
        self.assertFalse(first['results'][0]['is_active'])
        second = self.client.get(first['next']).json()
        self.assertEqual([row['id'] for row in second['results']], [str(memberships[-1].pk)])
        self.assertIsNone(second['next'])
        self.assertEqual(self.write('DELETE', self.url(memberships[0].user_id)).status_code, 204)


class MembershipConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.organization = Organization.objects.create(name='Organización concurrente')
        self.other = Organization.objects.create(name='Otra concurrente')
        self.project = Project.objects.create(organization=self.organization, title='Proyecto concurrente')
        self.user = User.objects.create_user(
            username='cliente.concurrente', role=User.Role.CLIENT, organization=self.organization,
        )
        self.admin = User.objects.create_user(username='admin.concurrente', role=User.Role.ADMIN)
        self.path = f'/api/projects/{self.project.pk}/participants/'

    def assign_in_connection(self, barrier=None, locking=None):
        close_old_connections()
        try:
            client = APIClient()
            client.force_authenticate(User.objects.get(pk=self.admin.pk))
            if barrier:
                barrier.wait(timeout=5)

            def observe_lock(execute, sql, params, many, context):
                if locking and 'accounts_user' in sql and 'FOR UPDATE' in sql:
                    locking.set()
                return execute(sql, params, many, context)

            with connection.execute_wrapper(observe_lock):
                return client.post(self.path, {'user': str(self.user.pk)}, format='json').status_code
        finally:
            connection.close()

    def test_simultaneous_duplicate_requests_create_exactly_one_membership(self):
        self.assertEqual(connection.vendor, 'postgresql')
        barrier = Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(self.assign_in_connection, barrier) for _ in range(2)]
            statuses = sorted(future.result(timeout=10) for future in futures)
        self.assertEqual(statuses, [201, 400])
        self.assertEqual(Membership.objects.filter(project=self.project, user=self.user).count(), 1)

    def test_assignment_waits_for_user_lock_and_validates_committed_account(self):
        for changes in ({'organization_id': self.other.pk}, {'is_active': False}):
            with self.subTest(changes=changes):
                User.objects.filter(pk=self.user.pk).update(organization=self.organization, is_active=True)
                locking = Event()
                with ThreadPoolExecutor(max_workers=1) as pool:
                    with transaction.atomic():
                        User.objects.select_for_update().get(pk=self.user.pk)
                        User.objects.filter(pk=self.user.pk).update(**changes)
                        future = pool.submit(self.assign_in_connection, locking=locking)
                        reached_lock = locking.wait(timeout=5)
                        blocked = not future.done()
                    status = future.result(timeout=10)
                self.assertTrue(reached_lock, 'La asignación no intentó bloquear la cuenta.')
                self.assertTrue(blocked, 'La asignación no esperó el bloqueo de la cuenta.')
                self.assertEqual(status, 400)
                self.assertFalse(Membership.objects.exists())
