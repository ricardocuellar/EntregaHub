from django.urls import include, path
from accounts.views import CsrfView, LoginView, LogoutView, MeView
from core.views import health
from core.dashboard import DashboardView
urlpatterns = [
    path('api/health/', health),
    path('api/dashboard/', DashboardView.as_view(), name='dashboard'),
    path('api/auth/csrf/', CsrfView.as_view()),
    path('api/auth/login/', LoginView.as_view()),
    path('api/auth/me/', MeView.as_view()),
    path('api/auth/logout/', LogoutView.as_view()),
    path('api/', include('projects.urls')),
    path('api/', include('deliveries.urls')),
]
