from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework import mixins, viewsets
from rest_framework.pagination import PageNumberPagination

from accounts.models import User
from projects.models import Organization
from projects.permissions import IsAgencyAdmin
from projects.serializers import AccountSerializer, OrganizationSerializer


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
