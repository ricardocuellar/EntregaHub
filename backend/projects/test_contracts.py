from queue import Queue
from threading import Event, Thread
from types import SimpleNamespace
from uuid import uuid4

from django.contrib.auth.models import AnonymousUser
from django.db import close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase
from rest_framework.exceptions import ValidationError

from accounts.models import User
from projects.models import Membership, Organization, Project
from projects.permissions import IsAgencyAdmin, ProjectAccess, visible_projects
from projects.serializers import (
    AccountSerializer, MembershipSerializer, OrganizationSerializer, ProjectSerializer,
)


class ContractFixtures(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.organization = Organization.objects.create(name='Organización ficticia')
        cls.other_organization = Organization.objects.create(name='Otra organización')
        cls.project = Project.objects.create(organization=cls.organization, title='Asignado')
        cls.unassigned = Project.objects.create(organization=cls.organization, title='Sin asignar')
        cls.foreign = Project.objects.create(organization=cls.other_organization, title='Ajeno')
        cls.admin = User.objects.create_user(username='admin.contrato', role=User.Role.ADMIN)
        cls.collaborator = User.objects.create_user(
            username='colaborador.contrato', role=User.Role.COLLABORATOR,
        )
        cls.client_user = User.objects.create_user(
            username='cliente.contrato', first_name='Nombre real de relación',
            role=User.Role.CLIENT, organization=cls.organization,
        )

    def assert_invalid(self, serializer, field):
        self.assertFalse(serializer.is_valid(), serializer.validated_data)
        self.assertIn(field, serializer.errors)


class OrganizationContractTests(ContractFixtures):
    def test_trimmed_name_and_exact_output(self):
        forged_id = str(uuid4())
        serializer = OrganizationSerializer(data={'id': forged_id, 'name': ' \t Organización nueva \n'})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        organization = serializer.save()
        self.assertNotEqual(str(organization.pk), forged_id)
        self.assertEqual(organization.name, 'Organización nueva')
        self.assertEqual(serializer.data, {'id': str(organization.pk), 'name': 'Organización nueva'})
        limit = OrganizationSerializer(data={'name': ' ' + 'x' * 150 + ' '})
        self.assertTrue(limit.is_valid(), limit.errors)
        self.assertEqual(len(limit.validated_data['name']), 150)

    def test_invalid_names_do_not_create_records(self):
        before = Organization.objects.count()
        for data in ({}, {'name': ''}, {'name': ' \n\t '}, {'name': None},
                     {'name': 'x' * 151}, {'name': []}):
            with self.subTest(data=data):
                self.assert_invalid(OrganizationSerializer(data=data), 'name')
        self.assertEqual(Organization.objects.count(), before)


class AccountContractTests(ContractFixtures):
    password = 'Ficticia-contratos-928!'

    def account_data(self, **changes):
        return {
            'username': 'nueva.contrato', 'first_name': '  Ana  ',
            'role': User.Role.CLIENT, 'organization': str(self.organization.pk),
            'password': self.password, **changes,
        }

    def test_create_hashes_password_and_exposes_only_contract_fields(self):
        forged_id = str(uuid4())
        serializer = AccountSerializer(data=self.account_data(id=forged_id))
        self.assertTrue(serializer.is_valid(), serializer.errors)
        account = serializer.save()
        account.refresh_from_db()
        self.assertNotEqual(str(account.pk), forged_id)
        self.assertTrue(account.check_password(self.password))
        self.assertNotEqual(account.password, self.password)
        self.assertFalse(account.is_staff)
        self.assertFalse(account.is_superuser)
        self.assertEqual(serializer.data, {
            'id': str(account.pk), 'username': 'nueva.contrato', 'first_name': 'Ana',
            'name': 'Ana', 'role': User.Role.CLIENT, 'organization': str(self.organization.pk),
            'organization_name': self.organization.name, 'is_active': True,
        })
        self.assertNotIn(self.password, str(serializer.data))
        self.assertNotIn(account.password, str(serializer.data))

    def test_other_roles_have_no_organization_and_name_falls_back_to_username(self):
        for role in (User.Role.ADMIN, User.Role.COLLABORATOR):
            with self.subTest(role=role):
                data = self.account_data(username=role, first_name='', role=role)
                del data['organization']
                serializer = AccountSerializer(data=data)
                self.assertTrue(serializer.is_valid(), serializer.errors)
                account = serializer.save()
                self.assertIsNone(account.organization_id)
                self.assertEqual(serializer.data['name'], role)
                self.assertIsNone(serializer.data['organization_name'])

    def test_invalid_accounts_do_not_create_records(self):
        cases = [
            ({'username': ''}, 'username'),
            ({'username': 'no permitido'}, 'username'),
            ({'username': self.admin.username}, 'username'),
            ({'first_name': 'x' * 151}, 'first_name'),
            ({'role': 'superadmin'}, 'role'),
            ({'organization': None}, 'organization'),
            ({'organization': 999999}, 'organization'),
            ({'organization': str(uuid4())}, 'organization'),
            ({'organization': 'inexistente'}, 'organization'),
            ({'role': User.Role.ADMIN}, 'organization'),
            ({'role': User.Role.COLLABORATOR}, 'organization'),
            ({'password': ''}, 'password'),
            ({'password': None}, 'password'),
            ({'password': 'corta'}, 'password'),
            ({'password': '12345678901234567890'}, 'password'),
            ({'password': 'password'}, 'password'),
            ({'password': 'nueva.contrato'}, 'password'),
            ({'is_staff': True}, 'is_staff'),
            ({'is_superuser': True}, 'is_superuser'),
        ]
        before = User.objects.count()
        for changes, field in cases:
            with self.subTest(changes=changes):
                self.assert_invalid(AccountSerializer(data=self.account_data(**changes)), field)
        self.assertEqual(User.objects.count(), before)

    def test_client_organization_and_creation_password_are_required_even_with_partial(self):
        for field in ('organization', 'password'):
            for partial in (False, True):
                with self.subTest(field=field, partial=partial):
                    data = self.account_data()
                    del data[field]
                    self.assert_invalid(AccountSerializer(data=data, partial=partial), field)

    def test_password_whitespace_is_preserved(self):
        password = '  Ficticia-espacios-346!  '
        serializer = AccountSerializer(data=self.account_data(password=password))
        self.assertTrue(serializer.is_valid(), serializer.errors)
        account = serializer.save()
        self.assertTrue(account.check_password(password))
        self.assertFalse(account.check_password(password.strip()))

    def test_updates_preserve_role_and_password_and_allow_deactivation(self):
        before_password = self.client_user.password
        # Una actualización completa tampoco requiere ni cambia la contraseña.
        serializer = AccountSerializer(self.client_user, data={
            'username': self.client_user.username, 'first_name': '  Editado  ',
            'is_active': False,
        })
        self.assertTrue(serializer.is_valid(), serializer.errors)
        serializer.save()
        self.client_user.refresh_from_db()
        self.assertEqual(self.client_user.first_name, 'Editado')
        self.assertFalse(self.client_user.is_active)
        self.assertEqual(self.client_user.password, before_password)
        self.assertEqual(self.client_user.role, User.Role.CLIENT)
        self.assertEqual(self.client_user.organization_id, self.organization.pk)

    def test_updates_reject_password_role_change_and_privilege_fields_without_changes(self):
        before = User.objects.values().get(pk=self.client_user.pk)
        for changes, field in (
            ({'password': self.password}, 'password'),
            ({'role': User.Role.ADMIN, 'organization': None}, 'role'),
            ({'is_staff': True}, 'is_staff'),
            ({'is_superuser': True}, 'is_superuser'),
            ({'organization': None}, 'organization'),
        ):
            with self.subTest(changes=changes):
                self.assert_invalid(AccountSerializer(self.client_user, data=changes, partial=True), field)
                self.assertEqual(User.objects.values().get(pk=self.client_user.pk), before)

    def test_organization_changes_require_revoking_all_memberships(self):
        first = Membership.objects.create(project=self.project, user=self.client_user)
        second = Membership.objects.create(project=self.unassigned, user=self.client_user)
        for revoked in (None, first):
            if revoked:
                revoked.delete()
            serializer = AccountSerializer(self.client_user, data={
                'organization': str(self.other_organization.pk),
            }, partial=True)
            self.assert_invalid(serializer, 'organization')
            self.client_user.refresh_from_db()
            self.assertEqual(self.client_user.organization_id, self.organization.pk)
        same = AccountSerializer(self.client_user, data={
            'organization': str(self.organization.pk), 'role': User.Role.CLIENT,
        }, partial=True)
        self.assertTrue(same.is_valid(), same.errors)
        same.save()
        second.delete()
        serializer = AccountSerializer(self.client_user, data={
            'organization': str(self.other_organization.pk),
        }, partial=True)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        serializer.save()
        self.client_user.refresh_from_db()
        self.assertEqual(self.client_user.organization_id, self.other_organization.pk)

    def test_non_client_updates_cannot_add_organization(self):
        for account in (self.admin, self.collaborator):
            with self.subTest(role=account.role):
                self.assert_invalid(AccountSerializer(account, data={
                    'organization': str(self.organization.pk),
                }, partial=True), 'organization')

    def test_assignment_added_after_validation_blocks_organization_change_at_save(self):
        serializer = AccountSerializer(self.client_user, data={
            'organization': str(self.other_organization.pk),
        }, partial=True)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        Membership.objects.create(project=self.project, user=self.client_user)
        with self.assertRaises(ValidationError) as error:
            serializer.save()
        self.assertIn('organization', error.exception.detail)
        self.client_user.refresh_from_db()
        self.assertEqual(self.client_user.organization_id, self.organization.pk)


class AccountConcurrencyTests(TransactionTestCase):
    def test_concurrent_assignment_commit_prevents_organization_change(self):
        organization = Organization.objects.create(name='Organización concurrente')
        other = Organization.objects.create(name='Otra organización concurrente')
        project = Project.objects.create(organization=organization, title='Proyecto concurrente')
        user = User.objects.create_user(
            username='cliente.concurrente', role=User.Role.CLIENT, organization=organization,
        )
        saving = Event()
        outcome = Queue()

        def change_organization():
            close_old_connections()
            try:
                serializer = AccountSerializer(User.objects.get(pk=user.pk), data={
                    'organization': str(other.pk),
                }, partial=True)
                serializer.is_valid(raise_exception=True)
                saving.set()
                serializer.save()
                outcome.put(None)
            except Exception as error:
                outcome.put(error)
            finally:
                connection.close()

        # La otra conexión todavía no ve esta asignación sin confirmar al validar.
        # Al guardar debe esperar el bloqueo y comprobarla después del commit.
        with transaction.atomic():
            User.objects.select_for_update().get(pk=user.pk)
            membership = Membership.objects.create(project=project, user=user)
            worker = Thread(target=change_organization, daemon=True)
            worker.start()
            reached_save = saving.wait(timeout=5)
        worker.join(timeout=5)
        self.assertTrue(reached_save, 'La validación concurrente no llegó al guardado.')
        self.assertFalse(worker.is_alive(), 'La actualización quedó bloqueada.')
        error = outcome.get_nowait()
        self.assertIsInstance(error, ValidationError)
        self.assertIn('organization', error.detail)
        user.refresh_from_db()
        self.assertEqual(user.organization_id, organization.pk)
        self.assertTrue(Membership.objects.filter(pk=membership.pk).exists())


class ProjectContractTests(ContractFixtures):
    def test_trimmed_text_and_exact_output(self):
        forged_id = str(uuid4())
        serializer = ProjectSerializer(data={
            'id': forged_id,
            'organization': str(self.organization.pk), 'title': ' \n Proyecto nuevo \t',
            'description': '  Descripción nueva  ',
        })
        self.assertTrue(serializer.is_valid(), serializer.errors)
        project = serializer.save()
        self.assertNotEqual(str(project.pk), forged_id)
        self.assertEqual(serializer.data['id'], str(project.pk))
        self.assertEqual(project.title, 'Proyecto nuevo')
        self.assertEqual(project.description, 'Descripción nueva')
        self.assertEqual(set(serializer.data), {
            'id', 'organization', 'organization_name', 'title', 'description', 'created_at',
        })
        self.assertEqual(serializer.data['organization_name'], self.organization.name)
        self.assertEqual(serializer.data['organization'], str(self.organization.pk))

    def test_optional_description_and_trimmed_limits(self):
        for description in (None, '', ' \n ', ' ' + 'x' * 2000 + ' '):
            with self.subTest(description_length=len(description or '')):
                data = {'organization': str(self.organization.pk), 'title': ' ' + 'x' * 150 + ' '}
                if description is not None:
                    data['description'] = description
                serializer = ProjectSerializer(data=data)
                self.assertTrue(serializer.is_valid(), serializer.errors)
                project = serializer.save()
                self.assertEqual(project.title, 'x' * 150)
                self.assertEqual(project.description, (description or '').strip())

    def test_invalid_project_inputs(self):
        for changes, field in (
            ({'title': ''}, 'title'), ({'title': ' \n '}, 'title'),
            ({'title': None}, 'title'), ({'title': 'x' * 151}, 'title'),
            ({'description': 'x' * 2001}, 'description'),
            ({'description': None}, 'description'),
            ({'organization': None}, 'organization'),
            ({'organization': 999999}, 'organization'),
            ({'organization': str(uuid4())}, 'organization'),
            ({'organization': 'no-es-uuid'}, 'organization'),
        ):
            with self.subTest(changes=changes):
                self.assert_invalid(ProjectSerializer(data={
                    'organization': str(self.organization.pk), 'title': 'Válido', **changes,
                }), field)
        self.assert_invalid(ProjectSerializer(data={'organization': str(self.organization.pk)}), 'title')
        self.assert_invalid(ProjectSerializer(data={'title': 'Válido'}), 'organization')
        self.assertEqual(Project.objects.count(), 3)

    def test_update_preserves_organization_and_server_timestamp_on_retries(self):
        created_at = self.project.created_at
        for attempt in range(2):
            with self.subTest(attempt=attempt):
                serializer = ProjectSerializer(self.project, data={
                    'title': '  Editado  ', 'description': '  Texto  ',
                    'created_at': '2000-01-01T00:00:00Z',
                    'organization_name': 'Nombre suplantado',
                })
                self.assertTrue(serializer.is_valid(), serializer.errors)
                serializer.save()
                self.project.refresh_from_db()
                self.assertEqual(self.project.created_at, created_at)
                self.assertEqual(self.project.organization_id, self.organization.pk)
                self.assertEqual(self.project.title, 'Editado')
                self.assertEqual(self.project.description, 'Texto')
        self.assert_invalid(ProjectSerializer(self.project, data={
            'organization': str(self.other_organization.pk),
        }, partial=True), 'organization')
        self.project.refresh_from_db()
        self.assertEqual(self.project.organization_id, self.organization.pk)


class MembershipContractTests(ContractFixtures):
    def test_identity_comes_from_related_user_despite_forged_fields(self):
        forged_id = str(uuid4())
        serializer = MembershipSerializer(data={
            'id': forged_id,
            'user': str(self.client_user.pk), 'username': 'suplantado', 'name': 'Suplantado',
            'role': User.Role.ADMIN, 'is_active': False,
        })
        self.assertTrue(serializer.is_valid(), serializer.errors)
        membership = serializer.save(project=self.project)
        self.assertNotEqual(str(membership.pk), forged_id)
        self.assertEqual(serializer.data, {
            'id': str(membership.pk), 'user': str(self.client_user.pk),
            'username': self.client_user.username, 'name': self.client_user.first_name,
            'role': User.Role.CLIENT, 'is_active': True,
        })
        self.client_user.refresh_from_db()
        self.assertEqual(self.client_user.role, User.Role.CLIENT)
        self.assertTrue(self.client_user.is_active)
        self.client_user.first_name = ''
        self.client_user.is_active = False
        self.client_user.save()
        data = MembershipSerializer(Membership.objects.get(pk=membership.pk)).data
        self.assertEqual(data['name'], self.client_user.username)
        self.assertFalse(data['is_active'])

    def test_user_must_be_an_existing_relation(self):
        for data in ({}, {'user': None}, {'user': 999999}, {'user': 'nombre enviado'},
                     {'user': str(uuid4())}):
            with self.subTest(data=data):
                self.assert_invalid(MembershipSerializer(data=data), 'user')
        self.assertFalse(Membership.objects.exists())


class ProjectPermissionTests(ContractFixtures):
    def test_admin_requires_active_authenticated_role_independent_of_staff(self):
        permission = IsAgencyAdmin()
        for account in (self.admin, self.collaborator, self.client_user):
            for staff in (False, True):
                for active in (False, True):
                    with self.subTest(role=account.role, staff=staff, active=active):
                        account.is_staff = staff
                        account.is_superuser = staff
                        account.is_active = active
                        request = SimpleNamespace(user=account)
                        expected = active and account.role == User.Role.ADMIN
                        self.assertEqual(permission.has_permission(request, None), expected)
                        self.assertEqual(permission.has_object_permission(request, None, self.project), expected)
        self.assertFalse(permission.has_permission(SimpleNamespace(user=AnonymousUser()), None))

    def test_visible_projects_requires_membership_and_client_organization(self):
        for account in (self.collaborator, self.client_user):
            Membership.objects.create(project=self.project, user=account)
            Membership.objects.create(project=self.foreign, user=account)
        self.assertEqual(list(visible_projects(self.admin)), sorted(
            [self.project, self.unassigned, self.foreign], key=lambda project: project.pk,
        ))
        self.assertEqual(list(visible_projects(self.collaborator)), sorted(
            [self.project, self.foreign], key=lambda project: project.pk,
        ))
        self.assertEqual(list(visible_projects(self.client_user)), [self.project])
        self.assertFalse(visible_projects(AnonymousUser()).exists())
        self.assertFalse(visible_projects(None).exists())
        self.client_user.organization = None
        self.assertFalse(visible_projects(self.client_user).exists())
        for account in (self.admin, self.collaborator, self.client_user):
            account.is_active = False
            self.assertFalse(visible_projects(account).exists())

    def test_staff_and_superuser_without_known_role_have_no_project_access(self):
        self.collaborator.role = 'desconocido'
        self.collaborator.is_staff = True
        self.collaborator.is_superuser = True
        Membership.objects.create(project=self.project, user=self.collaborator)
        self.assertFalse(visible_projects(self.collaborator).exists())

    def test_revocation_and_organization_change_take_effect_on_next_query(self):
        membership = Membership.objects.create(project=self.project, user=self.client_user)
        self.assertTrue(visible_projects(self.client_user).filter(pk=self.project.pk).exists())
        membership.delete()
        self.assertFalse(visible_projects(self.client_user).exists())
        Membership.objects.create(project=self.project, user=self.client_user)
        self.client_user.organization = self.other_organization
        self.client_user.save()
        self.assertFalse(visible_projects(User.objects.get(pk=self.client_user.pk)).exists())

    def test_project_access_checks_methods_visibility_and_active_status(self):
        for account in (self.collaborator, self.client_user):
            Membership.objects.create(project=self.project, user=account)
        permission = ProjectAccess()
        accounts = (self.admin, self.collaborator, self.client_user, AnonymousUser())
        for account in accounts:
            for method in ('GET', 'HEAD', 'OPTIONS', 'POST', 'PUT', 'PATCH', 'DELETE'):
                for project in (self.project, self.unassigned, self.foreign):
                    with self.subTest(account=account, method=method, project=project.pk):
                        request = SimpleNamespace(user=account, method=method)
                        authenticated = account.is_authenticated
                        admin = authenticated and account.role == User.Role.ADMIN
                        allowed = authenticated and (method in ('GET', 'HEAD', 'OPTIONS') or admin)
                        self.assertEqual(permission.has_permission(request, None), allowed)
                        self.assertEqual(
                            permission.has_object_permission(request, None, project),
                            allowed and (admin or project == self.project),
                        )
        for account in accounts[:-1]:
            account.is_active = False
            for method in ('GET', 'POST'):
                request = SimpleNamespace(user=account, method=method)
                self.assertFalse(permission.has_permission(request, None))
                self.assertFalse(permission.has_object_permission(request, None, self.project))
