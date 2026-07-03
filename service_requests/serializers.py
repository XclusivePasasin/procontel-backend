from rest_framework import serializers
from django.contrib.auth.models import User
from squad_api_app.models import Squad
from inventory_api_app.models import Product
from .models import (
    ServiceCatalog,
    ServiceRequestReport,
    ServiceReportItem,
    ServiceReportMaterial,
    ServiceReportChangeLog
)

class ServiceCatalogSerializer(serializers.ModelSerializer):
    class Meta:
        model = ServiceCatalog
        fields = ['id', 'code', 'name', 'description', 'is_active', 'created_at', 'updated_at']


class ServiceReportItemSerializer(serializers.ModelSerializer):
    service_id = serializers.ReadOnlyField(source='service.id')
    service_code = serializers.ReadOnlyField(source='service.code')
    service_name = serializers.ReadOnlyField(source='service.name')

    class Meta:
        model = ServiceReportItem
        fields = ['id', 'service_id', 'service_code', 'service_name']


class ServiceReportMaterialSerializer(serializers.ModelSerializer):
    product_id = serializers.ReadOnlyField(source='product.id')
    product_sku = serializers.ReadOnlyField(source='product.sku')
    product_name = serializers.ReadOnlyField(source='product.name')

    class Meta:
        model = ServiceReportMaterial
        fields = ['id', 'product_id', 'product_sku', 'product_name', 'serial_number', 'quantity', 'stock_movement']


class ServiceReportChangeLogSerializer(serializers.ModelSerializer):
    changed_by_username = serializers.ReadOnlyField(source='changed_by.username')

    class Meta:
        model = ServiceReportChangeLog
        fields = [
            'id', 'report', 'changed_by', 'changed_by_username',
            'field_name', 'old_value', 'new_value', 'change_type',
            'reason', 'created_at'
        ]


class ServiceRequestReportDetailSerializer(serializers.ModelSerializer):
    technician_username = serializers.ReadOnlyField(source='technician.username')
    squad_name = serializers.ReadOnlyField(source='squad.name')
    services = ServiceReportItemSerializer(many=True, read_only=True)
    materials = ServiceReportMaterialSerializer(many=True, read_only=True)
    change_logs = ServiceReportChangeLogSerializer(many=True, read_only=True)
    reviewed_by_username = serializers.ReadOnlyField(source='reviewed_by.username')
    approved_by_username = serializers.ReadOnlyField(source='approved_by.username')
    rejected_by_username = serializers.ReadOnlyField(source='rejected_by.username')

    class Meta:
        model = ServiceRequestReport
        fields = [
            'id', 'request_number', 'nd_identifier', 'date_msv',
            'technician', 'technician_username', 'squad', 'squad_name',
            'tv_additional_qty', 'comments', 'status',
            'reviewed_by', 'reviewed_by_username', 'reviewed_at',
            'approved_by', 'approved_by_username', 'approved_at',
            'rejected_by', 'rejected_by_username', 'rejected_at',
            'supervisor_comments', 'correction_reason',
            'services', 'materials', 'change_logs',
            'created_at', 'updated_at'
        ]


class NestedServiceInputSerializer(serializers.Serializer):
    service_id = serializers.IntegerField(required=True)


class NestedMaterialInputSerializer(serializers.Serializer):
    product_id = serializers.IntegerField(required=True)
    quantity = serializers.IntegerField(default=1, min_value=1)
    serial_number = serializers.CharField(required=False, allow_null=True, allow_blank=True)


class ServiceRequestReportCreateSerializer(serializers.Serializer):
    request_number = serializers.CharField(max_length=100, required=False, allow_blank=True)
    nd_identifier = serializers.CharField(max_length=100, required=False, allow_blank=True)
    date_msv = serializers.DateField(required=False, allow_null=True)
    tv_additional_qty = serializers.IntegerField(default=0, min_value=0)
    comments = serializers.CharField(required=False, allow_blank=True)
    services = NestedServiceInputSerializer(many=True, default=[])
    materials = NestedMaterialInputSerializer(many=True, default=[])
    is_draft = serializers.BooleanField(default=False)

    def validate_request_number(self, value):
        qs = ServiceRequestReport.objects.filter(request_number=value)
        if hasattr(self, 'instance') and self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError('A service report with this request number already exists.')
        return value


class ReportGeneralFieldsUpdateSerializer(serializers.Serializer):
    request_number = serializers.CharField(max_length=100, required=False)
    nd_identifier = serializers.CharField(max_length=100, required=False)
    date_msv = serializers.DateField(required=False)
    tv_additional_qty = serializers.IntegerField(min_value=0, required=False)
    comments = serializers.CharField(required=False, allow_blank=True)
    reason = serializers.CharField(required=True)


class ReportServicesUpdateSerializer(serializers.Serializer):
    services = NestedServiceInputSerializer(many=True, required=True)
    reason = serializers.CharField(required=True)


class ReportMaterialAddSerializer(serializers.Serializer):
    product_id = serializers.IntegerField(required=True)
    quantity = serializers.IntegerField(default=1, min_value=1)
    serial_number = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    reason = serializers.CharField(required=True)


class ReportMaterialUpdateSerializer(serializers.Serializer):
    product_id = serializers.IntegerField(required=False)
    quantity = serializers.IntegerField(min_value=1, required=False)
    serial_number = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    reason = serializers.CharField(required=True)


class ReportApproveSerializer(serializers.Serializer):
    comments = serializers.CharField(required=False, allow_blank=True, allow_null=True)


class ReportRejectOrCorrectionSerializer(serializers.Serializer):
    reason = serializers.CharField(required=True)
