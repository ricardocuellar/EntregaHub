from django.http import FileResponse, Http404
from django.utils.decorators import method_decorator
from django.views.decorators.cache import cache_control, never_cache
from django.db.models import Exists, OuterRef
from rest_framework.generics import ListCreateAPIView, RetrieveAPIView, get_object_or_404
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from accounts.models import User
from deliveries.models import Deliverable, DeliveryVersion
from deliveries.permissions import DeliverableAccess
from deliveries.serializers import DeliverableSerializer, DeliveryVersionSerializer
from deliveries.services import create_version
from projects.permissions import visible_projects


class DeliverablePagination(PageNumberPagination):
    page_size = 20


def visible_deliverables(user):
    queryset = Deliverable.objects.filter(project__in=visible_projects(user))
    if user.role == User.Role.CLIENT:
        queryset = queryset.filter(Exists(
            DeliveryVersion.objects.filter(deliverable_id=OuterRef('pk')).exclude(
                status=DeliveryVersion.Status.DRAFT,
            ),
        ))
    return queryset.order_by('created_at', 'id')


def visible_versions(user):
    queryset = DeliveryVersion.objects.filter(deliverable__project__in=visible_projects(user))
    if user.role == User.Role.CLIENT:
        queryset = queryset.exclude(status=DeliveryVersion.Status.DRAFT)
    return queryset.select_related('author').order_by('number', 'id')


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


@method_decorator(never_cache, name='dispatch')
class DeliverableVersionsView(ListCreateAPIView):
    permission_classes = [DeliverableAccess]
    serializer_class = DeliveryVersionSerializer
    pagination_class = DeliverablePagination
    parser_classes = [MultiPartParser]
    http_method_names = ['get', 'post', 'head', 'options']

    def get_queryset(self):
        deliverable = get_object_or_404(visible_deliverables(self.request.user), pk=self.kwargs['pk'])
        return visible_versions(self.request.user).filter(deliverable=deliverable)

    def create(self, request, *args, **kwargs):
        deliverable = get_object_or_404(visible_deliverables(request.user), pk=kwargs['pk'])
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = create_version(deliverable=deliverable, user=request.user,
                              upload=serializer.validated_data['pdf'])
        return Response(data, status=201)


@method_decorator(never_cache, name='dispatch')
class VersionDetailView(RetrieveAPIView):
    permission_classes = [DeliverableAccess]
    serializer_class = DeliveryVersionSerializer
    http_method_names = ['get', 'head', 'options']

    def get_queryset(self):
        return visible_versions(self.request.user)


@method_decorator(cache_control(private=True, no_store=True), name='dispatch')
class VersionDownloadView(RetrieveAPIView):
    permission_classes = [DeliverableAccess]
    serializer_class = DeliveryVersionSerializer
    http_method_names = ['get', 'head', 'options']

    def get_queryset(self):
        return visible_versions(self.request.user)

    def get(self, request, *args, **kwargs):
        try:
            version = self.get_object()
            pdf = version.pdf.open('rb')
        except (Http404, OSError, ValueError):
            raise Http404('Archivo no disponible.') from None
        response = FileResponse(
            pdf, as_attachment=True, content_type='application/pdf',
            filename=f'version-{version.pk}.pdf',
        )
        response['X-Content-Type-Options'] = 'nosniff'
        return response
