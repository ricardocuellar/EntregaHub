from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import BasePermission, SAFE_METHODS

from accounts.models import User


class CommentSessionAuthentication(SessionAuthentication):
    def enforce_csrf(self, request):
        # Keep Django's cookie/header/form CSRF checks, without DRF's POST
        # property parsing JSON before the view can resolve the visible object.
        super().enforce_csrf(request._request)


class CommentAccess(BasePermission):
    # Clients may POST; object visibility and locked state are checked by the flow.
    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_active)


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


class DecisionAccess(BasePermission):
    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_active and user.role == User.Role.CLIENT)
