import uuid

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models

from deliveries.storage import PrivateFileStorage
from projects.models import Project


class Deliverable(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, on_delete=models.PROTECT)
    title = models.CharField(max_length=150)
    description = models.TextField(max_length=2000, blank=True)
    target_date = models.DateField()
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'id']


class DeliveryVersion(models.Model):
    class Status(models.TextChoices):
        DRAFT = 'borrador', 'Borrador'
        IN_REVIEW = 'en_revision', 'En revisión'
        CHANGES_REQUESTED = 'cambios_solicitados', 'Cambios solicitados'
        APPROVED = 'aprobada', 'Aprobada'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    deliverable = models.ForeignKey(Deliverable, on_delete=models.PROTECT)
    number = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    pdf = models.FileField(storage=PrivateFileStorage())
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                     null=True, blank=True, related_name='submitted_versions')
    submitted_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)

    class Meta:
        ordering = ['number', 'id']
        constraints = [
            models.UniqueConstraint(fields=['deliverable', 'number'], name='unique_deliverable_version_number'),
            models.CheckConstraint(condition=models.Q(number__gt=0), name='version_number_positive'),
        ]


class Comment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    version = models.ForeignKey(DeliveryVersion, on_delete=models.PROTECT)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    text = models.TextField(max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)
    # Required creation-time snapshot, supplied by the server's write flow.
    is_internal = models.BooleanField(editable=False)

    class Meta:
        ordering = ['created_at', 'id']


class Decision(models.Model):
    class Action(models.TextChoices):
        APPROVE = 'aprobar', 'Aprobar'
        REQUEST_CHANGES = 'solicitar_cambios', 'Solicitar cambios'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    version = models.OneToOneField(DeliveryVersion, on_delete=models.PROTECT, related_name='decision')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    action = models.CharField(max_length=20, choices=Action.choices)
    request_id = models.UUIDField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'id']
        constraints = [
            models.UniqueConstraint(fields=['actor', 'request_id'], name='unique_actor_decision_request'),
        ]
