from rest_framework import serializers

from inventory_api_app.models import Product

from .models import InventoryDocument, InventoryDocumentLine


class InventoryDocumentLineSerializer(serializers.ModelSerializer):
    class Meta:
        model = InventoryDocumentLine
        fields = [
            'id', 'product', 'inventory_lot', 'quantity', 'processed_quantity',
            'lot_code', 'serial_number', 'mac_1', 'mac_2', 'supply_date',
            'notes', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'processed_quantity', 'created_at', 'updated_at']


class InventoryDocumentSerializer(serializers.ModelSerializer):
    lines = InventoryDocumentLineSerializer(many=True, read_only=True)

    class Meta:
        model = InventoryDocument
        fields = [
            'id', 'document_number', 'document_type', 'status', 'return_type',
            'origin_warehouse', 'destination_warehouse', 'technician', 'squad',
            'external_reference', 'invoice_number', 'supplier_name', 'requested_by',
            'approved_by', 'rejected_by', 'approved_at', 'rejected_at',
            'rejection_reason', 'notes', 'created_at', 'updated_at', 'lines',
        ]
        read_only_fields = [
            'id', 'document_number', 'requested_by', 'approved_by', 'rejected_by',
            'approved_at', 'rejected_at', 'rejection_reason', 'created_at', 'updated_at',
        ]


class InventoryDocumentCreateLineSerializer(serializers.Serializer):
    product_id = serializers.IntegerField()
    inventory_lot_id = serializers.IntegerField(required=False, allow_null=True)
    quantity = serializers.IntegerField(min_value=1)
    lot_code = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    serial_number = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    mac_1 = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    mac_2 = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    supply_date = serializers.DateField(required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True)

    def validate(self, attrs):
        try:
            product = Product.objects.get(pk=attrs['product_id'])
        except Product.DoesNotExist as exc:
            raise serializers.ValidationError('Invalid product_id.') from exc
        tracking = product.tracking_type
        if tracking == Product.TRACKING_SERIAL:
            if attrs['quantity'] != 1:
                raise serializers.ValidationError('SERIAL products must use quantity = 1.')
            if not attrs.get('serial_number') and not attrs.get('inventory_lot_id'):
                raise serializers.ValidationError('SERIAL products require serial_number or inventory_lot_id.')
        if tracking == Product.TRACKING_LOT:
            if not attrs.get('lot_code') and not attrs.get('inventory_lot_id'):
                raise serializers.ValidationError('LOT products require lot_code or inventory_lot_id.')
        return attrs


class EntryDocumentCreateSerializer(serializers.Serializer):
    invoice_number = serializers.CharField()
    external_reference = serializers.CharField(required=False, allow_blank=True)
    supplier_name = serializers.CharField(required=False, allow_blank=True)
    destination_warehouse_id = serializers.IntegerField()
    notes = serializers.CharField(required=False, allow_blank=True)
    lines = InventoryDocumentCreateLineSerializer(many=True)


class AssignmentDocumentCreateSerializer(serializers.Serializer):
    technician_id = serializers.IntegerField()
    origin_warehouse_id = serializers.IntegerField(required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True)
    lines = InventoryDocumentCreateLineSerializer(many=True)


class ReturnDocumentCreateSerializer(serializers.Serializer):
    technician_id = serializers.IntegerField()
    destination_warehouse_id = serializers.IntegerField(required=False, allow_null=True)
    return_type = serializers.ChoiceField(choices=InventoryDocument.RETURN_TYPE_CHOICES)
    notes = serializers.CharField(required=False, allow_blank=True)
    lines = InventoryDocumentCreateLineSerializer(many=True)


class RejectDocumentSerializer(serializers.Serializer):
    reason = serializers.CharField()


class CancelDocumentSerializer(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True)
