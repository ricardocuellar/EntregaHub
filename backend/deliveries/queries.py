from accounts.models import User
from deliveries.models import DeliveryVersion
from projects.permissions import visible_projects


def visible_versions(user):
    queryset = DeliveryVersion.objects.filter(deliverable__project__in=visible_projects(user))
    if user.role == User.Role.CLIENT:
        queryset = queryset.exclude(status=DeliveryVersion.Status.DRAFT)
    return queryset.order_by('number', 'id')
