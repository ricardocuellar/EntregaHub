from django.http import FileResponse, Http404
from django.utils.decorators import method_decorator
from django.views.decorators.cache import cache_control, never_cache
from rest_framework.generics import ListCreateAPIView, RetrieveAPIView, get_object_or_404
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from deliveries.permissions import CommentAccess, CommentSessionAuthentication, DecisionAccess, DeliverableAccess
from deliveries.queries import visible_comments, visible_deliverables, visible_versions
from deliveries.serializers import CommentSerializer, DeliverableSerializer, DeliveryVersionSerializer
from deliveries.services import create_comment, create_version, ensure_commentable
from projects.permissions import visible_projects


class DeliverablePagination(PageNumberPagination):
    page_size = 20


@method_decorator(never_cache, name='dispatch')
class VersionCommentsView(ListCreateAPIView):
    authentication_classes = [CommentSessionAuthentication]
    permission_classes = [CommentAccess]
    serializer_class = CommentSerializer
    pagination_class = DeliverablePagination
    http_method_names = ['get', 'post', 'head', 'options']

    def get_version(self):
        return get_object_or_404(
            visible_versions(self.request.user).select_related('deliverable'), pk=self.kwargs['pk'],
        )

    def get_queryset(self):
        comments = visible_comments(self.request.user).filter(version=self.get_version())
        return comments.select_related('author').order_by('created_at', 'id')

    def create(self, request, *args, **kwargs):
        version = self.get_version()
        # Resolve hidden/closed objects before parsing even malformed JSON.
        # The service repeats this check after acquiring the write locks.
        ensure_commentable(version)
        data = create_comment(version=version, user=request.user, data=request.data)
        return Response(data, status=201)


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
        return visible_versions(self.request.user).select_related('author', 'decision__actor').filter(deliverable=deliverable)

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
        return visible_versions(self.request.user).select_related('author', 'decision__actor')


@method_decorator(cache_control(private=True, no_store=True), name='dispatch')
class VersionDownloadView(RetrieveAPIView):
    permission_classes = [DeliverableAccess]
    serializer_class = DeliveryVersionSerializer
    http_method_names = ['get', 'head', 'options']

    def get_queryset(self):
        return visible_versions(self.request.user).select_related('author')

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


@method_decorator(never_cache, name='dispatch')
class SubmitReviewView(RetrieveAPIView):
    permission_classes = [DeliverableAccess]
    authentication_classes = [CommentSessionAuthentication]
    http_method_names = ['post', 'options']

    def post(self, request, *args, **kwargs):
        from rest_framework.exceptions import ValidationError
        from deliveries.services import submit_review
        version = get_object_or_404(
            visible_versions(request.user).select_related('deliverable'), pk=kwargs['pk'],
        )
        if request.META.get('CONTENT_LENGTH', '0') not in ('', '0'):
            raise ValidationError('El cuerpo debe estar vacío.')
        return Response(submit_review(version=version, user=request.user))


@method_decorator(never_cache, name='dispatch')
class VersionDecisionsView(RetrieveAPIView):
    permission_classes = [DecisionAccess]
    authentication_classes = [CommentSessionAuthentication]
    http_method_names = ['post', 'options']

    def post(self, request, *args, **kwargs):
        from deliveries.services import create_decision
        version = get_object_or_404(
            visible_versions(request.user).select_related('deliverable'), pk=kwargs['pk'],
        )
        data, status = create_decision(version=version, user=request.user, data=request.data)
        return Response(data, status=status)
