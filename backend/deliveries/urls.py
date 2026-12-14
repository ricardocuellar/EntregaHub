from django.urls import path

from deliveries.views import (
    DeliverableDetailView, DeliverableVersionsView, ProjectDeliverablesView, VersionDetailView,
    VersionDecisionsView, VersionCommentsView, VersionDownloadView, SubmitReviewView,
)


urlpatterns = [
    path('versions/<uuid:pk>/decisions/', VersionDecisionsView.as_view(), name='version-decisions'),
    path('versions/<uuid:pk>/submit-review/', SubmitReviewView.as_view(), name='version-submit-review'),
    path('projects/<uuid:project_id>/deliverables/', ProjectDeliverablesView.as_view(),
         name='project-deliverables'),
    path('deliverables/<uuid:pk>/', DeliverableDetailView.as_view(), name='deliverable-detail'),
    path('deliverables/<uuid:pk>/versions/', DeliverableVersionsView.as_view(), name='deliverable-versions'),
    path('versions/<uuid:pk>/', VersionDetailView.as_view(), name='version-detail'),
    path('versions/<uuid:pk>/download/', VersionDownloadView.as_view(), name='version-download'),
    path('versions/<uuid:pk>/comments/', VersionCommentsView.as_view(), name='version-comments'),
]
