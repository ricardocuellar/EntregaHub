from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework import mixins, viewsets
from rest_framework.pagination import PageNumberPagination

from accounts.models import User
from projects.models import Organization
from projects.permissions import IsAgencyAdmin, ProjectAccess, visible_projects
from projects.serializers import AccountSerializer, OrganizationSerializer, ProjectSerializer


class AdminPagination(PageNumberPagination):
    page_size = 20


@method_decorator(never_cache, name='dispatch')
class AdminViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin,
                   mixins.CreateModelMixin, mixins.UpdateModelMixin,
                   viewsets.GenericViewSet):
    permission_classes = [IsAgencyAdmin]
    pagination_class = AdminPagination
    http_method_names = ['get', 'post', 'patch', 'head', 'options']


class OrganizationViewSet(AdminViewSet):
    queryset = Organization.objects.order_by('id')
    serializer_class = OrganizationSerializer


class AccountViewSet(AdminViewSet):
    queryset = User.objects.select_related('organization').order_by('id')
    serializer_class = AccountSerializer


class ProjectViewSet(AdminViewSet):
    permission_classes = [ProjectAccess]
    serializer_class = ProjectSerializer

    def get_queryset(self):
        return visible_projects(self.request.user).select_related('organization').order_by('id')
