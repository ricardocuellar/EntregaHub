import logging

from django.db import DatabaseError, transaction
from rest_framework.exceptions import APIException
from rest_framework.generics import get_object_or_404

from accounts.models import User
from deliveries.models import Deliverable, DeliveryVersion
from deliveries.queries import visible_versions
from deliveries.serializers import CommentSerializer, DeliveryVersionSerializer
from projects.models import Project
from projects.permissions import visible_projects


logger = logging.getLogger(__name__)


class VersionConflict(APIException):
    status_code = 409
    default_detail = 'Ya existe un borrador o una revisión abierta para este entregable.'


class VersionWriteError(APIException):
    status_code = 503
    default_detail = 'No se pudo guardar la versión. Inténtalo de nuevo.'


class CommentConflict(APIException):
    status_code = 409
    default_detail = 'Esta versión no admite nuevos comentarios.'


def ensure_commentable(version):
    if version.status not in [DeliveryVersion.Status.DRAFT, DeliveryVersion.Status.IN_REVIEW,
                              DeliveryVersion.Status.CHANGES_REQUESTED]:
        raise CommentConflict()


def create_comment(*, version, user, data):
    with transaction.atomic():
        # Match assignment/revocation and version writes: Project -> User ->
        # Deliverable -> DeliveryVersion. Never lock joined rows implicitly.
        get_object_or_404(Project.objects.select_for_update(), pk=version.deliverable.project_id)
        current_user = get_object_or_404(
            User.objects.select_for_update(), pk=user.pk, is_active=True,
            role__in=[User.Role.ADMIN, User.Role.COLLABORATOR, User.Role.CLIENT],
        )
        deliverable = get_object_or_404(
            Deliverable.objects.select_for_update(of=('self',)).filter(
                project__in=visible_projects(current_user),
            ), pk=version.deliverable_id,
        )
        locked = get_object_or_404(
            visible_versions(current_user).select_for_update(of=('self',)),
            pk=version.pk, deliverable=deliverable,
        )
        ensure_commentable(locked)
        serializer = CommentSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        serializer.save(version=locked, author=current_user,
                        is_internal=locked.status == DeliveryVersion.Status.DRAFT)
        result = serializer.data
    return result


def create_version(*, deliverable, user, upload):
    storage = DeliveryVersion._meta.get_field('pdf').storage
    saved_name = None
    try:
        # The exception boundary includes __exit__/commit, not just INSERT.
        with transaction.atomic():
            # Same project -> user lock order as participant revocation.
            Project.objects.select_for_update().get(pk=deliverable.project_id)
            current_user = get_object_or_404(User.objects.select_for_update(), pk=user.pk,
                                           is_active=True,
                                           role__in=[User.Role.ADMIN, User.Role.COLLABORATOR])
            locked = get_object_or_404(
                Deliverable.objects.select_for_update().filter(
                    project__in=visible_projects(current_user),
                ), pk=deliverable.pk,
            )
            latest = DeliveryVersion.objects.filter(deliverable=locked).order_by('-number').first()
            if (DeliveryVersion.objects.filter(deliverable=locked, status__in=[
                    DeliveryVersion.Status.DRAFT, DeliveryVersion.Status.IN_REVIEW,
            ]).exists() or (latest is not None and latest.status not in [
                    DeliveryVersion.Status.CHANGES_REQUESTED, DeliveryVersion.Status.APPROVED,
            ])):
                raise VersionConflict()
            upload.seek(0)
            saved_name = storage.save(upload.name, upload)
            version = DeliveryVersion.objects.create(
                deliverable=locked, number=latest.number + 1 if latest else 1,
                pdf=saved_name, author=current_user, status=DeliveryVersion.Status.DRAFT,
            )
            data = DeliveryVersionSerializer(version).data
        return data
    except Exception as error:
        if saved_name is not None:
            try:
                storage.delete(saved_name)
            except OSError:
                logger.error('No se pudo limpiar el archivo de una carga fallida.')
        if isinstance(error, (OSError, DatabaseError)):
            raise VersionWriteError() from error
        raise


def submit_review(*, version, user):
    from django.utils import timezone
    with transaction.atomic():
        get_object_or_404(Project.objects.select_for_update(), pk=version.deliverable.project_id)
        current_user = get_object_or_404(
            User.objects.select_for_update(), pk=user.pk, is_active=True,
            role__in=[User.Role.ADMIN, User.Role.COLLABORATOR],
        )
        deliverable = get_object_or_404(
            Deliverable.objects.select_for_update(of=('self',)).filter(
                project__in=visible_projects(current_user)), pk=version.deliverable_id,
        )
        locked = get_object_or_404(
            DeliveryVersion.objects.select_for_update(), pk=version.pk, deliverable=deliverable,
        )
        if locked.status == DeliveryVersion.Status.DRAFT:
            locked.status = DeliveryVersion.Status.IN_REVIEW
            locked.submitted_by = current_user
            locked.submitted_at = timezone.now()
            locked.save(update_fields=['status', 'submitted_by', 'submitted_at'])
        elif locked.status != DeliveryVersion.Status.IN_REVIEW:
            raise VersionConflict('Esta versión no puede enviarse a revisión.')
        return DeliveryVersionSerializer(locked).data
