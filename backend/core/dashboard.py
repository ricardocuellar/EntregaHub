from django.db.models import CharField, Count, F, Value
from django.db.models.functions import Coalesce, NullIf
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework import serializers
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from deliveries.models import Decision, DeliveryVersion
from deliveries.queries import visible_comments, visible_deliverables, visible_versions
from projects.permissions import ProjectAccess, visible_projects


class ActivitySerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=['version', 'comment', 'submission', 'decision'])
    id = serializers.UUIDField()
    version = serializers.UUIDField()
    deliverable = serializers.UUIDField()
    actor = serializers.UUIDField()
    actor_name = serializers.CharField()
    created_at = serializers.DateTimeField()


class ActivityPagination(PageNumberPagination):
    page_size = 20


def activity_for(user):
    fields = ['kind', 'id', 'version', 'deliverable', 'actor', 'actor_name', 'created_at']
    actor = {
        'actor': F('author_id'),
        'actor_name': Coalesce(NullIf('author__first_name', Value('')), 'author__username'),
    }
    versions = visible_versions(user).order_by().annotate(
        kind=Value('version', output_field=CharField()), version=F('id'), **actor,
    ).values(*fields)
    comments = visible_comments(user).order_by().annotate(
        kind=Value('comment', output_field=CharField()),
        deliverable=F('version__deliverable_id'), **actor,
    ).values(*fields)
    # UNION ALL retains records even when UUIDs coincide across the two tables.
    # Pagination and count run on the filtered union, without loading all activity.
    submissions = visible_versions(user).filter(
        submitted_at__isnull=False, submitted_by__isnull=False,
    ).order_by().values(
        'id', 'deliverable', kind=Value('submission', output_field=CharField()),
        version=F('id'), actor=F('submitted_by_id'),
        actor_name=Coalesce(NullIf('submitted_by__first_name', Value('')), 'submitted_by__username'),
        event_time=F('submitted_at'),
    ).values_list('kind', 'id', 'version', 'deliverable', 'actor', 'actor_name', 'event_time')
    decisions = Decision.objects.filter(version__in=visible_versions(user)).order_by().values(
        'id', 'version', 'created_at', kind=Value('decision', output_field=CharField()),
        deliverable=F('version__deliverable_id'),
        activity_actor=F('actor_id'),
        actor_name=Coalesce(NullIf('actor__first_name', Value('')), 'actor__username'),
    ).values_list('kind', 'id', 'version', 'deliverable', 'activity_actor', 'actor_name', 'created_at')
    return versions.union(comments, submissions, decisions, all=True).order_by('-created_at', 'kind', 'id')


@method_decorator(never_cache, name='dispatch')
class DashboardView(APIView):
    permission_classes = [ProjectAccess]
    http_method_names = ['get', 'head', 'options']

    def get(self, request):
        user = request.user
        counts = {status: 0 for status in DeliveryVersion.Status.values}
        counts.update({row['status']: row['count'] for row in
                       visible_versions(user).order_by().values('status').annotate(count=Count('pk'))})
        pagination = ActivityPagination()
        page = pagination.paginate_queryset(activity_for(user), request, view=self)
        activity = pagination.get_paginated_response(ActivitySerializer(page, many=True).data).data
        return Response({
            'projects_count': visible_projects(user).count(),
            'deliverables_count': visible_deliverables(user).count(),
            'versions_by_status': counts,
            'activity': activity,
        })
