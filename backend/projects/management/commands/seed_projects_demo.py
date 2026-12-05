import os
from io import StringIO

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import User
from projects.models import Membership, Organization, Project


class Command(BaseCommand):
    help = 'Carga organizaciones, proyectos y asignaciones ficticias en desarrollo.'

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError('seed_projects_demo solo está permitido con DEBUG=True.')
        password = os.environ.get('DEMO_PASSWORD')
        if not password or not password.strip():
            raise CommandError('Configura DEMO_PASSWORD en el entorno.')

        with transaction.atomic():
            aurora, _ = Organization.objects.get_or_create(name='Café Aurora')
            nube, _ = Organization.objects.get_or_create(name='Estudio Nube')

            # El comando original conserva las cuentas y sus contraseñas.
            # Evita anunciar éxito antes de terminar la transacción exterior.
            call_command('seed_demo', stdout=StringIO())
            accounts = (
                ('admin.demo', User.Role.ADMIN, 'Ana', None),
                ('colaborador.demo', User.Role.COLLABORATOR, 'Leo', None),
                ('cliente.demo', User.Role.CLIENT, 'Mara', aurora),
                ('cliente.nube', User.Role.CLIENT, 'Nora', nube),
                ('cliente.sinproyecto', User.Role.CLIENT, 'Luz', aurora),
            )
            users = {}
            for username, role, first_name, organization in accounts:
                user, created = User.objects.select_for_update().get_or_create(
                    username=username,
                    defaults={
                        'role': role,
                        'first_name': first_name,
                        'organization': organization,
                    },
                )
                organization_id = organization.pk if organization else None
                allowed_organizations = {organization_id}
                if username == 'cliente.demo':
                    allowed_organizations.add(None)
                if user.role != role or user.organization_id not in allowed_organizations:
                    raise CommandError(
                        f'La cuenta {username} tiene otro rol u organización; carga cancelada.'
                    )
                if created:
                    user.set_password(password)
                    user.save(update_fields=['password'])
                if username == 'cliente.demo' and user.organization_id is None:
                    user.organization = aurora
                    user.save(update_fields=['organization'])
                users[username] = user

            projects = {}
            for organization, title in (
                (aurora, 'Identidad visual'),
                (aurora, 'Campaña de temporada'),
                (nube, 'Sitio corporativo'),
            ):
                project, _ = Project.objects.get_or_create(organization=organization, title=title)
                projects[(organization.pk, title)] = project

            for username, organization, title in (
                ('colaborador.demo', aurora, 'Identidad visual'),
                ('cliente.demo', aurora, 'Identidad visual'),
                ('cliente.nube', nube, 'Sitio corporativo'),
            ):
                Membership.objects.get_or_create(
                    project=projects[(organization.pk, title)], user=users[username],
                )

        self.stdout.write(self.style.SUCCESS(
            'Datos ficticios cargados; cuentas existentes conservadas; asignaciones completadas.'
        ))
