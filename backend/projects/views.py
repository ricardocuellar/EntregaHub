from django.db import transaction
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.generics import get_object_or_404
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response

from accounts.models import User
from projects.models import Membership, Organization
from projects.permissions import IsAgencyAdmin, ProjectAccess, visible_projects
from projects.serializers import (
    AccountSerializer, MembershipSerializer, OrganizationSerializer,
    ParticipantAssignmentSerializer, ProjectSerializer,
)


class AdminPagination(PageNumberPagination):
    page_size = 20


@method_decorator(never_cache, name='dispatch')
class AdminViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin,
                   mixins.CreateModelMixin, mixins.UpdateModelMixin,
                   viewsets.GenericViewSet):
    lookup_value_converter = 'uuid'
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
    http_method_names = ['get', 'post', 'patch', 'delete', 'head', 'options']

    def get_queryset(self):
        return visible_projects(self.request.user).select_related('organization').order_by('id')

    @action(detail=True, methods=['get', 'post'], permission_classes=[IsAgencyAdmin])
    def participants(self, request, pk=None):
        if request.method in ('GET', 'HEAD'):
            project = self.get_object()
            memberships = Membership.objects.filter(project=project).select_related('user').order_by('id')
            page = self.paginate_queryset(memberships)
            return self.get_paginated_response(MembershipSerializer(page, many=True).data)

        with transaction.atomic():
            project = get_object_or_404(
                self.get_queryset().select_for_update(of=('self',)), pk=pk,
            )
            assignment = ParticipantAssignmentSerializer(data=request.data)
            assignment.is_valid(raise_exception=True)
            user = User.objects.select_for_update().filter(pk=assignment.validated_data['user']).first()
            if user is None:
                raise serializers.ValidationError({'user': 'La cuenta no existe.'})
            if not user.is_active or user.role not in (User.Role.COLLABORATOR, User.Role.CLIENT):
                raise serializers.ValidationError({'user': 'Selecciona una cuenta activa de colaborador o cliente.'})
            if user.role == User.Role.CLIENT and user.organization_id != project.organization_id:
                raise serializers.ValidationError({'user': 'El cliente debe pertenecer a la organización del proyecto.'})
            if Membership.objects.filter(project=project, user=user).exists():
                raise serializers.ValidationError({'user': 'La cuenta ya participa en este proyecto.'})
            membership = Membership.objects.create(project=project, user=user)
            return Response(MembershipSerializer(membership).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['delete'], permission_classes=[IsAgencyAdmin],
            url_path='participants/<uuid:user_id>')
    def revoke_participant(self, request, pk=None, user_id=None):
        with transaction.atomic():
            project = get_object_or_404(
                self.get_queryset().select_for_update(of=('self',)), pk=pk,
            )
            assignment = ParticipantAssignmentSerializer(data={'user': user_id})
            assignment.is_valid(raise_exception=True)
            user = get_object_or_404(User.objects.select_for_update(), pk=assignment.validated_data['user'])
            membership = get_object_or_404(Membership, project=project, user=user)
            membership.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
