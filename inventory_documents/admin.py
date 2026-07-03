from django.contrib import admin

from .models import InventoryDocument, InventoryDocumentLine


class InventoryDocumentLineInline(admin.TabularInline):
    model = InventoryDocumentLine
    extra = 0


@admin.register(InventoryDocument)
class InventoryDocumentAdmin(admin.ModelAdmin):
    list_display = ('document_number', 'document_type', 'status', 'origin_warehouse', 'destination_warehouse', 'technician', 'created_at')
    list_filter = ('document_type', 'status', 'return_type', 'created_at')
    search_fields = ('document_number', 'invoice_number', 'external_reference')
    inlines = [InventoryDocumentLineInline]


@admin.register(InventoryDocumentLine)
class InventoryDocumentLineAdmin(admin.ModelAdmin):
    list_display = ('inventory_document', 'product', 'quantity', 'processed_quantity', 'serial_number', 'lot_code')
    list_filter = ('product__tracking_type',)
    search_fields = ('inventory_document__document_number', 'serial_number', 'lot_code')
