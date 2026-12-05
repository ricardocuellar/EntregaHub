from rest_framework.routers import SimpleRouter

from projects.views import AccountViewSet, OrganizationViewSet, ProjectViewSet


router = SimpleRouter(use_regex_path=False)
router.register('clients', OrganizationViewSet, basename='client')
router.register('users', AccountViewSet, basename='user')
router.register('projects', ProjectViewSet, basename='project')

urlpatterns = router.urls
