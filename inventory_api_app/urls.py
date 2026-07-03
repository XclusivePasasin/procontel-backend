from django.urls import path
from rest_framework import routers

from .views import (
    InventoryViewSet,
    ProductViewSet,
    SerializedUnitViewSet,
    StockMovementViewSet,
    StockViewSet,
    InventoryImportViewSet,
    InventoryOutputInvoiceViewSet,
    InventoryReturnViewSet,
    InventoryTransferViewSet,
    WarehouseViewSet,
)

router = routers.DefaultRouter()
router.register(r'items', ProductViewSet, basename='inventory-items')
router.register(r'products', ProductViewSet, basename='inventory-products')
router.register(r'warehouses', WarehouseViewSet, basename='inventory-warehouses')
router.register(r'stock', StockViewSet, basename='inventory-stock')
router.register(r'serialized-units', SerializedUnitViewSet, basename='inventory-serialized-units')
router.register(r'movements', StockMovementViewSet, basename='inventory-movements')
router.register(r'imports', InventoryImportViewSet, basename='inventory-imports')
router.register(r'output-invoices', InventoryOutputInvoiceViewSet, basename='inventory-output-invoices')
router.register(r'returns', InventoryReturnViewSet, basename='inventory-returns-requests')
router.register(r'transfers', InventoryTransferViewSet, basename='inventory-transfers-requests')

urlpatterns = [
    path('entries/central/', InventoryViewSet.as_view({'post': 'create_central_entry'}), name='inventory-entry-central'),
    path('stock/central/', InventoryViewSet.as_view({'get': 'stock_central'}), name='inventory-stock-central'),
    path('users/<int:pk>/stock/', InventoryViewSet.as_view({'get': 'technician_stock'}), name='inventory-technician-stock'),
    path('assign/', InventoryViewSet.as_view({'post': 'assign_products'}), name='inventory-assign'),
    path('transfer/', InventoryViewSet.as_view({'post': 'transfer_products'}), name='inventory-transfer'),
    path('returns-direct/', InventoryViewSet.as_view({'post': 'return_products'}), name='inventory-returns-direct'),
    path('consume/', InventoryViewSet.as_view({'post': 'consume_products'}), name='inventory-consume'),
    path('alerts/rotation/', InventoryViewSet.as_view({'get': 'rotation_alerts'}), name='inventory-rotation-alerts'),
    path('mb51/', InventoryViewSet.as_view({'get': 'mb51_report'}), name='inventory-mb51'),
    path('mb51/export/', InventoryViewSet.as_view({'get': 'mb51_export'}), name='inventory-mb51-export'),
]

urlpatterns += router.urls
