from django.contrib import admin

from .models import InventoryLot, Product, StockBalance, StockMovement, Warehouse


@admin.register(Warehouse)
class WarehouseAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'warehouse_type', 'is_active', 'squad', 'user', 'created_at')
    list_filter = ('warehouse_type', 'is_active')
    search_fields = ('code', 'name', 'user__username', 'squad__name')


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ('sku', 'name', 'product_type', 'tracking_type', 'is_active')
    list_filter = ('product_type', 'tracking_type', 'is_active')
    search_fields = ('sku', 'name')


@admin.register(InventoryLot)
class InventoryLotAdmin(admin.ModelAdmin):
    list_display = ('product', 'warehouse', 'lot_code', 'serial_number', 'quantity', 'supply_date')
    list_filter = ('supply_date',)
    search_fields = ('lot_code', 'serial_number', 'mac_1', 'mac_2')


@admin.register(StockBalance)
class StockBalanceAdmin(admin.ModelAdmin):
    list_display = ('warehouse', 'product', 'inventory_lot', 'quantity_available', 'updated_at')
    search_fields = ('warehouse__code', 'product__sku', 'inventory_lot__lot_code', 'inventory_lot__serial_number')


@admin.register(StockMovement)
class StockMovementAdmin(admin.ModelAdmin):
    list_display = ('movement_type', 'product', 'source_warehouse', 'destination_warehouse', 'quantity', 'created_at')
    list_filter = ('movement_type', 'created_at')
    search_fields = ('reference', 'product__sku')
