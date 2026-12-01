from django.conf import settings
from django.db import models


class Organization(models.Model):
    name = models.CharField(max_length=150)

    class Meta:
        ordering = ['id']


class Project(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    title = models.CharField(max_length=150)
    description = models.TextField(max_length=2000, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['id']


class Membership(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)

    class Meta:
        ordering = ['id']
        constraints = [
            models.UniqueConstraint(
                fields=['project', 'user'],
                name='unique_project_user_membership',
            ),
        ]
