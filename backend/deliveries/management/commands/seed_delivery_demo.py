from datetime import date
from io import BytesIO

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, transaction
from django.db.models import Q
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from accounts.models import User
from deliveries.models import Deliverable, DeliveryVersion
from deliveries.validators import validate_pdf
from projects.models import Membership, Organization, Project


EXAMPLES = (
    ('Demostración de versiones', DeliveryVersion.Status.CHANGES_REQUESTED, 'Version history'),
    ('Demostración de descarga', DeliveryVersion.Status.IN_REVIEW, 'Private download'),
)
TARGET_DATE = date(2026, 12, 20)


def description(title):
    return (f'EJEMPLO FICTICIO DE ARCHIVOS: {title}. '
            'Estado preparado para demostración; no representa una decisión real de un cliente.')


def example_pdf(label):
    """Small, deterministic PDFs generated with the already installed pypdf."""
    writer = PdfWriter()
    page = writer.add_blank_page(width=420, height=180)
    page[NameObject('/Resources')] = DictionaryObject({
        NameObject('/Font'): DictionaryObject({
            NameObject('/F1'): DictionaryObject({
                NameObject('/Type'): NameObject('/Font'),
                NameObject('/Subtype'): NameObject('/Type1'),
                NameObject('/BaseFont'): NameObject('/Helvetica'),
            }),
        }),
    })
    content = DecodedStreamObject()
    content.set_data((
        'BT /F1 12 Tf 20 145 Td (EntregaHub - FICTIONAL FILE EXAMPLE) Tj '
        f'0 -25 Td ({label} - V1) Tj '
        '0 -25 Td (Prepared state. No real client decision.) Tj ET'
    ).encode('ascii'))
    page[NameObject('/Contents')] = writer._add_object(content)
    writer.add_metadata({'/Title': f'EntregaHub demo: {label}', '/Author': 'EntregaHub demo'})
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def exactly_one(queryset, label):
    rows = list(queryset[:2])
    if len(rows) != 1:
        raise CommandError(f'Se requiere un único {label}; encontrados: {len(rows)}. No se modificó la compatibilidad.')
    return rows[0]


class Command(BaseCommand):
    help = 'Prepara únicamente dos ejemplos ficticios de PDF en el proyecto demo existente (solo DEBUG).'

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError('seed_delivery_demo solo está permitido con DEBUG=True.')
        storage = DeliveryVersion._meta.get_field('pdf').storage
        saved_names = []
        results = []
        try:
            # Own the commit boundary: a caller cannot roll back the database
            # after this command has finished its file cleanup boundary.
            with transaction.atomic(durable=True):
                organization = exactly_one(Organization.objects.filter(name='Café Aurora'), 'Café Aurora')
                # Serialize seed retries and uploads using the existing project lock.
                project = exactly_one(Project.objects.select_for_update().filter(
                    organization=organization, title='Identidad visual',
                ), 'proyecto Café Aurora / Identidad visual')
                users = {
                    user.username: user for user in User.objects.select_for_update().filter(
                        username__in=['colaborador.demo', 'cliente.demo'],
                    ).order_by('pk')
                }
                for username, role in (('colaborador.demo', User.Role.COLLABORATOR),
                                       ('cliente.demo', User.Role.CLIENT)):
                    user = users.get(username)
                    if user is None or not user.is_active or user.role != role:
                        raise CommandError(f'Falta la cuenta activa {username} con rol {role}.')
                    if username == 'cliente.demo' and user.organization_id != organization.pk:
                        raise CommandError('cliente.demo debe pertenecer a Café Aurora; no se cambiará su organización.')
                    if not Membership.objects.filter(project=project, user=user).exists():
                        raise CommandError(f'Falta la asignación existente de {username} a Identidad visual.')
                author = users['colaborador.demo']
                prepared = []
                # Check both examples before writing any file or row.
                for title, status, label in EXAMPLES:
                    content = example_pdf(label)
                    validate_pdf(ContentFile(content, name='demo.pdf'))
                    matches = list(Deliverable.objects.select_for_update().filter(
                        Q(title=title) | Q(description=description(title)),
                    )[:2])
                    if len(matches) > 1:
                        raise CommandError(f'Conflicto en «{title}»: hay varios ejemplos candidatos.')
                    existing = matches[0] if matches else None
                    if existing:
                        self.check_existing(existing, project, author, title, status, content, storage)
                    prepared.append((title, status, content, existing))

                for title, status, content, existing in prepared:
                    if existing:
                        version = DeliveryVersion.objects.get(deliverable=existing)
                        results.append(('Conservado', existing, version))
                        continue
                    deliverable = Deliverable.objects.create(
                        project=project, title=title, description=description(title),
                        target_date=TARGET_DATE, created_by=author,
                    )
                    name = storage.save('demo.pdf', ContentFile(content))
                    saved_names.append(name)
                    version = DeliveryVersion.objects.create(
                        deliverable=deliverable, number=1, author=author, pdf=name, status=status,
                    )
                    results.append(('Creado', deliverable, version))
        except BaseException as error:
            failed_cleanup = []
            for name in saved_names:
                try:
                    storage.delete(name)
                except OSError:
                    failed_cleanup.append(name)
            if failed_cleanup:
                raise CommandError(
                    f'Carga revertida; no se pudieron limpiar archivos de este intento: {failed_cleanup}',
                ) from error
            if isinstance(error, (OSError, DatabaseError)):
                raise CommandError('Carga revertida y archivos del intento retirados; falló la persistencia.') from error
            raise

        self.stdout.write(f'Proyecto existente: Café Aurora / Identidad visual ({project.pk}).')
        for action, deliverable, version in results:
            self.stdout.write(
                f'{action}: {deliverable.title} | entregable={deliverable.pk} | '
                f'V{version.number}={version.pk} | estado={version.status} | '
                f'autor={version.author_id} | fecha={version.created_at.isoformat()}',
            )
        self.stdout.write(self.style.SUCCESS('Estados preparados; sin aprobaciones ni eventos humanos.'))

    def check_existing(self, deliverable, project, author, title, status, content, storage):
        conflict = None
        if (deliverable.project_id != project.pk or deliverable.title != title
                or deliverable.description != description(title)
                or deliverable.target_date != TARGET_DATE or deliverable.created_by_id != author.pk
                or deliverable.pk.version != 4):
            conflict = 'los datos del entregable no coinciden'
        versions = list(DeliveryVersion.objects.select_for_update().filter(deliverable=deliverable))
        if len(versions) != 1:
            conflict = 'se esperaba únicamente V1'
        else:
            version = versions[0]
            if (version.number != 1 or version.status != status or version.author_id != author.pk
                    or version.pk.version != 4):
                conflict = 'V1 tiene otro número, estado, autor o identidad incompatible'
            else:
                try:
                    with storage.open(version.pdf.name, 'rb') as pdf:
                        if pdf.read(len(content) + 1) != content:
                            conflict = 'el PDF existente tiene otros bytes'
                except (OSError, ValueError):
                    conflict = 'el PDF existente no está disponible'
        if conflict:
            raise CommandError(f'Conflicto en «{title}» ({deliverable.pk}): {conflict}; no se sobrescribirá.')
