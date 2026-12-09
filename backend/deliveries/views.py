from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework.generics import ListCreateAPIView, RetrieveAPIView, get_object_or_404
from rest_framework.pagination import PageNumberPagination

from accounts.models import User
from deliveries.models import Deliverable
from deliveries.permissions import DeliverableAccess
from deliveries.serializers import DeliverableSerializer
from projects.permissions import visible_projects


class DeliverablePagination(PageNumberPagination):
    page_size = 20


def visible_deliverables(user):
    queryset = Deliverable.objects.filter(project__in=visible_projects(user))
    # Todavía no hay versiones: ningún entregable es visible para el cliente.
    if user.role == User.Role.CLIENT:
        return queryset.none()
    return queryset.order_by('created_at', 'id')


@method_decorator(never_cache, name='dispatch')
class ProjectDeliverablesView(ListCreateAPIView):
    permission_classes = [DeliverableAccess]
    serializer_class = DeliverableSerializer
    pagination_class = DeliverablePagination
    http_method_names = ['get', 'post', 'head', 'options']

    def get_project(self):
        return get_object_or_404(visible_projects(self.request.user), pk=self.kwargs['project_id'])

    def get_queryset(self):
        return visible_deliverables(self.request.user).filter(project=self.get_project())

    def create(self, request, *args, **kwargs):
        self.project = self.get_project()
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        serializer.save(project=self.project, created_by=self.request.user)


@method_decorator(never_cache, name='dispatch')
class DeliverableDetailView(RetrieveAPIView):
    permission_classes = [DeliverableAccess]
    serializer_class = DeliverableSerializer
    http_method_names = ['get', 'head', 'options']

    def get_queryset(self):
        return visible_deliverables(self.request.user)
