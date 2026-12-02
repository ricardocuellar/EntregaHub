from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.contrib.sessions.backends.db import SessionStore
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone

from accounts.models import User


class OrganizationMigrationTests(TransactionTestCase):
    def restore_schema(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_upgrade_preserves_existing_accounts_and_authenticated_session(self):
        # Solo se retrocede el esquema de la base de pruebas, nunca el de desarrollo.
        self.addCleanup(self.restore_schema)
        executor = MigrationExecutor(connection)
        old_targets = [('accounts', '0001_initial'), ('sessions', '0001_initial')]
        executor.migrate([*old_targets, ('projects', None)])
        old_apps = executor.loader.project_state(old_targets).apps
        OldUser = old_apps.get_model('accounts', 'User')
        OldSession = old_apps.get_model('sessions', 'Session')
        self.assertNotIn('organization', [field.name for field in OldUser._meta.fields])

        password = 'Ficticia-migracion-123!'
        password_hash = make_password(password)
        before = []
        for username, role, name in (
            ('cliente.previo', 'cliente', 'Cliente previo'),
            ('colaborador.previo', 'colaborador', 'Colaborador previo'),
            ('admin.previo', 'administrador', 'Administrador previo'),
        ):
            account = OldUser.objects.create(
                username=username, role=role, first_name=name,
                last_name='Conservado', password=password_hash,
            )
            before.append(OldUser.objects.values().get(pk=account.pk))
        owner = before[0]
        session_key = 'sesionficticiaanterioralamigracion'
        session = OldSession.objects.create(
            session_key=session_key,
            session_data=SessionStore().encode({
                '_auth_user_id': str(owner['id']),
                '_auth_user_backend': 'django.contrib.auth.backends.ModelBackend',
                '_auth_user_hash': User(password=password_hash).get_session_auth_hash(),
            }),
            expire_date=timezone.now() + timedelta(days=1),
        )
        session_before = OldSession.objects.values().get(pk=session.pk)

        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        new_apps = executor.loader.project_state(executor.loader.graph.leaf_nodes()).apps
        NewUser = new_apps.get_model('accounts', 'User')
        NewSession = new_apps.get_model('sessions', 'Session')
        self.assertEqual(NewUser.objects.count(), len(before))
        for previous in before:
            expected = {**previous, 'organization_id': None}
            self.assertEqual(NewUser.objects.values().get(pk=previous['id']), expected)
            self.assertTrue(User.objects.get(pk=previous['id']).check_password(password))
        self.assertFalse(new_apps.get_model('projects', 'Organization').objects.exists())
        self.assertEqual(NewSession.objects.values().get(pk=session.pk), session_before)
        self.client.cookies[settings.SESSION_COOKIE_NAME] = session_key
        response = self.client.get('/api/auth/me/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['user'], {
            'id': owner['id'], 'username': owner['username'],
            'name': owner['first_name'], 'role': owner['role'],
        })
