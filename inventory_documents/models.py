from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class InventoryDocument(models.Model):
    TYPE_ENTRY_FROM_CLARO = 'ENTRY_FROM_CLARO'
    TYPE_ASSIGNMENT_TO_TECHNICIAN = 'ASSIGNMENT_TO_TECHNICIAN'
    TYPE_RETURN_FROM_TECHNICIAN = 'RETURN_FROM_TECHNICIAN'

    DOCUMENT_TYPE_CHOICES = [
        (TYPE_ENTRY_FROM_CLARO, 'ENTRY_FROM_CLARO'),
        (TYPE_ASSIGNMENT_TO_TECHNICIAN, 'ASSIGNMENT_TO_TECHNICIAN'),
        (TYPE_RETURN_FROM_TECHNICIAN, 'RETURN_FROM_TECHNICIAN'),
    ]

    STATUS_DRAFT = 'DRAFT'
    STATUS_PENDING_APPROVAL = 'PENDING_APPROVAL'
    STATUS_APPROVED = 'APPROVED'
    STATUS_REJECTED = 'REJECTED'
    STATUS_CANCELLED = 'CANCELLED'
    STATUS_COMPLETED = 'COMPLETED'

    STATUS_CHOICES = [
        (STATUS_DRAFT, 'DRAFT'),
        (STATUS_PENDING_APPROVAL, 'PENDING_APPROVAL'),
        (STATUS_APPROVED, 'APPROVED'),
        (STATUS_REJECTED, 'REJECTED'),
        (STATUS_CANCELLED, 'CANCELLED'),
        (STATUS_COMPLETED, 'COMPLETED'),
    ]

    RETURN_GOOD_CONDITION = 'GOOD_CONDITION'
    RETURN_DEFECTIVE = 'DEFECTIVE'
    RETURN_WARRANTY = 'WARRANTY'

    RETURN_TYPE_CHOICES = [
        (RETURN_GOOD_CONDITION, 'GOOD_CONDITION'),
        (RETURN_DEFECTIVE, 'DEFECTIVE'),
        (RETURN_WARRANTY, 'WARRANTY'),
    ]

    document_number = models.CharField(max_length=20, unique=True, blank=True)
    document_type = models.CharField(max_length=40, choices=DOCUMENT_TYPE_CHOICES)
    status = models.CharField(max_length=30, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    return_type = models.CharField(max_length=20, choices=RETURN_TYPE_CHOICES, blank=True)
    origin_warehouse = models.ForeignKey(
        'inventory_api_app.Warehouse',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='origin_documents',
    )
    destination_warehouse = models.ForeignKey(
        'inventory_api_app.Warehouse',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='destination_documents',
    )
    technician = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='inventory_documents_as_technician',
    )
    squad = models.ForeignKey(
        'squad_api_app.Squad',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='inventory_documents',
    )
    external_reference = models.CharField(max_length=120, blank=True)
    invoice_number = models.CharField(max_length=120, blank=True)
    supplier_name = models.CharField(max_length=120, blank=True)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='inventory_documents_requested',
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='inventory_documents_approved',
    )
    rejected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='inventory_documents_rejected',
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    rejected_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'inventory_documents'
        indexes = [
            models.Index(fields=['document_type', 'status']),
            models.Index(fields=['technician', 'status']),
            models.Index(fields=['invoice_number']),
            models.Index(fields=['external_reference']),
            models.Index(fields=['created_at']),
        ]

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if not self.document_number:
            self.document_number = f'DOC-{self.pk:06d}'
            super().save(update_fields=['document_number'])

    def clean(self):
        if self.status == self.STATUS_COMPLETED and not self.approved_at:
            raise ValidationError('Completed documents must have approval timestamp.')

    def __str__(self):
        return f'{self.document_number} - {self.document_type}'


class InventoryDocumentLine(models.Model):
    inventory_document = models.ForeignKey(
        InventoryDocument,
        on_delete=models.CASCADE,
        related_name='lines',
    )
    product = models.ForeignKey(
        'inventory_api_app.Product',
        on_delete=models.PROTECT,
        related_name='document_lines',
    )
    inventory_lot = models.ForeignKey(
        'inventory_api_app.InventoryLot',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='document_lines',
    )
    quantity = models.PositiveIntegerField()
    processed_quantity = models.PositiveIntegerField(default=0)
    lot_code = models.CharField(max_length=120, blank=True)
    serial_number = models.CharField(max_length=120, blank=True)
    mac_1 = models.CharField(max_length=50, blank=True)
    mac_2 = models.CharField(max_length=50, blank=True)
    supply_date = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'inventory_document_lines'
        indexes = [
            models.Index(fields=['inventory_document', 'product']),
            models.Index(fields=['serial_number']),
            models.Index(fields=['lot_code']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['inventory_document', 'serial_number'],
                condition=~models.Q(serial_number=''),
                name='uniq_serial_per_document',
            )
        ]

    def clean(self):
        if self.quantity <= 0:
            raise ValidationError('Quantity must be greater than zero.')
        tracking_type = self.product.tracking_type if self.product_id else None
        if tracking_type == 'SERIAL':
            if self.quantity != 1:
                raise ValidationError('SERIAL products must have quantity 1.')
            if not (self.serial_number or self.inventory_lot_id):
                raise ValidationError('SERIAL products require serial_number or inventory_lot.')
        if tracking_type == 'LOT':
            if not (self.lot_code or self.inventory_lot_id):
                raise ValidationError('LOT products require lot_code or inventory_lot reference.')
        if tracking_type == 'NONE' and self.quantity <= 0:
            raise ValidationError('NONE tracking products require quantity > 0.')

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.inventory_document.document_number} - {self.product.sku}'
