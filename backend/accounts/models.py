import uuid

from django.contrib.auth.models import AbstractUser
from django.db import models

class User(AbstractUser):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    class Role(models.TextChoices):
        ADMIN = 'administrador', 'Administrador'
        COLLABORATOR = 'colaborador', 'Colaborador'
        CLIENT = 'cliente', 'Cliente'

    role = models.CharField(max_length=20, choices=Role.choices, default=Role.CLIENT)
    organization = models.ForeignKey(
        'projects.Organization', on_delete=models.PROTECT, null=True, blank=True,
    )
