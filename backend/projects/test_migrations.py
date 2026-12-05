import uuid

from django.db import connection, models
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class OrganizationMigrationTests(TransactionTestCase):
    def restore_schema(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_fresh_install_creates_uuid_primary_keys_and_relations(self):
        # Solo se reinician las tablas propias de la base de pruebas.
        self.addCleanup(self.restore_schema)
        executor = MigrationExecutor(connection)
        executor.migrate([('accounts', None), ('projects', None)])
        tables = set(connection.introspection.table_names())
        own_tables = {
            'accounts_user', 'accounts_user_groups', 'accounts_user_user_permissions',
            'projects_organization', 'projects_project', 'projects_membership',
        }
        self.assertTrue(own_tables.isdisjoint(tables))

        # User debe poder crearse antes de Organization, sin dependencia circular.
        executor = MigrationExecutor(connection)
        initial_targets = [('accounts', '0001_initial')]
        executor.migrate(initial_targets)
        initial_apps = executor.loader.project_state(initial_targets).apps
        InitialUser = initial_apps.get_model('accounts', 'User')
        self.assertIsInstance(InitialUser._meta.pk, models.UUIDField)
        self.assertNotIn('organization', [field.name for field in InitialUser._meta.fields])
        self.assertNotIn('projects_organization', connection.introspection.table_names())

        executor = MigrationExecutor(connection)
        targets = executor.loader.graph.leaf_nodes()
        executor.migrate(targets)
        apps = executor.loader.project_state(targets).apps
        User = apps.get_model('accounts', 'User')
        Organization = apps.get_model('projects', 'Organization')
        Project = apps.get_model('projects', 'Project')
        Membership = apps.get_model('projects', 'Membership')

        organization = Organization.objects.create(name='Organización ficticia UUID')
        user = User.objects.create(username='cliente.uuid', role='cliente', organization=organization)
        project = Project.objects.create(organization=organization, title='Proyecto ficticio UUID')
        membership = Membership.objects.create(project=project, user=user)
        for instance in (user, organization, project, membership):
            with self.subTest(model=instance._meta.label):
                pk = instance._meta.pk
                self.assertEqual(pk.name, 'id')
                self.assertIsInstance(pk, models.UUIDField)
                self.assertIs(pk.default, uuid.uuid4)
                self.assertFalse(pk.editable)
                instance.refresh_from_db()
                self.assertIsInstance(instance.pk, uuid.UUID)
                self.assertEqual(instance.pk.version, 4)

        for model, field_name, related in (
            (User, 'organization', organization),
            (Project, 'organization', organization),
            (Membership, 'project', project),
            (Membership, 'user', user),
        ):
            with self.subTest(model=model._meta.label, field=field_name):
                field = model._meta.get_field(field_name)
                self.assertIs(field.target_field, related._meta.pk)
                self.assertTrue(model.objects.filter(**{field.attname: related.pk}).exists())
                with connection.cursor() as cursor:
                    constraints = connection.introspection.get_constraints(cursor, model._meta.db_table)
                self.assertTrue(any(
                    constraint['columns'] == [field.column]
                    and constraint['foreign_key'] == (related._meta.db_table, 'id')
                    for constraint in constraints.values()
                ))

        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT table_name, column_name, data_type FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name IN "
                "('accounts_user', 'accounts_user_groups', 'accounts_user_user_permissions', "
                "'projects_organization', 'projects_project', 'projects_membership') "
                "AND (column_name = 'id' OR column_name IN ('user_id', 'organization_id', 'project_id'))"
            )
            columns = {(table, column): data_type for table, column, data_type in cursor.fetchall()}
        for table, column in (
            ('accounts_user', 'id'), ('accounts_user', 'organization_id'),
            ('projects_organization', 'id'),
            ('projects_project', 'id'), ('projects_project', 'organization_id'),
            ('projects_membership', 'id'), ('projects_membership', 'project_id'),
            ('projects_membership', 'user_id'), ('accounts_user_groups', 'user_id'),
            ('accounts_user_user_permissions', 'user_id'),
        ):
            with self.subTest(table=table, column=column):
                self.assertEqual(columns[(table, column)], 'uuid')
