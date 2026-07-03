from django.db import models
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError

class ServiceCatalog(models.Model):
    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'service_catalog'
        ordering = ['name']

    def __str__(self):
        return f'{self.code} - {self.name}'


class ServiceRequestReport(models.Model):
    STATUS_DRAFT = 'DRAFT'
    STATUS_COMPLETED = 'COMPLETED'
    STATUS_AUTHORIZED = 'AUTHORIZED'
    STATUS_REJECTED = 'REJECTED'
    STATUS_RETURNED_FOR_CORRECTION = 'RETURNED_FOR_CORRECTION'

    # Backward-compatible aliases for older code paths.
    STATUS_PENDING_REVIEW = STATUS_COMPLETED
    STATUS_IN_REVIEW = STATUS_COMPLETED
    STATUS_APPROVED = STATUS_AUTHORIZED
    
    STATUS_CHOICES = [
        (STATUS_DRAFT, 'DRAFT'),
        (STATUS_COMPLETED, 'COMPLETED'),
        (STATUS_AUTHORIZED, 'AUTHORIZED'),
        (STATUS_REJECTED, 'REJECTED'),
        (STATUS_RETURNED_FOR_CORRECTION, 'RETURNED_FOR_CORRECTION'),
    ]

    request_number = models.CharField(max_length=100, unique=True)
    nd_identifier = models.CharField(max_length=100, blank=True)
    date_msv = models.DateField(null=True, blank=True)
    technician = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name='service_request_reports'
    )
    squad = models.ForeignKey(
        'squad_api_app.Squad',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='service_request_reports'
    )
    tv_additional_qty = models.PositiveIntegerField(default=0)
    comments = models.TextField(blank=True)
    
    # Review & approval fields
    status = models.CharField(
        max_length=30,
        choices=STATUS_CHOICES,
        default=STATUS_DRAFT
    )
    reviewed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reviewed_reports'
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    
    approved_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='approved_reports'
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    
    rejected_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='rejected_reports'
    )
    rejected_at = models.DateTimeField(null=True, blank=True)
    
    supervisor_comments = models.TextField(blank=True)
    correction_reason = models.TextField(blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'service_request_reports'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.request_number} - {self.nd_identifier}'


class ServiceReportItem(models.Model):
    report = models.ForeignKey(
        ServiceRequestReport,
        on_delete=models.CASCADE,
        related_name='services'
    )
    service = models.ForeignKey(
        ServiceCatalog,
        on_delete=models.PROTECT,
        related_name='report_usages'
    )

    class Meta:
        db_table = 'service_report_items'
        constraints = [
            models.UniqueConstraint(
                fields=['report', 'service'],
                name='uniq_service_per_report'
            )
        ]

    def __str__(self):
        return f'{self.report.request_number} - {self.service.name}'


class ServiceReportMaterial(models.Model):
    report = models.ForeignKey(
        ServiceRequestReport,
        on_delete=models.CASCADE,
        related_name='materials'
    )
    product = models.ForeignKey(
        'inventory_api_app.Product',
        on_delete=models.PROTECT,
        related_name='report_usages'
    )
    serial_number = models.CharField(max_length=120, blank=True, null=True)
    quantity = models.PositiveIntegerField(default=1)
    
    stock_movement = models.ForeignKey(
        'inventory_api_app.StockMovement',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='report_materials'
    )

    class Meta:
        db_table = 'service_report_materials'

    def __str__(self):
        return f'{self.report.request_number} - {self.product.sku} ({self.quantity})'


class ServiceReportChangeLog(models.Model):
    CHANGE_TYPE_GENERAL = 'GENERAL_FIELD_UPDATE'
    CHANGE_TYPE_SVC_ADD = 'SERVICE_ADDED'
    CHANGE_TYPE_SVC_DEL = 'SERVICE_REMOVED'
    CHANGE_TYPE_MAT_ADD = 'MATERIAL_ADDED'
    CHANGE_TYPE_MAT_DEL = 'MATERIAL_REMOVED'
    CHANGE_TYPE_MAT_REPLACE = 'MATERIAL_REPLACED'
    CHANGE_TYPE_MAT_QTY = 'MATERIAL_QUANTITY_UPDATED'
    CHANGE_TYPE_MAT_SERIAL = 'MATERIAL_SERIAL_UPDATED'
    CHANGE_TYPE_STATUS = 'STATUS_CHANGED'

    CHANGE_TYPE_CHOICES = [
        (CHANGE_TYPE_GENERAL, 'GENERAL_FIELD_UPDATE'),
        (CHANGE_TYPE_SVC_ADD, 'SERVICE_ADDED'),
        (CHANGE_TYPE_SVC_DEL, 'SERVICE_REMOVED'),
        (CHANGE_TYPE_MAT_ADD, 'MATERIAL_ADDED'),
        (CHANGE_TYPE_MAT_DEL, 'MATERIAL_REMOVED'),
        (CHANGE_TYPE_MAT_REPLACE, 'MATERIAL_REPLACED'),
        (CHANGE_TYPE_MAT_QTY, 'MATERIAL_QUANTITY_UPDATED'),
        (CHANGE_TYPE_MAT_SERIAL, 'MATERIAL_SERIAL_UPDATED'),
        (CHANGE_TYPE_STATUS, 'STATUS_CHANGED'),
    ]

    report = models.ForeignKey(
        ServiceRequestReport,
        on_delete=models.CASCADE,
        related_name='change_logs'
    )
    changed_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name='report_changes'
    )
    field_name = models.CharField(max_length=100)
    old_value = models.TextField(blank=True, null=True)
    new_value = models.TextField(blank=True, null=True)
    change_type = models.CharField(max_length=50, choices=CHANGE_TYPE_CHOICES)
    reason = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'service_report_change_logs'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.report.request_number} - {self.change_type} ({self.field_name})'
