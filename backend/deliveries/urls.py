from django.urls import path

from deliveries.views import DeliverableDetailView, ProjectDeliverablesView


urlpatterns = [
    path('projects/<uuid:project_id>/deliverables/', ProjectDeliverablesView.as_view(),
         name='project-deliverables'),
    path('deliverables/<uuid:pk>/', DeliverableDetailView.as_view(), name='deliverable-detail'),
]
