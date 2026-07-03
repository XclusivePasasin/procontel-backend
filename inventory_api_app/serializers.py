from rest_framework import serializers
from django.utils import timezone

from .models import (
    InventoryLot,
    Product,
    StockBalance,
    StockMovement,
    Warehouse,
    ProductCategory,
    UnitOfMeasure,
    InventoryImportBatch,
    InventoryImportError,
    InventoryOutputInvoice,
    InventoryOutputInvoiceItem,
    InventoryOutputInvoiceLog,
    InventoryReturnRequest,
    InventoryReturnItem,
    InventoryTransferRequest,
    InventoryTransferItem,
)



class ProductCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = ProductCategory
        fields = ['id', 'code', 'name', 'description']


class UnitOfMeasureSerializer(serializers.ModelSerializer):
    class Meta:
        model = UnitOfMeasure
        fields = ['id', 'code', 'name', 'abbreviation']


class WarehouseSerializer(serializers.ModelSerializer):
    user_username = serializers.CharField(source='user.username', read_only=True)
    squad_name = serializers.CharField(source='squad.name', read_only=True)

    class Meta:
        model = Warehouse
        fields = [
            'id', 'code', 'name', 'warehouse_type', 'is_active',
            'user', 'user_username', 'squad', 'squad_name',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'user_username', 'squad_name']


class ProductSerializer(serializers.ModelSerializer):
    category_detail = ProductCategorySerializer(source='category', read_only=True)
    unit_of_measure_detail = UnitOfMeasureSerializer(source='unit_of_measure', read_only=True)

    class Meta:
        model = Product
        fields = [
            'id', 'sku', 'name', 'description', 'product_type', 'tracking_type',
            'category', 'category_detail', 'unit_of_measure', 'unit_of_measure_detail',
            'min_stock', 'max_stock', 'reorder_point', 'requires_expiration_date',
            'is_active', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'category_detail', 'unit_of_measure_detail']


class InventoryEntrySerializer(serializers.Serializer):
    product_id = serializers.IntegerField()
    quantity = serializers.IntegerField(min_value=1)
    supply_date = serializers.DateField()
    lot_code = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    serial_number = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    mac_1 = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    mac_2 = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    reference = serializers.CharField(required=False, allow_blank=True)


class AssignStockSerializer(serializers.Serializer):
    product_id = serializers.IntegerField()
    technician_user_id = serializers.IntegerField()
    quantity = serializers.IntegerField(min_value=1, required=False)
    serial_number = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    reference = serializers.CharField(required=False, allow_blank=True)

    def validate(self, attrs):
        quantity = attrs.get('quantity')
        serial_number = attrs.get('serial_number')
        if quantity is None and not serial_number:
            raise serializers.ValidationError({'quantity': 'Quantity is required for LOT/NONE products or serial_number for SERIAL products.'})
        return attrs


class TransferStockSerializer(serializers.Serializer):
    product_id = serializers.IntegerField()
    source_warehouse_id = serializers.IntegerField()
    destination_warehouse_id = serializers.IntegerField()
    quantity = serializers.IntegerField(min_value=1, required=False)
    serial_number = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    reference = serializers.CharField(required=False, allow_blank=True)

    def validate(self, attrs):
        quantity = attrs.get('quantity')
        serial_number = attrs.get('serial_number')
        if quantity is None and not serial_number:
            raise serializers.ValidationError({'quantity': 'Quantity is required for LOT/NONE products or serial_number for SERIAL products.'})
        return attrs


class ReturnStockSerializer(serializers.Serializer):
    product_id = serializers.IntegerField()
    technician_user_id = serializers.IntegerField()
    quantity = serializers.IntegerField(min_value=1, required=False)
    serial_number = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    reference = serializers.CharField(required=False, allow_blank=True)

    def validate(self, attrs):
        quantity = attrs.get('quantity')
        serial_number = attrs.get('serial_number')
        if quantity is None and not serial_number:
            raise serializers.ValidationError({'quantity': 'Quantity is required for LOT/NONE products or serial_number for SERIAL products.'})
        return attrs


class ConsumeStockSerializer(serializers.Serializer):
    product_id = serializers.IntegerField()
    warehouse_id = serializers.IntegerField()
    quantity = serializers.IntegerField(min_value=1, required=False)
    serial_number = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    reference = serializers.CharField(required=False, allow_blank=True)

    def validate(self, attrs):
        quantity = attrs.get('quantity')
        serial_number = attrs.get('serial_number')
        if quantity is None and not serial_number:
            raise serializers.ValidationError({'quantity': 'Quantity is required for LOT/NONE products or serial_number for SERIAL products.'})
        return attrs


class StockBalanceSerializer(serializers.ModelSerializer):
    product_sku = serializers.CharField(source='product.sku', read_only=True)
    product_name = serializers.CharField(source='product.name', read_only=True)
    warehouse_code = serializers.CharField(source='warehouse.code', read_only=True)
    lot_code = serializers.CharField(source='inventory_lot.lot_code', read_only=True)
    serial_number = serializers.CharField(source='inventory_lot.serial_number', read_only=True)
    supply_date = serializers.DateField(source='inventory_lot.supply_date', read_only=True)

    class Meta:
        model = StockBalance
        fields = [
            'id', 'warehouse_code', 'product_id', 'product_sku', 'product_name',
            'inventory_lot_id', 'lot_code', 'serial_number', 'supply_date',
            'quantity_available', 'updated_at',
        ]


class StockMovementSerializer(serializers.ModelSerializer):
    product_sku = serializers.CharField(source='product.sku', read_only=True)
    product_name = serializers.CharField(source='product.name', read_only=True)
    source_warehouse_code = serializers.CharField(source='source_warehouse.code', read_only=True)
    destination_warehouse_code = serializers.CharField(source='destination_warehouse.code', read_only=True)
    lot_code = serializers.CharField(source='inventory_lot.lot_code', read_only=True)
    serial_number = serializers.CharField(source='inventory_lot.serial_number', read_only=True)

    class Meta:
        model = StockMovement
        fields = [
            'id', 'movement_type', 'product_id', 'product_sku', 'product_name',
            'inventory_lot_id', 'lot_code', 'serial_number',
            'source_warehouse_id', 'source_warehouse_code',
            'destination_warehouse_id', 'destination_warehouse_code',
            'quantity', 'reference', 'notes', 'created_at',
        ]


class SerializedUnitSerializer(serializers.ModelSerializer):
    product_id = serializers.IntegerField(source='product.id', read_only=True)
    product_sku = serializers.CharField(source='product.sku', read_only=True)
    product_name = serializers.CharField(source='product.name', read_only=True)
    warehouse_id = serializers.IntegerField(source='warehouse.id', read_only=True)
    warehouse_code = serializers.CharField(source='warehouse.code', read_only=True)
    warehouse_name = serializers.CharField(source='warehouse.name', read_only=True)
    status = serializers.CharField(source='condition_status', read_only=True)

    class Meta:
        model = InventoryLot
        fields = [
            'id', 'product_id', 'product_sku', 'product_name',
            'warehouse_id', 'warehouse_code', 'warehouse_name',
            'serial_number', 'mac_1', 'mac_2', 'status',
            'supply_date', 'quantity', 'created_at', 'updated_at',
        ]


class RotationAlertSerializer(serializers.Serializer):
    product_id = serializers.IntegerField()
    product_sku = serializers.CharField()
    product_name = serializers.CharField()
    warehouse_id = serializers.IntegerField()
    warehouse_code = serializers.CharField()
    lot_code = serializers.CharField(allow_null=True)
    serial_number = serializers.CharField(allow_null=True)
    supply_date = serializers.DateField()
    days_in_inventory = serializers.IntegerField()
    quantity = serializers.IntegerField()


class InventoryImportErrorSerializer(serializers.ModelSerializer):
    class Meta:
        model = InventoryImportError
        fields = ['id', 'row_number', 'sheet_name', 'error_field', 'error_message', 'original_data']


class InventoryImportBatchSerializer(serializers.ModelSerializer):
    errors = InventoryImportErrorSerializer(many=True, read_only=True)
    user_username = serializers.CharField(source='user.username', read_only=True)

    class Meta:
        model = InventoryImportBatch
        fields = [
            'id', 'import_number', 'import_type', 'file_name', 'status',
            'total_rows', 'correct_rows', 'error_rows', 'user_username',
            'start_date', 'end_date', 'observations', 'errors'
        ]
        read_only_fields = ['id', 'start_date', 'end_date', 'errors', 'user_username']


class InventoryOutputInvoiceLogSerializer(serializers.ModelSerializer):
    changed_by_username = serializers.CharField(source='changed_by.username', read_only=True)

    class Meta:
        model = InventoryOutputInvoiceLog
        fields = ['id', 'action', 'old_value', 'new_value', 'reason', 'changed_by_username', 'created_at']


class InventoryOutputInvoiceItemSerializer(serializers.ModelSerializer):
    product_sku = serializers.CharField(source='product.sku', read_only=True)
    product_name = serializers.CharField(source='product.name', read_only=True)

    class Meta:
        model = InventoryOutputInvoiceItem
        fields = [
            'id', 'product', 'product_sku', 'product_name', 'serial_number',
            'mac_address_1', 'mac_address_2', 'quantity', 'comment', 'stock_movement_id'
        ]
        read_only_fields = ['id', 'stock_movement_id']


class InventoryOutputInvoiceSerializer(serializers.ModelSerializer):
    items = InventoryOutputInvoiceItemSerializer(many=True, read_only=True)
    logs = InventoryOutputInvoiceLogSerializer(many=True, read_only=True)
    source_warehouse_name = serializers.CharField(source='source_warehouse.name', read_only=True)
    technician_username = serializers.CharField(source='technician.username', read_only=True)
    squad_name = serializers.CharField(source='squad.name', read_only=True)
    delivered_by_username = serializers.CharField(source='delivered_by.username', read_only=True)
    authorized_by_username = serializers.CharField(source='authorized_by.username', read_only=True)
    created_by_username = serializers.CharField(source='created_by.username', read_only=True)

    class Meta:
        model = InventoryOutputInvoice
        fields = [
            'id', 'invoice_number', 'output_date', 'source_warehouse', 'source_warehouse_name',
            'destination_type', 'technician', 'technician_username', 'squad', 'squad_name',
            'delivered_by', 'delivered_by_username', 'authorized_by', 'authorized_by_username',
            'authorized_at', 'status', 'comments', 'created_by', 'created_by_username',
            'created_at', 'updated_at', 'items', 'logs'
        ]
        read_only_fields = [
            'id', 'invoice_number', 'delivered_by', 'authorized_by', 'authorized_at',
            'status', 'created_by', 'created_at', 'updated_at', 'items', 'logs'
        ]


class InventoryOutputInvoiceCreateSerializer(serializers.ModelSerializer):
    items = InventoryOutputInvoiceItemSerializer(many=True, required=False)
    output_date = serializers.DateField(default=timezone.now)

    class Meta:
        model = InventoryOutputInvoice
        fields = [
            'id', 'invoice_number', 'source_warehouse', 'destination_type',
            'technician', 'squad', 'comments', 'output_date', 'status', 'items'
        ]
        read_only_fields = ['id', 'invoice_number']

    def create(self, validated_data):
        request = self.context.get('request')
        created_by = request.user if request else None
        
        items_data = validated_data.pop('items', [])
        data = validated_data.copy()
        
        data['source_warehouse_id'] = data.pop('source_warehouse').id
        if 'technician' in data and data['technician']:
            data['technician_id'] = data.pop('technician').id
        if 'squad' in data and data['squad']:
            data['squad_id'] = data.pop('squad').id
            
        raw_items = []
        for it in items_data:
            item_dict = {
                'product_id': it['product'].id,
                'quantity': it.get('quantity', 1),
                'serial_number': it.get('serial_number'),
                'mac_address_1': it.get('mac_address_1'),
                'mac_address_2': it.get('mac_address_2'),
                'comment': it.get('comment', '')
            }
            raw_items.append(item_dict)
        data['items'] = raw_items
        
        from .services import InventoryOutputInvoiceService
        return InventoryOutputInvoiceService.create_invoice(data, created_by)


class InventoryReturnItemSerializer(serializers.ModelSerializer):
    product_sku = serializers.CharField(source='product.sku', read_only=True)
    product_name = serializers.CharField(source='product.name', read_only=True)

    class Meta:
        model = InventoryReturnItem
        fields = [
            'id', 'product', 'product_sku', 'product_name', 'output_invoice_item',
            'serial_number', 'mac_address_1', 'mac_address_2', 'quantity', 'condition',
            'comment', 'stock_movement_id'
        ]
        read_only_fields = ['id', 'stock_movement_id']


class InventoryReturnRequestSerializer(serializers.ModelSerializer):
    items = InventoryReturnItemSerializer(many=True, read_only=True)
    technician_username = serializers.CharField(source='technician.username', read_only=True)
    squad_name = serializers.CharField(source='squad.name', read_only=True)
    returned_by_username = serializers.CharField(source='returned_by.username', read_only=True)
    received_by_username = serializers.CharField(source='received_by.username', read_only=True)
    approved_by_username = serializers.CharField(source='approved_by.username', read_only=True)
    source_warehouse_name = serializers.CharField(source='source_warehouse.name', read_only=True)
    destination_warehouse_name = serializers.CharField(source='destination_warehouse.name', read_only=True)

    class Meta:
        model = InventoryReturnRequest
        fields = [
            'id', 'return_number', 'output_invoice', 'technician', 'technician_username',
            'squad', 'squad_name', 'source_warehouse', 'source_warehouse_name',
            'destination_warehouse', 'destination_warehouse_name', 'returned_by',
            'returned_by_username', 'received_by', 'received_by_username', 'approved_by',
            'approved_by_username', 'return_date', 'received_at', 'approved_at',
            'status', 'reason', 'comments', 'created_at', 'updated_at', 'items'
        ]
        read_only_fields = [
            'id', 'return_number', 'technician', 'squad', 'source_warehouse',
            'destination_warehouse', 'returned_by', 'received_by', 'received_at',
            'approved_by', 'approved_at', 'status', 'created_at', 'updated_at', 'items'
        ]


class InventoryReturnRequestCreateSerializer(serializers.ModelSerializer):
    items = InventoryReturnItemSerializer(many=True, required=False)
    
    class Meta:
        model = InventoryReturnRequest
        fields = [
            'id', 'return_number', 'output_invoice', 'comments', 'reason', 'items'
        ]
        read_only_fields = ['id', 'return_number']

    def create(self, validated_data):
        request = self.context.get('request')
        technician = request.user if request else None
        if not technician:
            raise serializers.ValidationError("User must be authenticated.")
            
        items_data = validated_data.pop('items', [])
        invoice = validated_data.get('output_invoice')
        
        from .services import InventoryReturnService
        # Create return request
        ret_req = InventoryReturnService.create_return_from_invoice(
            invoice_id=invoice.id,
            technician=technician,
            data=validated_data
        )
        
        # Add items
        for it in items_data:
            InventoryReturnService.add_return_item(
                return_request=ret_req,
                product=it['product'],
                output_invoice_item=it.get('output_invoice_item'),
                quantity=it.get('quantity', 1),
                serial_number=it.get('serial_number'),
                mac_address_1=it.get('mac_address_1'),
                mac_address_2=it.get('mac_address_2'),
                condition=it.get('condition', InventoryReturnItem.COND_GOOD),
                comment=it.get('comment', '')
            )
            
        return ret_req


class InventoryTransferItemSerializer(serializers.ModelSerializer):
    product_sku = serializers.CharField(source='product.sku', read_only=True)
    product_name = serializers.CharField(source='product.name', read_only=True)

    class Meta:
        model = InventoryTransferItem
        fields = [
            'id', 'product', 'product_sku', 'product_name', 'serial_number',
            'mac_address_1', 'mac_address_2', 'quantity', 'comment',
            'stock_movement_out_id', 'stock_movement_in_id'
        ]
        read_only_fields = ['id', 'stock_movement_out_id', 'stock_movement_in_id']


class InventoryTransferRequestSerializer(serializers.ModelSerializer):
    items = InventoryTransferItemSerializer(many=True, read_only=True)
    source_technician_username = serializers.CharField(source='source_technician.username', read_only=True)
    source_squad_name = serializers.CharField(source='source_squad.name', read_only=True)
    source_warehouse_name = serializers.CharField(source='source_warehouse.name', read_only=True)
    destination_technician_username = serializers.CharField(source='destination_technician.username', read_only=True)
    destination_squad_name = serializers.CharField(source='destination_squad.name', read_only=True)
    destination_warehouse_name = serializers.CharField(source='destination_warehouse.name', read_only=True)
    requested_by_username = serializers.CharField(source='requested_by.username', read_only=True)
    delivered_by_username = serializers.CharField(source='delivered_by.username', read_only=True)
    received_by_username = serializers.CharField(source='received_by.username', read_only=True)
    approved_by_username = serializers.CharField(source='approved_by.username', read_only=True)

    class Meta:
        model = InventoryTransferRequest
        fields = [
            'id', 'transfer_number', 'source_type', 'source_technician', 'source_technician_username',
            'source_squad', 'source_squad_name', 'source_warehouse', 'source_warehouse_name',
            'destination_type', 'destination_technician', 'destination_technician_username',
            'destination_squad', 'destination_squad_name', 'destination_warehouse', 'destination_warehouse_name',
            'requested_by', 'requested_by_username', 'delivered_by', 'delivered_by_username',
            'received_by', 'received_by_username', 'approved_by', 'approved_by_username',
            'transfer_date', 'received_at', 'approved_at', 'status', 'reason', 'comments',
            'created_at', 'updated_at', 'items'
        ]
        read_only_fields = [
            'id', 'transfer_number', 'source_warehouse', 'destination_warehouse',
            'requested_by', 'delivered_by', 'received_by', 'approved_by', 'received_at',
            'approved_at', 'status', 'created_at', 'updated_at', 'items'
        ]


class InventoryTransferRequestCreateSerializer(serializers.ModelSerializer):
    items = InventoryTransferItemSerializer(many=True, required=False)
    
    class Meta:
        model = InventoryTransferRequest
        fields = [
            'id', 'transfer_number', 'source_type', 'source_technician', 'source_squad',
            'destination_type', 'destination_technician', 'destination_squad',
            'comments', 'reason', 'items'
        ]
        read_only_fields = ['id', 'transfer_number']

    def create(self, validated_data):
        request = self.context.get('request')
        requested_by = request.user if request else None
        if not requested_by:
            raise serializers.ValidationError("User must be authenticated.")
            
        items_data = validated_data.pop('items', [])
        
        # Flatten data for create_transfer service method
        data = validated_data.copy()
        if 'source_technician' in data and data['source_technician']:
            data['source_technician_id'] = data['source_technician'].id
        if 'source_squad' in data and data['source_squad']:
            data['source_squad_id'] = data['source_squad'].id
        if 'destination_technician' in data and data['destination_technician']:
            data['destination_technician_id'] = data['destination_technician'].id
        if 'destination_squad' in data and data['destination_squad']:
            data['destination_squad_id'] = data['destination_squad'].id
            
        from .services import InventoryTransferService
        # Create transfer request
        trans_req = InventoryTransferService.create_transfer(
            data=data,
            requested_by=requested_by
        )
        
        # Add items
        for it in items_data:
            InventoryTransferService.add_transfer_item(
                transfer_request=trans_req,
                product=it['product'],
                quantity=it.get('quantity', 1),
                serial_number=it.get('serial_number'),
                mac_address_1=it.get('mac_address_1'),
                mac_address_2=it.get('mac_address_2'),
                comment=it.get('comment', '')
            )
            
        return trans_req
