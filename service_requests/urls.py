from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import ServiceCatalogViewSet, ServiceRequestReportViewSet, ServiceReportMaterialViewSet

router = DefaultRouter()
router.register('service-catalog', ServiceCatalogViewSet, basename='service-catalog')
router.register('service-requests', ServiceRequestReportViewSet, basename='service-requests')
router.register('service-materials', ServiceReportMaterialViewSet, basename='service-materials')

urlpatterns = [
    path('', include(router.urls)),
]
