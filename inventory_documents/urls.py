from rest_framework.routers import DefaultRouter

from .views import InventoryDocumentViewSet

router = DefaultRouter()
router.register(r'', InventoryDocumentViewSet, basename='inventory-documents')

urlpatterns = router.urls
