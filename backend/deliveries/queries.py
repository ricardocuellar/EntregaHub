from accounts.models import User
from django.db.models import Exists, OuterRef

from deliveries.models import Comment, Deliverable, DeliveryVersion
from projects.permissions import visible_projects


def visible_versions(user):
    queryset = DeliveryVersion.objects.filter(deliverable__project__in=visible_projects(user))
    if user.role == User.Role.CLIENT:
        queryset = queryset.exclude(status=DeliveryVersion.Status.DRAFT)
    return queryset.order_by('number', 'id')


def visible_deliverables(user):
    queryset = Deliverable.objects.filter(project__in=visible_projects(user))
    if user.role == User.Role.CLIENT:
        queryset = queryset.filter(Exists(
            visible_versions(user).filter(deliverable_id=OuterRef('pk')),
        ))
    return queryset.order_by('created_at', 'id')


def visible_comments(user):
    queryset = Comment.objects.filter(version__in=visible_versions(user))
    if user.role == User.Role.CLIENT:
        queryset = queryset.filter(is_internal=False)
    return queryset.order_by('created_at', 'id')
