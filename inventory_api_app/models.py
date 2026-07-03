from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q


class Warehouse(models.Model):
    TYPE_CENTRAL = 'CENTRAL'
    TYPE_TECHNICIAN = 'TECHNICIAN'
    TYPE_DEFECTIVE = 'DEFECTIVE'

    WAREHOUSE_TYPE_CHOICES = [
        (TYPE_CENTRAL, 'CENTRAL'),
        (TYPE_TECHNICIAN, 'TECHNICIAN'),
        (TYPE_DEFECTIVE, 'DEFECTIVE'),
    ]

    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=120)
    warehouse_type = models.CharField(max_length=20, choices=WAREHOUSE_TYPE_CHOICES)
    is_active = models.BooleanField(default=True)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='inventory_warehouse',
    )
    squad = models.ForeignKey(
        'squad_api_app.Squad',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='warehouses',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'warehouses'
        indexes = [
            models.Index(fields=['warehouse_type', 'is_active']),
            models.Index(fields=['user', 'warehouse_type', 'is_active']),
        ]

    def clean(self):
        if self.warehouse_type == self.TYPE_CENTRAL and self.user_id is not None:
            raise ValidationError('CENTRAL warehouse cannot be assigned to a user.')
        if self.warehouse_type == self.TYPE_TECHNICIAN and self.user_id is None:
            raise ValidationError('TECHNICIAN warehouse must belong to a technician user.')
        if self.warehouse_type == self.TYPE_TECHNICIAN and self.squad_id is None:
            raise ValidationError('TECHNICIAN warehouse must belong to a squad.')
        if self.is_active and self.warehouse_type == self.TYPE_CENTRAL:
            conflict = Warehouse.objects.filter(warehouse_type=self.TYPE_CENTRAL, is_active=True)
            if self.pk:
                conflict = conflict.exclude(pk=self.pk)
            if conflict.exists():
                raise ValidationError('Only one active CENTRAL warehouse is allowed.')
        if self.is_active and self.warehouse_type == self.TYPE_TECHNICIAN and self.user_id:
            conflict = Warehouse.objects.filter(warehouse_type=self.TYPE_TECHNICIAN, user=self.user, is_active=True)
            if self.pk:
                conflict = conflict.exclude(pk=self.pk)
            if conflict.exists():
                raise ValidationError('Each technician can only have one active TECHNICIAN warehouse.')

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.code} - {self.name}'


class ProductCategory(models.Model):
    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)

    class Meta:
        db_table = 'product_categories'

    def __str__(self):
        return f'{self.code} - {self.name}'


class UnitOfMeasure(models.Model):
    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=80)
    abbreviation = models.CharField(max_length=10)

    class Meta:
        db_table = 'units_of_measure'

    def __str__(self):
        return f'{self.code} ({self.abbreviation})'


class Product(models.Model):
    TYPE_MATERIAL = 'MATERIAL'
    TYPE_EQUIPMENT = 'EQUIPMENT'
    PRODUCT_TYPE_CHOICES = [
        (TYPE_MATERIAL, 'MATERIAL'),
        (TYPE_EQUIPMENT, 'EQUIPMENT'),
    ]

    TRACKING_NONE = 'NONE'
    TRACKING_LOT = 'LOT'
    TRACKING_SERIAL = 'SERIAL'
    TRACKING_TYPE_CHOICES = [
        (TRACKING_NONE, 'NONE'),
        (TRACKING_LOT, 'LOT'),
        (TRACKING_SERIAL, 'SERIAL'),
    ]

    sku = models.CharField(max_length=80, unique=True)
    name = models.CharField(max_length=180)
    description = models.TextField(blank=True)
    category = models.ForeignKey(ProductCategory, on_delete=models.SET_NULL, null=True, blank=True, related_name='products')
    unit_of_measure = models.ForeignKey(UnitOfMeasure, on_delete=models.SET_NULL, null=True, blank=True, related_name='products')
    product_type = models.CharField(max_length=20, choices=PRODUCT_TYPE_CHOICES)
    tracking_type = models.CharField(max_length=20, choices=TRACKING_TYPE_CHOICES, default=TRACKING_NONE)
    min_stock = models.PositiveIntegerField(default=0)
    max_stock = models.PositiveIntegerField(default=0)
    reorder_point = models.PositiveIntegerField(default=0)
    requires_expiration_date = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'products'
        indexes = [
            models.Index(fields=['product_type', 'tracking_type', 'is_active']),
            models.Index(fields=['sku']),
            models.Index(fields=['is_active']),
        ]

    def clean(self):
        if self.product_type == self.TYPE_EQUIPMENT and self.tracking_type == self.TRACKING_NONE:
            raise ValidationError('EQUIPMENT products must use LOT or SERIAL tracking.')

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.sku} - {self.name}'


class InventoryImportBatch(models.Model):
    STATUS_DRAFT = 'DRAFT'
    STATUS_VALIDATING = 'VALIDATING'
    STATUS_VALIDATED = 'VALIDATED'
    STATUS_PROCESSING = 'PROCESSING'
    STATUS_COMPLETED = 'COMPLETED'
    STATUS_COMPLETED_WITH_ERRORS = 'COMPLETED_WITH_ERRORS'
    STATUS_FAILED = 'FAILED'
    STATUS_CANCELLED = 'CANCELLED'

    STATUS_CHOICES = [
        (STATUS_DRAFT, 'DRAFT'),
        (STATUS_VALIDATING, 'VALIDATING'),
        (STATUS_VALIDATED, 'VALIDATED'),
        (STATUS_PROCESSING, 'PROCESSING'),
        (STATUS_COMPLETED, 'COMPLETED'),
        (STATUS_COMPLETED_WITH_ERRORS, 'COMPLETED_WITH_ERRORS'),
        (STATUS_FAILED, 'FAILED'),
        (STATUS_CANCELLED, 'CANCELLED'),
    ]

    import_number = models.CharField(max_length=50, unique=True)
    import_type = models.CharField(max_length=50, default='EXCEL')
    file_name = models.CharField(max_length=255)
    status = models.CharField(max_length=30, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    total_rows = models.PositiveIntegerField(default=0)
    correct_rows = models.PositiveIntegerField(default=0)
    error_rows = models.PositiveIntegerField(default=0)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='inventory_imports')
    start_date = models.DateTimeField(auto_now_add=True)
    end_date = models.DateTimeField(null=True, blank=True)
    observations = models.TextField(blank=True)

    class Meta:
        db_table = 'inventory_import_batches'

    def __str__(self):
        return f'{self.import_number} ({self.status})'


class InventoryImportError(models.Model):
    import_batch = models.ForeignKey(InventoryImportBatch, on_delete=models.CASCADE, related_name='errors')
    row_number = models.PositiveIntegerField()
    sheet_name = models.CharField(max_length=100, blank=True)
    error_field = models.CharField(max_length=100, blank=True)
    error_message = models.TextField()
    original_data = models.TextField(blank=True)

    class Meta:
        db_table = 'inventory_import_errors'

    def __str__(self):
        return f'Row {self.row_number} - {self.error_field}: {self.error_message[:40]}'


class InventoryLot(models.Model):
    STATUS_ACTIVE = 'ACTIVE'
    STATUS_DEFECTIVE = 'DEFECTIVE'
    STATUS_WARRANTY = 'WARRANTY'
    STATUS_CHOICES = [
        (STATUS_ACTIVE, 'ACTIVE'),
        (STATUS_DEFECTIVE, 'DEFECTIVE'),
        (STATUS_WARRANTY, 'WARRANTY'),
    ]

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='inventory_lots')
    warehouse = models.ForeignKey(Warehouse, on_delete=models.CASCADE, related_name='inventory_lots')
    lot_code = models.CharField(max_length=120, blank=True, null=True)
    serial_number = models.CharField(max_length=120, blank=True, null=True, unique=True)
    mac_1 = models.CharField(max_length=50, blank=True, null=True)
    mac_2 = models.CharField(max_length=50, blank=True, null=True)
    condition_status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_ACTIVE)
    supply_date = models.DateField()
    quantity = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'inventory_lots'
        indexes = [
            models.Index(fields=['product', 'warehouse', 'supply_date']),
            models.Index(fields=['lot_code']),
            models.Index(fields=['serial_number']),
            models.Index(fields=['condition_status']),
        ]
        constraints = [
            models.UniqueConstraint(fields=['product', 'warehouse', 'lot_code'], name='uniq_product_warehouse_lot_code'),
            models.CheckConstraint(
                condition=Q(quantity__gte=0),
                name="inventory_lot_quantity_non_negative"
            ),
        ]

    def clean(self):
        if self.product_id and self.product.tracking_type == Product.TRACKING_SERIAL:
            if not self.serial_number:
                raise ValidationError('SERIAL products require serial_number.')
            self.quantity = 1
        if self.product_id and self.product.tracking_type == Product.TRACKING_LOT:
            if not self.lot_code:
                raise ValidationError('LOT products require lot_code.')
            if self.quantity < 0:
                raise ValidationError('LOT products require quantity greater than or equal to zero.')
        if self.product_id and self.product.tracking_type == Product.TRACKING_NONE:
            if not self.lot_code:
                raise ValidationError('Products without tracking require a lot_code to aggregate stock.')
        if self.warehouse_id and self.warehouse.warehouse_type == Warehouse.TYPE_CENTRAL and self.product_id is None:
            raise ValidationError('Inventory lot must belong to a product.')

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.serial_number or self.lot_code or f'Lot #{self.pk}'


class StockBalance(models.Model):
    warehouse = models.ForeignKey(Warehouse, on_delete=models.CASCADE, related_name='stock_balances')
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='stock_balances')
    inventory_lot = models.ForeignKey(InventoryLot, on_delete=models.CASCADE, related_name='stock_balances', null=True, blank=True)
    quantity_available = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'stock_balances'
        constraints = [
            models.UniqueConstraint(fields=['warehouse', 'product', 'inventory_lot'], name='uniq_stock_balance_per_lot'),
            models.CheckConstraint(
                condition=Q(quantity_available__gte=0),
                name="stock_balance_quantity_available_non_negative"
            ),
        ]
        indexes = [models.Index(fields=['warehouse', 'product'])]

    def __str__(self):
        return f'{self.warehouse} - {self.product} - {self.quantity_available}'


class StockMovement(models.Model):
    MOVEMENT_ENTRY = 'ENTRY'
    MOVEMENT_ASSIGNMENT = 'ASSIGNMENT'
    MOVEMENT_TRANSFER = 'TRANSFER'
    MOVEMENT_RETURN = 'RETURN'
    MOVEMENT_CONSUMPTION = 'CONSUMPTION'
    MOVEMENT_REVERSAL = 'REVERSAL'
    MOVEMENT_ADJUSTMENT = 'ADJUSTMENT'
    MOVEMENT_OUT = 'OUT'
    MOVEMENT_IN = 'IN'

    MOVEMENT_TYPE_CHOICES = [
        (MOVEMENT_ENTRY, 'ENTRY'),
        (MOVEMENT_ASSIGNMENT, 'ASSIGNMENT'),
        (MOVEMENT_TRANSFER, 'TRANSFER'),
        (MOVEMENT_RETURN, 'RETURN'),
        (MOVEMENT_CONSUMPTION, 'CONSUMPTION'),
        (MOVEMENT_REVERSAL, 'REVERSAL'),
        (MOVEMENT_ADJUSTMENT, 'ADJUSTMENT'),
        (MOVEMENT_OUT, 'OUT'),
        (MOVEMENT_IN, 'IN'),
    ]

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='movements')
    inventory_lot = models.ForeignKey(InventoryLot, on_delete=models.SET_NULL, null=True, blank=True, related_name='movements')
    source_warehouse = models.ForeignKey(Warehouse, on_delete=models.SET_NULL, null=True, blank=True, related_name='outgoing_movements')
    destination_warehouse = models.ForeignKey(Warehouse, on_delete=models.SET_NULL, null=True, blank=True, related_name='incoming_movements')
    movement_type = models.CharField(max_length=20, choices=MOVEMENT_TYPE_CHOICES)
    quantity = models.PositiveIntegerField()
    reference = models.CharField(max_length=120, blank=True)
    notes = models.TextField(blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='stock_movements')
    technician = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='movements_as_technician')
    squad = models.ForeignKey('squad_api_app.Squad', on_delete=models.SET_NULL, null=True, blank=True, related_name='stock_movements')
    balance_after_source = models.IntegerField(default=0)
    balance_after_destination = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    # Reversal tracking
    reversed_movement = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reversals'
    )
    reference_type = models.CharField(
        max_length=50,
        blank=True,
        null=True,
        choices=[
            ('SERVICE_REQUEST_REPORT', 'SERVICE_REQUEST_REPORT'),
            ('SERVICE_REPORT_MATERIAL', 'SERVICE_REPORT_MATERIAL'),
        ]
    )
    reference_id = models.PositiveIntegerField(blank=True, null=True)
    reason = models.TextField(blank=True, null=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_movements'
    )

    class Meta:
        db_table = 'stock_movements'
        indexes = [
            models.Index(fields=['movement_type', 'created_at']),
            models.Index(fields=['product', 'created_at']),
            models.Index(fields=['source_warehouse', 'created_at']),
            models.Index(fields=['destination_warehouse', 'created_at']),
            models.Index(fields=['technician', 'created_at']),
            models.Index(fields=['squad', 'created_at']),
        ]

    def __str__(self):
        return f'{self.movement_type} - {self.product} - {self.quantity}'


class InventoryOutputInvoice(models.Model):
    STATUS_DRAFT = 'DRAFT'
    STATUS_PENDING_CONFIRMATION = 'PENDING_CONFIRMATION'
    STATUS_CONFIRMED = 'CONFIRMED'
    STATUS_CANCELLED = 'CANCELLED'
    STATUS_REVERSED = 'REVERSED'

    STATUS_CHOICES = [
        (STATUS_DRAFT, 'DRAFT'),
        (STATUS_PENDING_CONFIRMATION, 'PENDING_CONFIRMATION'),
        (STATUS_CONFIRMED, 'CONFIRMED'),
        (STATUS_CANCELLED, 'CANCELLED'),
        (STATUS_REVERSED, 'REVERSED'),
    ]

    DEST_TECHNICIAN = 'TECHNICIAN'
    DEST_SQUAD = 'SQUAD'

    DEST_CHOICES = [
        (DEST_TECHNICIAN, 'TECHNICIAN'),
        (DEST_SQUAD, 'SQUAD'),
    ]

    invoice_number = models.CharField(max_length=100, unique=True)
    output_date = models.DateField()
    source_warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name='output_invoices'
    )
    destination_type = models.CharField(
        max_length=20,
        choices=DEST_CHOICES
    )
    technician = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='received_invoices'
    )
    squad = models.ForeignKey(
        'squad_api_app.Squad',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='received_invoices'
    )
    delivered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='delivered_invoices'
    )
    authorized_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='authorized_invoices'
    )
    authorized_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=30,
        choices=STATUS_CHOICES,
        default=STATUS_DRAFT
    )
    comments = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_invoices'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'inventory_output_invoices'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.invoice_number} ({self.status})'


class InventoryOutputInvoiceItem(models.Model):
    invoice = models.ForeignKey(
        InventoryOutputInvoice,
        on_delete=models.CASCADE,
        related_name='items'
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name='invoice_items'
    )
    serial_number = models.CharField(max_length=120, blank=True, null=True)
    mac_address_1 = models.CharField(max_length=50, blank=True, null=True)
    mac_address_2 = models.CharField(max_length=50, blank=True, null=True)
    quantity = models.PositiveIntegerField(default=1)
    comment = models.TextField(blank=True)
    stock_movement = models.ForeignKey(
        StockMovement,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='invoice_items'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'inventory_output_invoice_items'

    def __str__(self):
        return f'{self.invoice.invoice_number} - {self.product.sku} ({self.quantity})'


class InventoryOutputInvoiceLog(models.Model):
    ACTION_CREATED = 'CREATED'
    ACTION_ITEM_ADDED = 'ITEM_ADDED'
    ACTION_ITEM_REMOVED = 'ITEM_REMOVED'
    ACTION_STATUS_CHANGED = 'STATUS_CHANGED'
    ACTION_AUTHORIZED = 'AUTHORIZED'
    ACTION_CANCELLED = 'CANCELLED'
    ACTION_REVERSED = 'REVERSED'
    ACTION_PDF_GENERATED = 'PDF_GENERATED'

    ACTION_CHOICES = [
        (ACTION_CREATED, 'CREATED'),
        (ACTION_ITEM_ADDED, 'ITEM_ADDED'),
        (ACTION_ITEM_REMOVED, 'ITEM_REMOVED'),
        (ACTION_STATUS_CHANGED, 'STATUS_CHANGED'),
        (ACTION_AUTHORIZED, 'AUTHORIZED'),
        (ACTION_CANCELLED, 'CANCELLED'),
        (ACTION_REVERSED, 'REVERSED'),
        (ACTION_PDF_GENERATED, 'PDF_GENERATED'),
    ]

    invoice = models.ForeignKey(
        InventoryOutputInvoice,
        on_delete=models.CASCADE,
        related_name='logs'
    )
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='invoice_logs'
    )
    action = models.CharField(
        max_length=30,
        choices=ACTION_CHOICES
    )
    old_value = models.TextField(blank=True, null=True)
    new_value = models.TextField(blank=True, null=True)
    reason = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'inventory_output_invoice_logs'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.invoice.invoice_number} - {self.action} ({self.created_at})'


class InventoryReturnRequest(models.Model):
    STATUS_DRAFT = 'DRAFT'
    STATUS_PENDING_REVIEW = 'PENDING_REVIEW'
    STATUS_RECEIVED = 'RECEIVED'
    STATUS_APPROVED = 'APPROVED'
    STATUS_REJECTED = 'REJECTED'
    STATUS_CANCELLED = 'CANCELLED'
    STATUS_REVERSED = 'REVERSED'

    STATUS_CHOICES = [
        (STATUS_DRAFT, 'DRAFT'),
        (STATUS_PENDING_REVIEW, 'PENDING_REVIEW'),
        (STATUS_RECEIVED, 'RECEIVED'),
        (STATUS_APPROVED, 'APPROVED'),
        (STATUS_REJECTED, 'REJECTED'),
        (STATUS_CANCELLED, 'CANCELLED'),
        (STATUS_REVERSED, 'REVERSED'),
    ]

    return_number = models.CharField(max_length=100, unique=True)
    output_invoice = models.ForeignKey(
        'InventoryOutputInvoice',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='return_requests'
    )
    technician = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='inventory_returns'
    )
    squad = models.ForeignKey(
        'squad_api_app.Squad',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='inventory_returns'
    )
    source_warehouse = models.ForeignKey(
        'Warehouse',
        on_delete=models.PROTECT,
        related_name='outgoing_returns'
    )
    destination_warehouse = models.ForeignKey(
        'Warehouse',
        on_delete=models.PROTECT,
        related_name='incoming_returns'
    )
    returned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='submitted_returns'
    )
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='received_returns'
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='approved_returns'
    )
    return_date = models.DateField()
    received_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=30,
        choices=STATUS_CHOICES,
        default=STATUS_DRAFT
    )
    reason = models.TextField(blank=True)
    comments = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'inventory_return_requests'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.return_number} ({self.status})'


class InventoryReturnItem(models.Model):
    COND_GOOD = 'GOOD_CONDITION'
    COND_DEFECTIVE = 'DEFECTIVE'
    COND_WARRANTY = 'WARRANTY'

    COND_CHOICES = [
        (COND_GOOD, 'GOOD_CONDITION'),
        (COND_DEFECTIVE, 'DEFECTIVE'),
        (COND_WARRANTY, 'WARRANTY'),
    ]

    return_request = models.ForeignKey(
        InventoryReturnRequest,
        on_delete=models.CASCADE,
        related_name='items'
    )
    product = models.ForeignKey(
        'Product',
        on_delete=models.PROTECT,
        related_name='return_items'
    )
    output_invoice_item = models.ForeignKey(
        'InventoryOutputInvoiceItem',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='return_items'
    )
    serial_number = models.CharField(max_length=120, blank=True, null=True)
    mac_address_1 = models.CharField(max_length=50, blank=True, null=True)
    mac_address_2 = models.CharField(max_length=50, blank=True, null=True)
    quantity = models.PositiveIntegerField(default=1)
    condition = models.CharField(
        max_length=30,
        choices=COND_CHOICES,
        default=COND_GOOD
    )
    comment = models.TextField(blank=True)
    stock_movement = models.ForeignKey(
        'StockMovement',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='return_items'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'inventory_return_items'

    def __str__(self):
        return f'{self.return_request.return_number} - {self.product.sku} ({self.quantity})'


class InventoryTransferRequest(models.Model):
    STATUS_DRAFT = 'DRAFT'
    STATUS_PENDING_RECEIPT = 'PENDING_RECEIPT'
    STATUS_PENDING_APPROVAL = 'PENDING_APPROVAL'
    STATUS_APPROVED = 'APPROVED'
    STATUS_REJECTED = 'REJECTED'
    STATUS_CANCELLED = 'CANCELLED'
    STATUS_REVERSED = 'REVERSED'

    STATUS_CHOICES = [
        (STATUS_DRAFT, 'DRAFT'),
        (STATUS_PENDING_RECEIPT, 'PENDING_RECEIPT'),
        (STATUS_PENDING_APPROVAL, 'PENDING_APPROVAL'),
        (STATUS_APPROVED, 'APPROVED'),
        (STATUS_REJECTED, 'REJECTED'),
        (STATUS_CANCELLED, 'CANCELLED'),
        (STATUS_REVERSED, 'REVERSED'),
    ]

    DEST_TECHNICIAN = 'TECHNICIAN'
    DEST_SQUAD = 'SQUAD'

    DEST_CHOICES = [
        (DEST_TECHNICIAN, 'TECHNICIAN'),
        (DEST_SQUAD, 'SQUAD'),
    ]

    transfer_number = models.CharField(max_length=100, unique=True)
    source_type = models.CharField(
        max_length=20,
        choices=DEST_CHOICES
    )
    source_technician = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='outgoing_transfers'
    )
    source_squad = models.ForeignKey(
        'squad_api_app.Squad',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='outgoing_transfers'
    )
    source_warehouse = models.ForeignKey(
        'Warehouse',
        on_delete=models.PROTECT,
        related_name='outgoing_field_transfers'
    )
    destination_type = models.CharField(
        max_length=20,
        choices=DEST_CHOICES
    )
    destination_technician = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='incoming_transfers'
    )
    destination_squad = models.ForeignKey(
        'squad_api_app.Squad',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='incoming_transfers'
    )
    destination_warehouse = models.ForeignKey(
        'Warehouse',
        on_delete=models.PROTECT,
        related_name='incoming_field_transfers'
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='submitted_transfers'
    )
    delivered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='delivered_transfers'
    )
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='confirmed_transfers'
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='approved_transfers'
    )
    transfer_date = models.DateField()
    received_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=30,
        choices=STATUS_CHOICES,
        default=STATUS_DRAFT
    )
    reason = models.TextField(blank=True)
    comments = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'inventory_transfer_requests'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.transfer_number} ({self.status})'


class InventoryTransferItem(models.Model):
    transfer_request = models.ForeignKey(
        InventoryTransferRequest,
        on_delete=models.CASCADE,
        related_name='items'
    )
    product = models.ForeignKey(
        'Product',
        on_delete=models.PROTECT,
        related_name='transfer_items'
    )
    serial_number = models.CharField(max_length=120, blank=True, null=True)
    mac_address_1 = models.CharField(max_length=50, blank=True, null=True)
    mac_address_2 = models.CharField(max_length=50, blank=True, null=True)
    quantity = models.PositiveIntegerField(default=1)
    comment = models.TextField(blank=True)
    stock_movement_out = models.ForeignKey(
        'StockMovement',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='transfer_out_items'
    )
    stock_movement_in = models.ForeignKey(
        'StockMovement',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='transfer_in_items'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'inventory_transfer_items'

    def __str__(self):
        return f'{self.transfer_request.transfer_number} - {self.product.sku} ({self.quantity})'
