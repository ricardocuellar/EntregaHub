from rest_framework.routers import SimpleRouter

from projects.views import AccountViewSet, OrganizationViewSet


router = SimpleRouter()
router.register('clients', OrganizationViewSet, basename='client')
router.register('users', AccountViewSet, basename='user')

urlpatterns = router.urls
