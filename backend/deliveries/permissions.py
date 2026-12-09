from rest_framework.permissions import BasePermission, SAFE_METHODS

from accounts.models import User


class DeliverableAccess(BasePermission):
    # Las vistas resuelven siempre el proyecto mediante visible_projects().
    def has_permission(self, request, view):
        user = request.user
        if not (user and user.is_authenticated and user.is_active):
            return False
        return request.method in SAFE_METHODS or (
            request.method == 'POST'
            and user.role in (User.Role.ADMIN, User.Role.COLLABORATOR)
        )
