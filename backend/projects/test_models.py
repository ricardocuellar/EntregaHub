import uuid
from io import StringIO
from unittest.mock import DEFAULT, patch

from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase, override_settings

from accounts.models import User
from projects.models import Membership, Organization, Project


@override_settings(DEBUG=True)
class SeedProjectsDemoTests(TestCase):
    password = 'Ficticia-proyectos-123!'

    def setUp(self):
        environment = patch.dict('os.environ', {'DEMO_PASSWORD': self.password})
        environment.start()
        self.addCleanup(environment.stop)

    def run_seed(self):
        output = StringIO()
        call_command('seed_projects_demo', stdout=output)
        return output.getvalue()

    def snapshot(self):
        return {
            model._meta.label: list(model.objects.order_by('pk').values())
            for model in (User, Session, Organization, Project, Membership)
        }

    def test_repeated_load_preserves_accounts_passwords_sessions_and_records(self):
        user = User.objects.create_user(
            username='cliente.demo', first_name='Nombre conservado',
            password='Ficticia-anterior-456!', role=User.Role.CLIENT,
        )
        self.client.force_login(user)
        before = User.objects.values().get(pk=user.pk)
        sessions = list(Session.objects.values())

        output = self.run_seed()

        aurora = Organization.objects.get(name='Café Aurora')
        nube = Organization.objects.get(name='Estudio Nube')
        self.assertEqual(Organization.objects.count(), 2)
        self.assertEqual(Project.objects.count(), 3)
        self.assertEqual(set(Project.objects.values_list('title', 'organization_id')), {
            ('Identidad visual', aurora.pk),
            ('Campaña de temporada', aurora.pk),
            ('Sitio corporativo', nube.pk),
        })
        self.assertEqual(User.objects.count(), 5)
        before['organization_id'] = aurora.pk
        self.assertEqual(User.objects.values().get(pk=user.pk), before)
        self.assertEqual(list(Session.objects.values()), sessions)
        self.assertEqual(Membership.objects.count(), 3)
        self.assertEqual(set(Membership.objects.values_list(
            'user__username', 'project__title', 'project__organization_id',
        )), {
            ('colaborador.demo', 'Identidad visual', aurora.pk),
            ('cliente.demo', 'Identidad visual', aurora.pk),
            ('cliente.nube', 'Sitio corporativo', nube.pk),
        })
        self.assertFalse(Membership.objects.filter(user__username='cliente.sinproyecto').exists())
        for model in (User, Organization, Project, Membership):
            for record in model.objects.all():
                with self.subTest(model=model._meta.label, pk=record.pk):
                    self.assertIsInstance(record.pk, uuid.UUID)
                    self.assertEqual(record.pk.version, 4)
        for account in User.objects.exclude(organization=None):
            self.assertIsInstance(account.organization_id, uuid.UUID)
            self.assertEqual(account.organization_id, account.organization.pk)
        for project in Project.objects.all():
            self.assertIsInstance(project.organization_id, uuid.UUID)
            self.assertEqual(project.organization_id, project.organization.pk)
        for membership in Membership.objects.all():
            self.assertIsInstance(membership.user_id, uuid.UUID)
            self.assertIsInstance(membership.project_id, uuid.UUID)
            self.assertEqual(membership.user_id, membership.user.pk)
            self.assertEqual(membership.project_id, membership.project.pk)
        for username, first_name, role, organization in (
            ('admin.demo', 'Ana', User.Role.ADMIN, None),
            ('colaborador.demo', 'Leo', User.Role.COLLABORATOR, None),
            ('cliente.nube', 'Nora', User.Role.CLIENT, nube),
            ('cliente.sinproyecto', 'Luz', User.Role.CLIENT, aurora),
        ):
            account = User.objects.get(username=username)
            self.assertEqual(account.first_name, first_name)
            self.assertEqual(account.role, role)
            self.assertEqual(account.organization, organization)
            self.assertTrue(account.check_password(self.password))
            self.assertFalse(account.is_staff)
            self.assertFalse(account.is_superuser)

        before = self.snapshot()
        output += self.run_seed()
        self.assertEqual(self.snapshot(), before)

        user.refresh_from_db()
        self.assertTrue(user.check_password('Ficticia-anterior-456!'))
        user.set_password('Ficticia-cambiada-789!')
        user.first_name = 'Nombre editado'
        user.email = 'editado@example.test'
        user.is_active = False
        user.save()
        project = Project.objects.get(title='Identidad visual')
        project.description = 'Descripción conservada'
        project.save()
        Membership.objects.create(
            project=Project.objects.get(title='Campaña de temporada'), user=user,
        )
        before = self.snapshot()
        with patch.dict('os.environ', {'DEMO_PASSWORD': 'Ficticia-nueva-000!'}):
            output += self.run_seed()
        self.assertEqual(self.snapshot(), before)
        for secret in (self.password, 'Ficticia-anterior-456!',
                       'Ficticia-cambiada-789!', 'Ficticia-nueva-000!',
                       *User.objects.values_list('password', flat=True)):
            self.assertNotIn(secret, output)

    @override_settings(DEBUG=False)
    def test_rejects_without_debug(self):
        before = self.snapshot()
        with self.assertRaisesMessage(CommandError, 'DEBUG=True'):
            self.run_seed()
        self.assertEqual(self.snapshot(), before)

    def test_rejects_missing_or_blank_password(self):
        for environment in ({}, {'DEMO_PASSWORD': ''}, {'DEMO_PASSWORD': '   '}):
            with self.subTest(environment=environment):
                before = self.snapshot()
                with patch.dict('os.environ', environment, clear=True):
                    with self.assertRaisesMessage(CommandError, 'DEMO_PASSWORD'):
                        self.run_seed()
                self.assertEqual(self.snapshot(), before)

    def test_incompatible_roles_or_organizations_roll_back_everything(self):
        for username, role in (
            ('admin.demo', User.Role.ADMIN),
            ('colaborador.demo', User.Role.COLLABORATOR),
            ('cliente.demo', User.Role.CLIENT),
            ('cliente.nube', User.Role.CLIENT),
            ('cliente.sinproyecto', User.Role.CLIENT),
        ):
            for conflict in ('role', 'organization'):
                with self.subTest(username=username, conflict=conflict):
                    with transaction.atomic():
                        other = Organization.objects.create(name='Organización ajena')
                        expected_name = 'Estudio Nube' if username == 'cliente.nube' else 'Café Aurora'
                        expected = Organization.objects.create(name=expected_name)
                        user = User.objects.create_user(
                            username=username, password='Ficticia-conservada-123!',
                            role=User.Role.COLLABORATOR if role == User.Role.CLIENT else User.Role.CLIENT,
                            organization=expected if role == User.Role.CLIENT else None,
                        )
                        if conflict == 'organization':
                            user.role = role
                            user.organization = other
                            user.save()
                        self.client.force_login(user)
                        before = self.snapshot()
                        with self.assertRaisesMessage(CommandError, 'otro rol u organización'):
                            self.run_seed()
                        self.assertEqual(self.snapshot(), before)
                        transaction.set_rollback(True)

    def test_existing_additional_clients_with_null_organization_are_not_reassigned(self):
        for username in ('cliente.nube', 'cliente.sinproyecto'):
            with self.subTest(username=username):
                with transaction.atomic():
                    User.objects.create_user(username=username, role=User.Role.CLIENT)
                    before = self.snapshot()
                    with self.assertRaisesMessage(CommandError, 'otro rol u organización'):
                        self.run_seed()
                    self.assertEqual(self.snapshot(), before)
                    transaction.set_rollback(True)

    def test_failure_after_account_updates_rolls_back_entire_load(self):
        User.objects.create_user(username='cliente.demo', role=User.Role.CLIENT)
        before = self.snapshot()
        for manager in (Project.objects, Membership.objects):
            with self.subTest(model=manager.model._meta.label):
                with patch.object(
                    manager, 'get_or_create', wraps=manager.get_or_create,
                    side_effect=[DEFAULT, RuntimeError('Fallo simulado')],
                ) as create:
                    with self.assertRaisesMessage(RuntimeError, 'Fallo simulado'):
                        self.run_seed()
                self.assertEqual(create.call_count, 2)
                self.assertEqual(self.snapshot(), before)


class ProjectRelationsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.organization = Organization.objects.create(name='Organización ficticia')
        cls.project = Project.objects.create(organization=cls.organization, title='Proyecto ficticio')
        cls.user = User.objects.create_user(username='participante.demo')

    def test_membership_pair_is_unique_in_database(self):
        membership = Membership.objects.create(project=self.project, user=self.user)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Membership.objects.create(project=self.project, user=self.user)
        self.assertEqual(list(Membership.objects.values_list('pk', flat=True)), [membership.pk])
        other_project = Project.objects.create(organization=self.organization, title='Otro proyecto')
        Membership.objects.create(project=other_project, user=self.user)
        other_user = User.objects.create_user(username='otro.demo')
        Membership.objects.create(project=self.project, user=other_user)
        self.assertEqual(Membership.objects.count(), 3)

    def test_organization_is_protected_by_project(self):
        with self.assertRaises(ProtectedError):
            self.organization.delete()
        self.assertTrue(Project.objects.filter(pk=self.project.pk).exists())

    def test_organization_is_protected_by_user_without_projects(self):
        organization = Organization.objects.create(name='Sin proyectos')
        self.user.organization = organization
        self.user.save(update_fields=['organization'])
        with self.assertRaises(ProtectedError):
            organization.delete()
        self.user.refresh_from_db()
        self.assertEqual(self.user.organization, organization)

    def test_membership_protects_user_and_cascades_with_project(self):
        membership = Membership.objects.create(project=self.project, user=self.user)
        with self.assertRaises(ProtectedError):
            self.user.delete()
        self.assertTrue(Membership.objects.filter(pk=membership.pk).exists())
        self.project.delete()
        self.assertFalse(Membership.objects.exists())
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())
        self.assertTrue(Organization.objects.filter(pk=self.organization.pk).exists())
