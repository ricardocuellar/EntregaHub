from rest_framework.permissions import BasePermission, SAFE_METHODS

from accounts.models import User
from projects.models import Project


def _is_active_authenticated(user):
    return bool(user and user.is_authenticated and user.is_active)


class IsAgencyAdmin(BasePermission):
    def has_permission(self, request, view):
        return _is_active_authenticated(request.user) and request.user.role == User.Role.ADMIN

    def has_object_permission(self, request, view, obj):
        return self.has_permission(request, view)


def visible_projects(user):
    projects = Project.objects.all()
    if not _is_active_authenticated(user):
        return projects.none()
    if user.role == User.Role.ADMIN:
        return projects
    if user.role == User.Role.COLLABORATOR:
        return projects.filter(membership__user=user)
    if user.role == User.Role.CLIENT and user.organization_id is not None:
        return projects.filter(membership__user=user, organization_id=user.organization_id)
    return projects.none()


class ProjectAccess(BasePermission):
    def has_permission(self, request, view):
        if not _is_active_authenticated(request.user):
            return False
        return request.method in SAFE_METHODS or IsAgencyAdmin().has_permission(request, view)

    def has_object_permission(self, request, view, obj):
        return self.has_permission(request, view) and visible_projects(request.user).filter(pk=obj.pk).exists()
