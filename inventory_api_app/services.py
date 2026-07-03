import csv
import json
import datetime
from datetime import timedelta
import openpyxl
from io import BytesIO

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone
from django.contrib.auth.models import User

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, KeepTogether
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle

from squad_api_app.models import UserSquad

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



class InventoryService:
    @staticmethod
    def get_central_warehouse():
        return Warehouse.objects.filter(warehouse_type=Warehouse.TYPE_CENTRAL, is_active=True).first()

    @staticmethod
    def ensure_central_warehouse():
        warehouse = InventoryService.get_central_warehouse()
        if warehouse:
            return warehouse
        return Warehouse.objects.create(
            code='CENTRAL',
            name='Almacén Central',
            warehouse_type=Warehouse.TYPE_CENTRAL,
            is_active=True,
        )

    @staticmethod
    def ensure_technician_warehouse(user, squad):
        warehouse, _ = Warehouse.objects.get_or_create(
            user=user,
            warehouse_type=Warehouse.TYPE_TECHNICIAN,
            defaults={
                'code': f'TECH-{user.id}',
                'name': f'Almacén Técnico {user.username}',
                'squad': squad,
                'is_active': True,
            },
        )
        changed = False
        if warehouse.squad_id != getattr(squad, 'id', None):
            warehouse.squad = squad
            changed = True
        if not warehouse.is_active:
            warehouse.is_active = True
            changed = True
        if changed:
            warehouse.save()
        return warehouse

    @staticmethod
    def _get_or_create_balance(warehouse, product, inventory_lot=None):
        balance, _ = StockBalance.objects.get_or_create(
            warehouse=warehouse,
            product=product,
            inventory_lot=inventory_lot,
            defaults={'quantity_available': 0},
        )
        return balance

    @staticmethod
    def _register_movement(*, movement_type, product, quantity, source_warehouse=None, destination_warehouse=None, inventory_lot=None, reference='', notes='', user=None, technician=None, squad=None, balance_after_source=0, balance_after_destination=0):
        # Auto-resolve technician and squad from warehouses if not provided
        if not technician:
            if destination_warehouse and destination_warehouse.warehouse_type == Warehouse.TYPE_TECHNICIAN:
                technician = destination_warehouse.user
            elif source_warehouse and source_warehouse.warehouse_type == Warehouse.TYPE_TECHNICIAN:
                technician = source_warehouse.user
        if not squad:
            if destination_warehouse and destination_warehouse.warehouse_type == Warehouse.TYPE_TECHNICIAN:
                squad = destination_warehouse.squad
            elif source_warehouse and source_warehouse.warehouse_type == Warehouse.TYPE_TECHNICIAN:
                squad = source_warehouse.squad

        return StockMovement.objects.create(
            movement_type=movement_type,
            product=product,
            quantity=quantity,
            source_warehouse=source_warehouse,
            destination_warehouse=destination_warehouse,
            inventory_lot=inventory_lot,
            reference=reference,
            notes=notes,
            user=user,
            technician=technician,
            squad=squad,
            balance_after_source=balance_after_source,
            balance_after_destination=balance_after_destination
        )

    @staticmethod
    def _decrease_balance_and_lot(*, balance, inventory_lot, quantity):
        # 1. Update StockBalance conditionally to prevent negative stock under concurrency
        updated = StockBalance.objects.filter(
            pk=balance.pk,
            quantity_available__gte=quantity
        ).update(
            quantity_available=F('quantity_available') - quantity
        )
        if updated == 0:
            raise ValidationError('Insufficient stock for the requested operation.')
        balance.refresh_from_db()
        
        # 2. Update InventoryLot safely using row locking, checking it is not None
        if inventory_lot is not None:
            locked_lot = InventoryLot.objects.select_for_update().get(pk=inventory_lot.pk)
            if locked_lot.quantity < quantity:
                raise ValidationError('Insufficient stock in the lot.')
            locked_lot.quantity -= quantity
            locked_lot.save(update_fields=['quantity', 'updated_at'])
            inventory_lot.refresh_from_db()

    @staticmethod
    def _increase_balance_and_lot(*, warehouse, product, inventory_lot, quantity, increment_lot=True):
        balance = InventoryService._get_or_create_balance(warehouse, product, inventory_lot)
        StockBalance.objects.filter(pk=balance.pk).update(
            quantity_available=F('quantity_available') + quantity
        )
        balance.refresh_from_db()
        
        if increment_lot and inventory_lot is not None:
            locked_lot = InventoryLot.objects.select_for_update().get(pk=inventory_lot.pk)
            locked_lot.quantity += quantity
            locked_lot.save(update_fields=['quantity', 'updated_at'])
            inventory_lot.refresh_from_db()
        return balance

    @staticmethod
    def _validate_tracking_rules(*, product, inventory_lot, quantity, serial_number=None, lot_code=None, warehouse=None, checking_source=False):
        if product.tracking_type == Product.TRACKING_SERIAL:
            if not inventory_lot:
                raise ValidationError('SERIAL tracking requires an inventory lot.')
            sn = serial_number or inventory_lot.serial_number
            if not sn:
                raise ValidationError('serial_number is required for SERIAL products.')
            if quantity != 1:
                raise ValidationError('Quantity for SERIAL products must be exactly 1.')
            if checking_source and warehouse:
                balance = StockBalance.objects.filter(
                    warehouse=warehouse,
                    product=product,
                    inventory_lot=inventory_lot
                ).first()
                if not balance or balance.quantity_available < 1:
                    raise ValidationError(f'Serial {sn} is not available in warehouse {warehouse.code}.')
            if not checking_source and not inventory_lot.pk:
                if InventoryLot.objects.filter(product=product, serial_number=sn).exists():
                    raise ValidationError(f'Serial number {sn} already exists in inventory.')

        elif product.tracking_type == Product.TRACKING_LOT:
            if not inventory_lot:
                raise ValidationError('LOT tracking requires an inventory lot.')
            lc = lot_code or inventory_lot.lot_code
            if not lc:
                raise ValidationError('lot_code is required for LOT products.')
            if quantity <= 0:
                raise ValidationError('Quantity must be greater than zero for LOT products.')

        elif product.tracking_type == Product.TRACKING_NONE:
            if quantity <= 0:
                raise ValidationError('Quantity must be greater than zero.')

    @staticmethod
    def select_fifo_stock(warehouse, product, quantity, serial_number=None, exclude_transfer_id=None):
        """
        Selects available stock balances for a product in a warehouse using PEPS/FIFO,
        accounting for reservations from pending transfers.
        """
        from django.db.models import Sum

        qs = StockBalance.objects.select_for_update().select_related('inventory_lot').filter(
            warehouse=warehouse,
            product=product,
            quantity_available__gt=0
        )

        if product.tracking_type == Product.TRACKING_SERIAL:
            # Query for serials reserved in pending transfers
            reserved_serials = InventoryTransferItem.objects.filter(
                transfer_request__source_warehouse=warehouse,
                transfer_request__status__in=[
                    InventoryTransferRequest.STATUS_PENDING_RECEIPT,
                    InventoryTransferRequest.STATUS_PENDING_APPROVAL
                ],
                product=product,
                serial_number__isnull=False
            )
            if exclude_transfer_id:
                reserved_serials = reserved_serials.exclude(transfer_request_id=exclude_transfer_id)
            reserved_serials = reserved_serials.values_list('serial_number', flat=True)

            if reserved_serials:
                qs = qs.exclude(inventory_lot__serial_number__in=reserved_serials)

            if serial_number:
                qs = qs.filter(inventory_lot__serial_number=serial_number)
            qs = qs.order_by(
                'inventory_lot__supply_date',
                'inventory_lot__created_at',
                'inventory_lot__id'
            )
            balances = list(qs[:quantity])
            if len(balances) < quantity:
                raise ValidationError(
                    f"Insufficient stock: requested {quantity} units but only {len(balances)} available (some may be reserved in pending transfers)."
                )
            return balances

        elif product.tracking_type in {Product.TRACKING_LOT, Product.TRACKING_NONE}:
            # Query for quantity reserved in pending transfers
            reserved_qty_qs = InventoryTransferItem.objects.filter(
                transfer_request__source_warehouse=warehouse,
                transfer_request__status__in=[
                    InventoryTransferRequest.STATUS_PENDING_RECEIPT,
                    InventoryTransferRequest.STATUS_PENDING_APPROVAL
                ],
                product=product,
                serial_number__isnull=True
            )
            if exclude_transfer_id:
                reserved_qty_qs = reserved_qty_qs.exclude(transfer_request_id=exclude_transfer_id)
            reserved_qty = reserved_qty_qs.aggregate(total=Sum('quantity'))['total'] or 0

            qs = qs.order_by(
                'inventory_lot__supply_date',
                'inventory_lot__created_at',
                'inventory_lot__id'
            )
            
            selected = []
            needed = quantity
            remaining_reservation = reserved_qty
            
            for bal in qs:
                qty_available = bal.quantity_available
                if remaining_reservation > 0:
                    if qty_available <= remaining_reservation:
                        remaining_reservation -= qty_available
                        qty_available = 0
                    else:
                        qty_available -= remaining_reservation
                        remaining_reservation = 0
                
                if qty_available > 0:
                    if needed <= 0:
                        break
                    # Override the in-memory value to reflect the reserved amount
                    bal.quantity_available = qty_available
                    selected.append(bal)
                    needed -= qty_available
            
            if needed > 0:
                raise ValidationError(
                    f"Insufficient stock: requested {quantity} units but only {quantity - needed} available (some may be reserved in pending transfers)."
                )
            return selected

    @staticmethod
    @transaction.atomic
    def create_inventory_entry(*, warehouse, product, quantity, supply_date, lot_code=None, serial_number=None, mac_1=None, mac_2=None, reference='', user=None):
        if warehouse.warehouse_type != Warehouse.TYPE_CENTRAL:
            raise ValidationError('Inventory entries can only be created in the central warehouse.')
        
        if product.tracking_type == Product.TRACKING_SERIAL:
            if quantity != 1:
                raise ValidationError('SERIAL products must be entered with quantity 1.')
            if not serial_number:
                raise ValidationError('serial_number is required for SERIAL products.')
            
            temp_lot = InventoryLot(
                product=product,
                warehouse=warehouse,
                serial_number=serial_number,
                mac_1=mac_1,
                mac_2=mac_2,
                supply_date=supply_date,
                quantity=1
            )
            InventoryService._validate_tracking_rules(
                product=product,
                inventory_lot=temp_lot,
                quantity=quantity,
                serial_number=serial_number,
                warehouse=warehouse,
                checking_source=False
            )
            
            lot = InventoryLot.objects.create(
                product=product,
                warehouse=warehouse,
                serial_number=serial_number,
                mac_1=mac_1,
                mac_2=mac_2,
                supply_date=supply_date,
                quantity=1,
            )
            balance = InventoryService._increase_balance_and_lot(
                warehouse=warehouse,
                product=product,
                inventory_lot=lot,
                quantity=1,
                increment_lot=False
            )
            
            InventoryService._register_movement(
                movement_type=StockMovement.MOVEMENT_ENTRY,
                product=product,
                quantity=1,
                destination_warehouse=warehouse,
                inventory_lot=lot,
                reference=reference,
                balance_after_destination=balance.quantity_available,
                user=user
            )
            return lot

        if product.tracking_type == Product.TRACKING_LOT:
            if not lot_code:
                raise ValidationError('lot_code is required for LOT products.')
            
            temp_lot = InventoryLot(
                product=product,
                warehouse=warehouse,
                lot_code=lot_code,
                supply_date=supply_date,
                quantity=quantity
            )
            InventoryService._validate_tracking_rules(
                product=product,
                inventory_lot=temp_lot,
                quantity=quantity,
                lot_code=lot_code,
                warehouse=warehouse,
                checking_source=False
            )
            
            lot, created = InventoryLot.objects.get_or_create(
                product=product,
                warehouse=warehouse,
                lot_code=lot_code,
                defaults={
                    'quantity': quantity,
                    'supply_date': supply_date,
                    'mac_1': mac_1,
                    'mac_2': mac_2,
                },
            )
            if not created:
                lot = InventoryLot.objects.select_for_update().get(pk=lot.pk)
                lot.supply_date = min(lot.supply_date, supply_date)
                if mac_1 is not None:
                    lot.mac_1 = mac_1
                if mac_2 is not None:
                    lot.mac_2 = mac_2
                lot.save(update_fields=['supply_date', 'mac_1', 'mac_2', 'updated_at'])
                
            balance = InventoryService._increase_balance_and_lot(
                warehouse=warehouse,
                product=product,
                inventory_lot=lot,
                quantity=quantity,
                increment_lot=not created
            )
            
            InventoryService._register_movement(
                movement_type=StockMovement.MOVEMENT_ENTRY,
                product=product,
                quantity=quantity,
                destination_warehouse=warehouse,
                inventory_lot=lot,
                reference=reference,
                balance_after_destination=balance.quantity_available,
                user=user
            )
            return lot

        # Product.TRACKING_NONE
        InventoryService._validate_tracking_rules(
            product=product,
            inventory_lot=None,
            quantity=quantity,
            warehouse=warehouse,
            checking_source=False
        )
        
        lot = None
        if lot_code:
            lot, created = InventoryLot.objects.get_or_create(
                product=product,
                warehouse=warehouse,
                lot_code=lot_code,
                defaults={
                    'quantity': quantity,
                    'supply_date': supply_date,
                    'mac_1': mac_1,
                    'mac_2': mac_2,
                },
            )
            if not created:
                lot = InventoryLot.objects.select_for_update().get(pk=lot.pk)
                lot.supply_date = min(lot.supply_date, supply_date)
                lot.save(update_fields=['supply_date', 'updated_at'])
            increment_lot = not created
        else:
            increment_lot = False
            
        balance = InventoryService._increase_balance_and_lot(
            warehouse=warehouse,
            product=product,
            inventory_lot=lot,
            quantity=quantity,
            increment_lot=increment_lot
        )
        
        InventoryService._register_movement(
            movement_type=StockMovement.MOVEMENT_ENTRY,
            product=product,
            quantity=quantity,
            destination_warehouse=warehouse,
            inventory_lot=lot,
            reference=reference,
            balance_after_destination=balance.quantity_available,
            user=user
        )
        return lot

    @staticmethod
    def get_stock_for_warehouse(warehouse):
        balances = StockBalance.objects.select_related('product', 'inventory_lot', 'warehouse').filter(warehouse=warehouse)
        result = []
        for balance in balances.order_by('product__sku', 'inventory_lot__supply_date', 'inventory_lot__lot_code'):
            result.append({
                'warehouse': warehouse.code,
                'product_id': balance.product_id,
                'product_sku': balance.product.sku,
                'product_name': balance.product.name,
                'tracking_type': balance.product.tracking_type,
                'lot_code': balance.inventory_lot.lot_code if balance.inventory_lot else None,
                'serial_number': balance.inventory_lot.serial_number if balance.inventory_lot else None,
                'mac_1': balance.inventory_lot.mac_1 if balance.inventory_lot else None,
                'mac_2': balance.inventory_lot.mac_2 if balance.inventory_lot else None,
                'supply_date': balance.inventory_lot.supply_date if balance.inventory_lot else None,
                'quantity_available': balance.quantity_available,
            })
        return result

    @staticmethod
    def get_rotation_alerts(days_threshold=50):
        return InventoryLot.objects.select_related('product', 'warehouse').filter(
            warehouse__warehouse_type=Warehouse.TYPE_CENTRAL,
            supply_date__lte=timezone.now().date() - timedelta(days=days_threshold),
        )

    @staticmethod
    @transaction.atomic
    def assign_products_to_technician(*, source_warehouse, destination_warehouse, product, quantity, serial_number=None, reference='', user=None):
        if source_warehouse.warehouse_type != Warehouse.TYPE_CENTRAL:
            raise ValidationError('Assignments must originate from the central warehouse.')
        if destination_warehouse.warehouse_type != Warehouse.TYPE_TECHNICIAN:
            raise ValidationError('Destination warehouse must be a technician warehouse.')
        
        balances = InventoryService.select_fifo_stock(
            warehouse=source_warehouse,
            product=product,
            quantity=quantity,
            serial_number=serial_number
        )
        
        remaining = quantity
        allocations = []
        
        for bal in balances:
            if remaining <= 0:
                break
            take = min(bal.quantity_available, remaining)
            lot = bal.inventory_lot
            
            # Validate rules
            InventoryService._validate_tracking_rules(
                product=product,
                inventory_lot=lot,
                quantity=take,
                serial_number=serial_number,
                warehouse=source_warehouse,
                checking_source=True
            )
            
            if product.tracking_type == Product.TRACKING_SERIAL:
                # Decrease from source
                InventoryService._decrease_balance_and_lot(balance=bal, inventory_lot=lot, quantity=1)
                
                # Move serial lot to destination warehouse
                lot.warehouse = destination_warehouse
                lot.condition_status = InventoryLot.STATUS_ACTIVE
                lot.save(update_fields=['warehouse', 'condition_status', 'updated_at'])
                
                # Increase at destination
                dest_balance = InventoryService._increase_balance_and_lot(
                    warehouse=destination_warehouse,
                    product=product,
                    inventory_lot=lot,
                    quantity=1,
                    increment_lot=False
                )
                
                InventoryService._register_movement(
                    movement_type=StockMovement.MOVEMENT_ASSIGNMENT,
                    product=product,
                    quantity=1,
                    source_warehouse=source_warehouse,
                    destination_warehouse=destination_warehouse,
                    inventory_lot=lot,
                    reference=reference,
                    notes=f'SERIAL {lot.serial_number}',
                    balance_after_source=bal.quantity_available,
                    balance_after_destination=dest_balance.quantity_available,
                    user=user
                )
                allocations.append({'serial_number': lot.serial_number, 'quantity': 1})
                remaining -= 1
            else:
                # LOT or NONE tracking
                tech_lot = None
                tech_lot_created = False
                if lot is not None:
                    tech_lot, tech_lot_created = InventoryLot.objects.get_or_create(
                        product=product,
                        warehouse=destination_warehouse,
                        lot_code=lot.lot_code,
                        defaults={
                            'quantity': take,
                            'supply_date': lot.supply_date,
                            'mac_1': lot.mac_1,
                            'mac_2': lot.mac_2,
                            'condition_status': lot.condition_status,
                        },
                    )
                    if not tech_lot_created:
                        tech_lot = InventoryLot.objects.select_for_update().get(pk=tech_lot.pk)
                        tech_lot.quantity += take
                        tech_lot.save(update_fields=['quantity', 'updated_at'])
                        tech_lot.refresh_from_db()
                
                # Decrease from source
                InventoryService._decrease_balance_and_lot(balance=bal, inventory_lot=lot, quantity=take)
                
                # Increase at destination
                dest_balance = InventoryService._increase_balance_and_lot(
                    warehouse=destination_warehouse,
                    product=product,
                    inventory_lot=tech_lot,
                    quantity=take,
                    increment_lot=False
                )
                
                InventoryService._register_movement(
                    movement_type=StockMovement.MOVEMENT_ASSIGNMENT,
                    product=product,
                    quantity=take,
                    source_warehouse=source_warehouse,
                    destination_warehouse=destination_warehouse,
                    inventory_lot=lot,
                    reference=reference,
                    notes='FIFO allocation',
                    balance_after_source=bal.quantity_available,
                    balance_after_destination=dest_balance.quantity_available,
                    user=user
                )
                allocations.append({
                    'lot_code': lot.lot_code if lot else None,
                    'quantity': take,
                    'supply_date': lot.supply_date if lot else None
                })
                remaining -= take
                
        return allocations

        raise ValidationError('Unsupported tracking type.')

    @staticmethod
    @transaction.atomic
    def transfer_stock(*, source_warehouse, destination_warehouse, product, quantity, serial_number=None, reference='', movement_type=StockMovement.MOVEMENT_TRANSFER, lot_condition_status=None, user=None, return_movements=False):
        if source_warehouse.pk == destination_warehouse.pk:
            raise ValidationError('Source and destination warehouses must be different.')
            
        balances = InventoryService.select_fifo_stock(
            warehouse=source_warehouse,
            product=product,
            quantity=quantity,
            serial_number=serial_number
        )
        
        remaining = quantity
        allocations = []
        movements = []
        
        for bal in balances:
            if remaining <= 0:
                break
            take = min(bal.quantity_available, remaining)
            lot = bal.inventory_lot
            
            # Validate rules
            InventoryService._validate_tracking_rules(
                product=product,
                inventory_lot=lot,
                quantity=take,
                serial_number=serial_number,
                warehouse=source_warehouse,
                checking_source=True
            )
            
            if product.tracking_type == Product.TRACKING_SERIAL:
                # Decrease from source
                InventoryService._decrease_balance_and_lot(balance=bal, inventory_lot=lot, quantity=1)
                
                # Move serial lot to destination warehouse
                lot.warehouse = destination_warehouse
                if lot_condition_status:
                    lot.condition_status = lot_condition_status
                lot.save(update_fields=['warehouse', 'condition_status', 'updated_at'])
                
                # Increase at destination
                dest_balance = InventoryService._increase_balance_and_lot(
                    warehouse=destination_warehouse,
                    product=product,
                    inventory_lot=lot,
                    quantity=1,
                    increment_lot=False
                )
                
                mov = InventoryService._register_movement(
                    movement_type=movement_type,
                    product=product,
                    quantity=1,
                    source_warehouse=source_warehouse,
                    destination_warehouse=destination_warehouse,
                    inventory_lot=lot,
                    reference=reference,
                    notes=f'SERIAL {lot.serial_number}',
                    balance_after_source=bal.quantity_available,
                    balance_after_destination=dest_balance.quantity_available,
                    user=user
                )
                movements.append(mov)
                allocations.append({'serial_number': lot.serial_number, 'quantity': 1})
                remaining -= 1
            else:
                # LOT or NONE tracking
                dest_lot = None
                dest_lot_created = False
                if lot is not None:
                    dest_lot, dest_lot_created = InventoryLot.objects.get_or_create(
                        product=product,
                        warehouse=destination_warehouse,
                        lot_code=lot.lot_code,
                        defaults={
                            'quantity': take,
                            'supply_date': lot.supply_date,
                            'mac_1': lot.mac_1,
                            'mac_2': lot.mac_2,
                            'condition_status': lot_condition_status or lot.condition_status,
                        },
                    )
                    if not dest_lot_created:
                        dest_lot = InventoryLot.objects.select_for_update().get(pk=dest_lot.pk)
                        dest_lot.quantity += take
                        if lot_condition_status and dest_lot.condition_status != lot_condition_status:
                            dest_lot.condition_status = lot_condition_status
                        if dest_lot.supply_date > lot.supply_date:
                            dest_lot.supply_date = lot.supply_date
                        dest_lot.save(update_fields=['quantity', 'condition_status', 'supply_date', 'updated_at'])
                        dest_lot.refresh_from_db()
                
                # Decrease from source
                InventoryService._decrease_balance_and_lot(balance=bal, inventory_lot=lot, quantity=take)
                
                # Increase at destination
                dest_balance = InventoryService._increase_balance_and_lot(
                    warehouse=destination_warehouse,
                    product=product,
                    inventory_lot=dest_lot,
                    quantity=take,
                    increment_lot=False
                )
                
                mov = InventoryService._register_movement(
                    movement_type=movement_type,
                    product=product,
                    quantity=take,
                    source_warehouse=source_warehouse,
                    destination_warehouse=destination_warehouse,
                    inventory_lot=lot,
                    reference=reference,
                    notes='Transfer stock',
                    balance_after_source=bal.quantity_available,
                    balance_after_destination=dest_balance.quantity_available,
                    user=user
                )
                movements.append(mov)
                allocations.append({
                    'lot_code': lot.lot_code if lot else None,
                    'quantity': take,
                    'supply_date': lot.supply_date if lot else None
                })
                remaining -= take
                
        if return_movements:
            return allocations, movements
        return allocations

        raise ValidationError('Unsupported tracking type.')

    @staticmethod
    @transaction.atomic
    def return_stock(*, source_warehouse, destination_warehouse, product, quantity, serial_number=None, reference='', movement_type=StockMovement.MOVEMENT_RETURN, lot_condition_status=None, user=None):
        return InventoryService.transfer_stock(
            source_warehouse=source_warehouse,
            destination_warehouse=destination_warehouse,
            product=product,
            quantity=quantity,
            serial_number=serial_number,
            reference=reference,
            movement_type=movement_type,
            lot_condition_status=lot_condition_status,
            user=user,
        )

    @staticmethod
    @transaction.atomic
    def consume_stock(*, warehouse, product, quantity, serial_number=None, reference='', user=None, return_movements=False):
        balances = InventoryService.select_fifo_stock(
            warehouse=warehouse,
            product=product,
            quantity=quantity,
            serial_number=serial_number
        )
        
        remaining = quantity
        allocations = []
        movements = []
        
        for bal in balances:
            if remaining <= 0:
                break
            take = min(bal.quantity_available, remaining)
            lot = bal.inventory_lot
            
            # Validate rules
            InventoryService._validate_tracking_rules(
                product=product,
                inventory_lot=lot,
                quantity=take,
                serial_number=serial_number,
                warehouse=warehouse,
                checking_source=True
            )
            
            if product.tracking_type == Product.TRACKING_SERIAL:
                # Decrease from source
                InventoryService._decrease_balance_and_lot(balance=bal, inventory_lot=lot, quantity=1)
                
                mov = InventoryService._register_movement(
                    movement_type=StockMovement.MOVEMENT_CONSUMPTION,
                    product=product,
                    quantity=1,
                    source_warehouse=warehouse,
                    inventory_lot=lot,
                    reference=reference,
                    notes=f'SERIAL {lot.serial_number}',
                    balance_after_source=bal.quantity_available,
                    user=user
                )
                movements.append(mov)
                allocations.append({'serial_number': lot.serial_number, 'quantity': 1})
                remaining -= 1
            else:
                # LOT or NONE tracking
                InventoryService._decrease_balance_and_lot(balance=bal, inventory_lot=lot, quantity=take)
                
                mov = InventoryService._register_movement(
                    movement_type=StockMovement.MOVEMENT_CONSUMPTION,
                    product=product,
                    quantity=take,
                    source_warehouse=warehouse,
                    inventory_lot=lot,
                    reference=reference,
                    notes='Consumption',
                    balance_after_source=bal.quantity_available,
                    user=user
                )
                movements.append(mov)
                allocations.append({
                    'lot_code': lot.lot_code if lot else None,
                    'quantity': take,
                    'supply_date': lot.supply_date if lot else None
                })
                remaining -= take
                
        if return_movements:
            return allocations, movements
        return allocations

        raise ValidationError('Unsupported tracking type.')

    @staticmethod
    def get_mb51_report_items(filters):
        """
        Generates SAP MB51 layout items by virtually splitting transfer movements.
        """
        qs = StockMovement.objects.select_related(
            'product__category',
            'product__unit_of_measure',
            'inventory_lot',
            'source_warehouse',
            'destination_warehouse',
            'user',
            'technician',
            'squad',
        ).all()

        # Apply basic filters
        if 'sku' in filters:
            qs = qs.filter(product__sku__icontains=filters['sku'])
        if 'warehouse_code' in filters:
            wc = filters['warehouse_code']
            qs = qs.filter(Q(source_warehouse__code=wc) | Q(destination_warehouse__code=wc))
        if 'movement_type' in filters:
            qs = qs.filter(movement_type=filters['movement_type'])
        if 'start_date' in filters:
            qs = qs.filter(created_at__date__gte=filters['start_date'])
        if 'end_date' in filters:
            qs = qs.filter(created_at__date__lte=filters['end_date'])

        # Split transfer rows or single warehouse rows into report records
        report_items = []
        for move in qs.order_by('-created_at', '-id'):
            # Basic properties
            base_item = {
                'movement_number': move.id,
                'movement_date': move.created_at,
                'posting_date': move.created_at,
                'sku': move.product.sku,
                'product_name': move.product.name,
                'category': move.product.category.name if move.product.category else 'N/A',
                'unit_of_measure': move.product.unit_of_measure.abbreviation if move.product.unit_of_measure else 'Und',
                'tracking_type': move.product.tracking_type,
                'lot': move.inventory_lot.lot_code if move.inventory_lot else 'N/A',
                'serial_number': move.inventory_lot.serial_number if move.inventory_lot else 'N/A',
                'mac_1': move.inventory_lot.mac_1 if move.inventory_lot else '',
                'mac_2': move.inventory_lot.mac_2 if move.inventory_lot else '',
                'source_warehouse': move.source_warehouse.code if move.source_warehouse else 'N/A',
                'destination_warehouse': move.destination_warehouse.code if move.destination_warehouse else 'N/A',
                'technician': move.technician.username if move.technician else 'N/A',
                'squad': move.squad.name if move.squad else 'N/A',
                'movement_type': move.movement_type,
                'document': move.reference,
                'external_reference': move.reference,
                'user': move.user.username if move.user else 'N/A',
                'notes': move.notes,
            }

            # If it's a transfer (both warehouses set)
            if move.source_warehouse and move.destination_warehouse:
                # 1. Exit line (source)
                exit_item = base_item.copy()
                exit_item['warehouse'] = move.source_warehouse.code
                exit_item['quantity_in'] = 0
                exit_item['quantity_out'] = move.quantity
                exit_item['quantity_signed'] = -move.quantity
                exit_item['balance_after'] = move.balance_after_source
                report_items.append(exit_item)

                # 2. Entry line (destination)
                entry_item = base_item.copy()
                entry_item['warehouse'] = move.destination_warehouse.code
                entry_item['quantity_in'] = move.quantity
                entry_item['quantity_out'] = 0
                entry_item['quantity_signed'] = move.quantity
                entry_item['balance_after'] = move.balance_after_destination
                report_items.append(entry_item)

            elif move.destination_warehouse:
                # Entry only (eg. ENTRY / INITIAL_STOCK)
                entry_item = base_item.copy()
                entry_item['warehouse'] = move.destination_warehouse.code
                entry_item['quantity_in'] = move.quantity
                entry_item['quantity_out'] = 0
                entry_item['quantity_signed'] = move.quantity
                entry_item['balance_after'] = move.balance_after_destination
                report_items.append(entry_item)

            elif move.source_warehouse:
                # Exit only (eg. CONSUMPTION)
                exit_item = base_item.copy()
                exit_item['warehouse'] = move.source_warehouse.code
                exit_item['quantity_in'] = 0
                exit_item['quantity_out'] = move.quantity
                exit_item['quantity_signed'] = -move.quantity
                exit_item['balance_after'] = move.balance_after_source
                report_items.append(exit_item)

        return report_items

    @staticmethod
    def export_mb51_to_excel(report_items):
        """
        Exports the MB51 report items to an Excel sheet.
        """
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Reporte MB51 SAP"

        headers = [
            "Nº Movimiento", "Fecha", "Fecha Contab.", "SKU", "Producto", "Categoría",
            "UOM", "Trazabilidad", "Lote", "Nº Serie", "MAC 1", "MAC 2", "Almacén",
            "Almacén Origen", "Almacén Destino", "Técnico", "Cuadrilla", "Tipo Mov.",
            "Cant. Entrada", "Cant. Salida", "Cant. Firmada", "Saldo Posterior",
            "Documento", "Observaciones", "Usuario"
        ]
        ws.append(headers)

        for item in report_items:
            row = [
                item['movement_number'],
                item['movement_date'].strftime('%Y-%m-%d %H:%M') if isinstance(item['movement_date'], datetime.datetime) else str(item['movement_date']),
                item['posting_date'].strftime('%Y-%m-%d %H:%M') if isinstance(item['posting_date'], datetime.datetime) else str(item['posting_date']),
                item['sku'],
                item['product_name'],
                item['category'],
                item['unit_of_measure'],
                item['tracking_type'],
                item['lot'],
                item['serial_number'],
                item['mac_1'],
                item['mac_2'],
                item.get('warehouse', 'N/A'),
                item['source_warehouse'],
                item['destination_warehouse'],
                item['technician'],
                item['squad'],
                item['movement_type'],
                item['quantity_in'],
                item['quantity_out'],
                item['quantity_signed'],
                item['balance_after'],
                item['document'],
                item['notes'],
                item['user']
            ]
            ws.append(row)

        output = BytesIO()
        wb.save(output)
        output.seek(0)
        return output


class InventoryImportService:
    HEADER_MAPPINGS = {
        'sku': ['sku', 'material', 'codigo_material', 'cod_material', 'código', 'código material'],
        'product_name': ['product_name', 'name', 'nombre', 'descripcion', 'descripción', 'texto_breve_material', 'texto breve de material'],
        'serial_number': ['serial_number', 'serie', 'numero_serie', 'número de serie', 'nº de serie', 'serial'],
        'lot_code': ['lot_code', 'lote', 'código de lote', 'cod_lote'],
        'quantity': ['quantity', 'cantidad', 'stock', 'libre utilización', 'libre utiliz.', 'cant.'],
        'warehouse_code': ['warehouse_code', 'almacen', 'almacén', 'centro', 'almacen_destino', 'almacén destino'],
        'received_date': ['received_date', 'fecha_ingreso', 'fecha_recepcion', 'fecha_recepción', 'fecha', 'fecha de documento', 'fecha de contabilización'],
        'expiration_date': ['expiration_date', 'fecha_expiracion', 'fecha_expiración', 'vencimiento', 'fecha de vencimiento', 'expiracion', 'vencimiento'],
        'mac_1': ['mac_1', 'mac', 'mac_address', 'dirección mac', 'mac 1', 'mac address'],
        'mac_2': ['mac_2', 'mac 2', 'mac2'],
        'category': ['category', 'categoria', 'categoría'],
        'unit_of_measure': ['unit_of_measure', 'unidad_medida', 'unidad de medida', 'uom', 'unidad', 'abbreviation'],
        'movement_type': ['movement_type', 'tipo_movimiento', 'tipo de movimiento', 'clase de movimiento', 'cl.mov.']
    }

    @staticmethod
    def parse_date(val):
        if not val:
            return None
        if isinstance(val, (datetime.date, datetime.datetime)):
            return val if isinstance(val, datetime.date) else val.date()
        val_str = str(val).strip()
        for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%m/%d/%Y', '%Y/%m/%d %H:%M:%S', '%Y-%m-%d %H:%M:%S'):
            try:
                return datetime.datetime.strptime(val_str, fmt).date()
            except ValueError:
                continue
        try:
            days = int(float(val_str))
            if days > 0:
                return datetime.date(1899, 12, 30) + datetime.timedelta(days=days)
        except ValueError:
            pass
        return None

    @staticmethod
    def _read_rows(file_path, sheet_name=None):
        """Reads rows from Excel or CSV"""
        if file_path.endswith('.xlsx'):
            wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
            sheet = wb[sheet_name] if sheet_name else wb.active
            for r in sheet.iter_rows(values_only=True):
                yield [str(x).strip() if x is not None else '' for x in r]
        else:
            with open(file_path, mode='r', encoding='utf-8') as f:
                reader = csv.reader(f)
                for r in reader:
                    yield r

    @staticmethod
    def find_header_row_and_mapping(file_path, sheet_name=None):
        """
        Scans first 10 rows to find header and return (row_index, mapping)
        """
        rows = list(InventoryImportService._read_rows(file_path, sheet_name))
        for idx, row in enumerate(rows[:10]):
            mapping = {}
            for col_idx, cell in enumerate(row):
                cell_clean = str(cell).strip().lower()
                for field, variations in InventoryImportService.HEADER_MAPPINGS.items():
                    if cell_clean in variations:
                        mapping[field] = col_idx
                        break
            # If we matched at least 2 columns, it is likely the header row
            if len(mapping) >= 2:
                return idx, mapping
        return None, {}

    @staticmethod
    def classify_sheet(mapping):
        """
        Classifies sheet based on mapped columns
        """
        if 'serial_number' in mapping:
            return 'IQ09'  # Seriados
        if 'movement_type' in mapping:
            return 'MB51'  # Movimientos
        if 'sku' in mapping and 'quantity' in mapping:
            return 'MB52'  # Existencias
        return 'GENERIC'

    @staticmethod
    @transaction.atomic
    def analyze_file(import_batch, file_path):
        import_batch.status = InventoryImportBatch.STATUS_DRAFT
        import_batch.save()

        # If Excel, extract sheets
        sheets_info = []
        if file_path.endswith('.xlsx'):
            wb = openpyxl.load_workbook(file_path, read_only=True)
            sheets = wb.sheetnames
            for sheet in sheets:
                header_idx, mapping = InventoryImportService.find_header_row_and_mapping(file_path, sheet)
                sheet_type = InventoryImportService.classify_sheet(mapping) if header_idx is not None else 'UNRECOGNIZED'
                sheets_info.append({
                    'sheet_name': sheet,
                    'type': sheet_type,
                    'mapped_columns': list(mapping.keys()),
                    'header_row': header_idx
                })
        else:
            header_idx, mapping = InventoryImportService.find_header_row_and_mapping(file_path)
            sheet_type = InventoryImportService.classify_sheet(mapping) if header_idx is not None else 'UNRECOGNIZED'
            sheets_info.append({
                'sheet_name': 'CSV_Root',
                'type': sheet_type,
                'mapped_columns': list(mapping.keys()),
                'header_row': header_idx
            })

        import_batch.observations = json.dumps({'sheets': sheets_info})
        import_batch.save()
        return sheets_info

    @staticmethod
    @transaction.atomic
    def validate_batch(import_batch, file_path):
        import_batch.status = InventoryImportBatch.STATUS_VALIDATING
        import_batch.save()
        
        # Clear previous errors
        import_batch.errors.all().delete()

        # Parse observations
        sheets_info = json.loads(import_batch.observations or '{}').get('sheets', [])
        
        total_rows = 0
        correct_rows = 0
        error_rows = 0
        
        # Collect serial numbers inside the file to validate file-level duplicate serials
        seen_serials = set()

        for sheet_meta in sheets_info:
            sheet_name = sheet_meta['sheet_name']
            header_row = sheet_meta['header_row']
            sheet_type = sheet_meta['type']
            
            if header_row is None or sheet_type == 'UNRECOGNIZED':
                continue
            
            # Get mapping
            _, mapping = InventoryImportService.find_header_row_and_mapping(file_path, sheet_name)
            
            # Read rows
            all_rows = list(InventoryImportService._read_rows(file_path, sheet_name))
            data_rows = all_rows[header_row + 1:]
            
            for offset_idx, row in enumerate(data_rows):
                row_number = header_row + 2 + offset_idx
                total_rows += 1
                
                # Extract fields
                def get_val(field):
                    idx = mapping.get(field)
                    if idx is not None and idx < len(row):
                        return str(row[idx]).strip()
                    return ''
                
                sku = get_val('sku')
                name = get_val('product_name')
                serial = get_val('serial_number')
                lot = get_val('lot_code')
                qty_str = get_val('quantity')
                mac1 = get_val('mac_1')
                mac2 = get_val('mac_2')
                wh_code = get_val('warehouse_code')
                rec_date_str = get_val('received_date')
                exp_date_str = get_val('expiration_date')
                cat_code = get_val('category')
                uom_code = get_val('unit_of_measure')

                # Log original data
                orig_data_dict = {f: get_val(f) for f in mapping.keys()}
                orig_data_json = json.dumps(orig_data_dict)

                row_errors = []

                # 1. SKU Validation
                if not sku:
                    row_errors.append(('sku', 'SKU/Material is required.'))
                
                # Check if product type/tracking is valid
                product = Product.objects.filter(sku=sku).first()
                
                # 2. Quantity Validation
                quantity = 1
                if qty_str:
                    try:
                        quantity = int(float(qty_str))
                        if quantity <= 0:
                            row_errors.append(('quantity', 'Quantity must be greater than zero.'))
                    except ValueError:
                        row_errors.append(('quantity', f'Invalid quantity: {qty_str}.'))
                elif not serial:
                    row_errors.append(('quantity', 'Quantity is required.'))

                # 3. Tracking rules validation
                if product:
                    tracking_type = product.tracking_type
                else:
                    # If product does not exist, infer tracking type based on columns
                    if serial:
                        tracking_type = Product.TRACKING_SERIAL
                    elif lot:
                        tracking_type = Product.TRACKING_LOT
                    else:
                        tracking_type = Product.TRACKING_NONE
                
                if tracking_type == Product.TRACKING_SERIAL:
                    if not serial:
                        row_errors.append(('serial_number', 'Serial number is required for SERIAL tracked products.'))
                    else:
                        # Check unique serial in DB
                        if InventoryLot.objects.filter(serial_number=serial).exists():
                            row_errors.append(('serial_number', f'Serial number {serial} already exists in the database.'))
                        # Check unique serial in file
                        if serial in seen_serials:
                            row_errors.append(('serial_number', f'Duplicate serial number {serial} found in the file.'))
                        seen_serials.add(serial)
                    
                    if quantity != 1:
                        row_errors.append(('quantity', 'Quantity must be exactly 1 for SERIAL products.'))

                elif tracking_type == Product.TRACKING_LOT:
                    if not lot:
                        row_errors.append(('lot_code', 'Lot code is required for LOT tracked products.'))

                # 4. Dates
                rec_date = None
                if rec_date_str:
                    rec_date = InventoryImportService.parse_date(rec_date_str)
                    if not rec_date:
                        row_errors.append(('received_date', f'Invalid received date: {rec_date_str}.'))
                
                exp_date = None
                if exp_date_str:
                    exp_date = InventoryImportService.parse_date(exp_date_str)
                    if not exp_date:
                        row_errors.append(('expiration_date', f'Invalid expiration date: {exp_date_str}.'))

                # Check if product requires expiration date
                if product and product.requires_expiration_date and not exp_date:
                    row_errors.append(('expiration_date', 'Expiration date is required for this product.'))

                # Write errors if any
                if row_errors:
                    error_rows += 1
                    for field, msg in row_errors:
                        InventoryImportError.objects.create(
                            import_batch=import_batch,
                            row_number=row_number,
                            sheet_name=sheet_name,
                            error_field=field,
                            error_message=msg,
                            original_data=orig_data_json
                        )
                else:
                    correct_rows += 1

        import_batch.total_rows = total_rows
        import_batch.correct_rows = correct_rows
        import_batch.error_rows = error_rows
        import_batch.status = InventoryImportBatch.STATUS_VALIDATED if error_rows == 0 else InventoryImportBatch.STATUS_COMPLETED_WITH_ERRORS
        import_batch.save()
        return import_batch

    @staticmethod
    @transaction.atomic
    def confirm_batch(import_batch, file_path, user):
        if import_batch.status not in (InventoryImportBatch.STATUS_VALIDATED, InventoryImportBatch.STATUS_COMPLETED_WITH_ERRORS):
            raise ValidationError('Batch must be in VALIDATED or COMPLETED_WITH_ERRORS status to confirm.')

        import_batch.status = InventoryImportBatch.STATUS_PROCESSING
        import_batch.save()

        # Seed/Ensure default Unit of Measure
        default_uom, _ = UnitOfMeasure.objects.get_or_create(
            code='UNIT',
            defaults={
                'name': 'Unidad',
                'abbreviation': 'Und'
            }
        )

        # Ensure Central Warehouse
        central_warehouse = InventoryService.ensure_central_warehouse()

        try:
            sheets_info = json.loads(import_batch.observations or '{}').get('sheets', [])
            
            for sheet_meta in sheets_info:
                sheet_name = sheet_meta['sheet_name']
                header_row = sheet_meta['header_row']
                sheet_type = sheet_meta['type']
                
                if header_row is None or sheet_type == 'UNRECOGNIZED':
                    continue
                
                _, mapping = InventoryImportService.find_header_row_and_mapping(file_path, sheet_name)
                all_rows = list(InventoryImportService._read_rows(file_path, sheet_name))
                data_rows = all_rows[header_row + 1:]
                
                # Check if there were any errors logged for this sheet in previous step
                # (If errors exist, we skip row creation for safety or let it proceed? The prompt says "No debe quedar inventario cargado parcialmente si ocurre un error". Rollback does that naturally).
                for offset_idx, row in enumerate(data_rows):
                    row_number = header_row + 2 + offset_idx
                    
                    # If row has error in DB, skip/abort depending on user policy
                    # We will abort the entire transaction if any error was logged for this row to maintain atomicity.
                    if import_batch.errors.filter(row_number=row_number, sheet_name=sheet_name).exists():
                        raise ValidationError(f'Cannot confirm batch: error exists at sheet {sheet_name} row {row_number}.')

                    # Extract fields
                    def get_val(field):
                        idx = mapping.get(field)
                        if idx is not None and idx < len(row):
                            return str(row[idx]).strip()
                        return ''
                    
                    sku = get_val('sku')
                    name = get_val('product_name')
                    serial = get_val('serial_number')
                    lot_code = get_val('lot_code')
                    qty_str = get_val('quantity')
                    mac1 = get_val('mac_1')
                    mac2 = get_val('mac_2')
                    wh_code = get_val('warehouse_code')
                    rec_date_str = get_val('received_date')
                    exp_date_str = get_val('expiration_date')
                    cat_code = get_val('category')
                    uom_code = get_val('unit_of_measure')

                    # 1. Resolve Category
                    category = None
                    if cat_code:
                        category, _ = ProductCategory.objects.get_or_create(
                            code=cat_code.upper().replace(' ', '_'),
                            defaults={'name': cat_code}
                        )

                    # 2. Resolve Unit Of Measure
                    uom = default_uom
                    if uom_code:
                        uom, _ = UnitOfMeasure.objects.get_or_create(
                            code=uom_code.upper().replace(' ', '_'),
                            defaults={'name': uom_code, 'abbreviation': uom_code[:10]}
                        )

                    # 3. Create or Update Product
                    # Infer tracking type
                    if serial:
                        tracking_type = Product.TRACKING_SERIAL
                    elif lot_code:
                        tracking_type = Product.TRACKING_LOT
                    else:
                        tracking_type = Product.TRACKING_NONE

                    product, created = Product.objects.get_or_create(
                        sku=sku,
                        defaults={
                            'name': name or f'Product {sku}',
                            'product_type': Product.TYPE_EQUIPMENT if serial else Product.TYPE_MATERIAL,
                            'tracking_type': tracking_type,
                            'category': category,
                            'unit_of_measure': uom,
                            'is_active': True
                        }
                    )
                    
                    # Update fields if not created
                    if not created:
                        updated_fields = []
                        if category and product.category != category:
                            product.category = category
                            updated_fields.append('category')
                        if uom and product.unit_of_measure != uom:
                            product.unit_of_measure = uom
                            updated_fields.append('unit_of_measure')
                        if name and product.name != name:
                            product.name = name
                            updated_fields.append('name')
                        if updated_fields:
                            product.save(update_fields=updated_fields)

                    # 4. Resolve Warehouse
                    warehouse = central_warehouse
                    if wh_code:
                        warehouse, _ = Warehouse.objects.get_or_create(
                            code=wh_code,
                            defaults={
                                'name': f'Almacén {wh_code}',
                                'warehouse_type': Warehouse.TYPE_TECHNICIAN if wh_code.startswith('TECH') else Warehouse.TYPE_CENTRAL,
                                'is_active': True
                            }
                        )

                    # 5. Resolve Dates
                    rec_date = InventoryImportService.parse_date(rec_date_str) or timezone.now().date()
                    exp_date = InventoryImportService.parse_date(exp_date_str)

                    # 6. Parse Quantity
                    quantity = 1
                    if qty_str:
                        quantity = int(float(qty_str))

                    # 7. Create Inventory Lot and entry movement
                    # This triggers increase balance and movement
                    lot = None
                    if product.tracking_type == Product.TRACKING_SERIAL:
                        # Check unique serial to prevent duplicates
                        if InventoryLot.objects.filter(product=product, serial_number=serial).exists():
                            raise ValidationError(f'Serial {serial} already exists.')
                        lot = InventoryLot.objects.create(
                            product=product,
                            warehouse=warehouse,
                            serial_number=serial,
                            mac_1=mac1,
                            mac_2=mac2,
                            supply_date=rec_date,
                            quantity=1
                        )
                        bal = InventoryService._increase_balance_and_lot(
                            warehouse=warehouse,
                            product=product,
                            inventory_lot=lot,
                            quantity=1
                        )
                        InventoryService._register_movement(
                            movement_type=StockMovement.MOVEMENT_ENTRY,
                            product=product,
                            quantity=1,
                            destination_warehouse=warehouse,
                            inventory_lot=lot,
                            reference=import_batch.import_number,
                            notes=f'Carga inicial importación {import_batch.import_number}',
                            balance_after_destination=bal.quantity_available,
                            user=user
                        )
                    else:
                        # LOT or NONE
                        lot_code_resolved = lot_code if lot_code else f'GEN-{product.sku}-{rec_date.isoformat()}'
                        lot, lot_created = InventoryLot.objects.get_or_create(
                            product=product,
                            warehouse=warehouse,
                            lot_code=lot_code_resolved,
                            defaults={
                                'quantity': quantity,
                                'supply_date': rec_date,
                                'mac_1': mac1,
                                'mac_2': mac2,
                            }
                        )
                        if not lot_created:
                            lot = InventoryLot.objects.select_for_update().get(pk=lot.pk)
                            lot.supply_date = min(lot.supply_date, rec_date)
                            lot.save(update_fields=['supply_date', 'updated_at'])
                            
                        bal = InventoryService._increase_balance_and_lot(
                            warehouse=warehouse,
                            product=product,
                            inventory_lot=lot,
                            quantity=quantity,
                            increment_lot=not lot_created
                        )
                        InventoryService._register_movement(
                            movement_type=StockMovement.MOVEMENT_ENTRY,
                            product=product,
                            quantity=quantity,
                            destination_warehouse=warehouse,
                            inventory_lot=lot,
                            reference=import_batch.import_number,
                            notes=f'Carga inicial importación {import_batch.import_number}',
                            balance_after_destination=bal.quantity_available,
                            user=user
                        )

            import_batch.status = InventoryImportBatch.STATUS_COMPLETED
            import_batch.end_date = timezone.now()
            import_batch.save()
            return import_batch

        except Exception as e:
            import_batch.status = InventoryImportBatch.STATUS_FAILED
            import_batch.observations = f'Rollback triggered due to error: {str(e)}'
            import_batch.save()
            raise e


class InventoryReversalService:
    @staticmethod
    @transaction.atomic
    def reverse_consumption_movement(stock_movement, supervisor, reason="Reversal by supervisor"):
        """
        Reverts a given CONSUMPTION StockMovement, returning the stock to the
        source warehouse and lot. Logs a REVERSAL movement.
        """
        # Row-lock the movement
        movement = StockMovement.objects.select_for_update().select_related('product', 'inventory_lot', 'source_warehouse').get(pk=stock_movement.pk)
        
        if movement.movement_type != StockMovement.MOVEMENT_CONSUMPTION:
            raise ValidationError("Only CONSUMPTION movements can be reversed.")
            
        warehouse = movement.source_warehouse
        product = movement.product
        lot = movement.inventory_lot
        quantity = movement.quantity
        
        if not warehouse:
            raise ValidationError("Cannot revert consumption movement without a source warehouse.")
            
        # Increase the stock balance and lot quantity back
        balance = InventoryService._increase_balance_and_lot(
            warehouse=warehouse,
            product=product,
            inventory_lot=lot,
            quantity=quantity,
            increment_lot=True
        )
        
        # Register a REVERSAL stock movement
        reversal_mov = StockMovement.objects.create(
            product=product,
            inventory_lot=lot,
            source_warehouse=None,
            destination_warehouse=warehouse,
            movement_type=StockMovement.MOVEMENT_REVERSAL,
            quantity=quantity,
            reference=movement.reference,
            notes=f"Reversal of movement #{movement.id}. Reason: {reason}",
            user=supervisor,
            technician=movement.technician,
            squad=movement.squad,
            balance_after_destination=balance.quantity_available,
            reversed_movement=movement,
            reference_type='SERVICE_REPORT_MATERIAL',
            reason=reason,
            created_by=supervisor
        )
        return reversal_mov


class InventoryOutputInvoiceService:
    @staticmethod
    def _log_action(invoice, user, action, old_value=None, new_value=None, reason=None):
        return InventoryOutputInvoiceLog.objects.create(
            invoice=invoice,
            changed_by=user,
            action=action,
            old_value=old_value,
            new_value=new_value,
            reason=reason
        )

    @staticmethod
    def get_destination_warehouse(invoice):
        if invoice.destination_type == InventoryOutputInvoice.DEST_TECHNICIAN:
            if not invoice.technician:
                raise ValidationError('Technician is required for technician destination type.')
            profile = getattr(invoice.technician, 'squad_profile', None)
            squad = profile.squad if profile else None
            return InventoryService.ensure_technician_warehouse(invoice.technician, squad)
        elif invoice.destination_type == InventoryOutputInvoice.DEST_SQUAD:
            if not invoice.squad:
                raise ValidationError('Squad is required for squad destination type.')
            warehouse = Warehouse.objects.filter(squad=invoice.squad, is_active=True).first()
            if not warehouse:
                tech_member = invoice.squad.members.filter(role=UserSquad.ROLE_TECHNICIAN).first()
                if tech_member:
                    return InventoryService.ensure_technician_warehouse(tech_member.user, invoice.squad)
                else:
                    raise ValidationError(f'No active warehouse found for squad {invoice.squad.name}.')
            return warehouse
        else:
            raise ValidationError('Invalid destination type.')

    @staticmethod
    def _transfer_item_stock(invoice, item, user):
        source = invoice.source_warehouse
        destination = InventoryOutputInvoiceService.get_destination_warehouse(invoice)
        product = item.product
        
        if product.tracking_type == Product.TRACKING_SERIAL:
            if not item.serial_number:
                raise ValidationError(f"Serial number is required for serial product {product.sku}.")
            if item.quantity != 1:
                raise ValidationError("Quantity for serial product must be 1.")
            
            bal = InventoryService.select_fifo_stock(
                warehouse=source,
                product=product,
                quantity=1,
                serial_number=item.serial_number
            )
            if not bal:
                raise ValidationError(f"Serial number {item.serial_number} is not available in source warehouse.")
            
            lot = bal[0].inventory_lot
            if item.mac_address_1 or item.mac_address_2:
                if item.mac_address_1:
                    lot.mac_1 = item.mac_address_1
                if item.mac_address_2:
                    lot.mac_2 = item.mac_address_2
                lot.save(update_fields=['mac_1', 'mac_2', 'updated_at'])
            
            allocations, movements = InventoryService.transfer_stock(
                source_warehouse=source,
                destination_warehouse=destination,
                product=product,
                quantity=1,
                serial_number=item.serial_number,
                reference=invoice.invoice_number,
                movement_type=StockMovement.MOVEMENT_ASSIGNMENT,
                user=user,
                return_movements=True
            )
            if movements:
                item.stock_movement = movements[0]
                item.save(update_fields=['stock_movement'])
        else:
            InventoryService.select_fifo_stock(
                warehouse=source,
                product=product,
                quantity=item.quantity
            )
            allocations, movements = InventoryService.transfer_stock(
                source_warehouse=source,
                destination_warehouse=destination,
                product=product,
                quantity=item.quantity,
                reference=invoice.invoice_number,
                movement_type=StockMovement.MOVEMENT_ASSIGNMENT,
                user=user,
                return_movements=True
            )
            if movements:
                item.stock_movement = movements[0]
                item.save(update_fields=['stock_movement'])

    @staticmethod
    def _revert_item_stock(invoice, item, user):
        if not item.stock_movement:
            return
            
        source = invoice.source_warehouse
        destination = InventoryOutputInvoiceService.get_destination_warehouse(invoice)
        product = item.product
        serial_number = item.serial_number if product.tracking_type == Product.TRACKING_SERIAL else None
        
        allocations, movements = InventoryService.transfer_stock(
            source_warehouse=destination,
            destination_warehouse=source,
            product=product,
            quantity=item.quantity,
            serial_number=serial_number,
            reference=invoice.invoice_number,
            movement_type=StockMovement.MOVEMENT_REVERSAL,
            user=user,
            return_movements=True
        )
        
        if movements and item.stock_movement:
            orig_mov = item.stock_movement
            orig_mov = StockMovement.objects.select_for_update().get(pk=orig_mov.pk)
            orig_mov.reversed_movement = movements[0]
            orig_mov.reason = f"Invoice {invoice.invoice_number} reverted/cancelled."
            orig_mov.save(update_fields=['reversed_movement', 'reason'])
            
            item.stock_movement = None
            item.save(update_fields=['stock_movement'])

    @staticmethod
    @transaction.atomic
    def create_invoice(data, created_by):
        source_wh_id = data.get('source_warehouse_id')
        dest_type = data.get('destination_type')
        tech_id = data.get('technician_id')
        sq_id = data.get('squad_id')
        comments = data.get('comments', '')
        output_date = data.get('output_date') or timezone.now().date()
        status = data.get('status') or InventoryOutputInvoice.STATUS_DRAFT
        
        source_warehouse = Warehouse.objects.filter(pk=source_wh_id).first()
        if not source_warehouse:
            raise ValidationError("Source warehouse does not exist.")
            
        technician = None
        if tech_id:
            technician = User.objects.filter(pk=tech_id).first()
            if not technician:
                raise ValidationError("Technician does not exist.")
                
        squad = None
        if sq_id:
            from squad_api_app.models import Squad
            squad = Squad.objects.filter(pk=sq_id).first()
            if not squad:
                raise ValidationError("Squad does not exist.")
                
        date_str = timezone.now().strftime('%Y%m%d')
        prefix = f'OUT-{date_str}-'
        last_invoice = InventoryOutputInvoice.objects.filter(
            invoice_number__startswith=prefix
        ).order_by('-invoice_number').first()
        
        if last_invoice:
            try:
                last_seq = int(last_invoice.invoice_number.split('-')[-1])
                new_seq = last_seq + 1
            except ValueError:
                new_seq = 1
        else:
            new_seq = 1
        invoice_number = f'{prefix}{new_seq:04d}'
        
        invoice = InventoryOutputInvoice.objects.create(
            invoice_number=invoice_number,
            output_date=output_date,
            source_warehouse=source_warehouse,
            destination_type=dest_type,
            technician=technician,
            squad=squad,
            delivered_by=created_by,
            status=InventoryOutputInvoice.STATUS_DRAFT,
            comments=comments,
            created_by=created_by
        )
        
        InventoryOutputInvoiceService._log_action(
            invoice=invoice,
            user=created_by,
            action=InventoryOutputInvoiceLog.ACTION_CREATED,
            new_value=f"Invoice number: {invoice_number}"
        )
        
        items_data = data.get('items', [])
        for item_d in items_data:
            InventoryOutputInvoiceService.add_invoice_item(invoice.id, item_d, created_by)
            
        if status == InventoryOutputInvoice.STATUS_PENDING_CONFIRMATION:
            InventoryOutputInvoiceService.submit_invoice(invoice.id, created_by)
            invoice.refresh_from_db()
            
        return invoice

    @staticmethod
    @transaction.atomic
    def submit_invoice(invoice_id, user):
        invoice = InventoryOutputInvoice.objects.select_for_update().get(pk=invoice_id)
        if invoice.status != InventoryOutputInvoice.STATUS_DRAFT:
            raise ValidationError("Invoice is not in DRAFT status.")
            
        items = invoice.items.all()
        if not items.exists():
            raise ValidationError("Invoice must contain at least one item.")
            
        for item in items:
            InventoryOutputInvoiceService._transfer_item_stock(invoice, item, user)
            
        invoice.status = InventoryOutputInvoice.STATUS_PENDING_CONFIRMATION
        invoice.save(update_fields=['status', 'updated_at'])
        
        InventoryOutputInvoiceService._log_action(
            invoice=invoice,
            user=user,
            action=InventoryOutputInvoiceLog.ACTION_STATUS_CHANGED,
            old_value=InventoryOutputInvoice.STATUS_DRAFT,
            new_value=InventoryOutputInvoice.STATUS_PENDING_CONFIRMATION,
            reason="Submitted to pending confirmation"
        )
        return invoice

    @staticmethod
    @transaction.atomic
    def add_invoice_item(invoice_id, item_data, user):
        invoice = InventoryOutputInvoice.objects.select_for_update().get(pk=invoice_id)
        if invoice.status in [InventoryOutputInvoice.STATUS_CONFIRMED, InventoryOutputInvoice.STATUS_CANCELLED, InventoryOutputInvoice.STATUS_REVERSED]:
            raise ValidationError(f"Cannot add items to invoice in {invoice.status} status.")
            
        product_id = item_data.get('product_id')
        product = Product.objects.filter(pk=product_id).first()
        if not product:
            raise ValidationError("Product does not exist.")
            
        qty = item_data.get('quantity', 1)
        serial_number = item_data.get('serial_number')
        mac_1 = item_data.get('mac_address_1')
        mac_2 = item_data.get('mac_address_2')
        comment = item_data.get('comment', '')
        
        if product.tracking_type == Product.TRACKING_SERIAL:
            if not serial_number:
                raise ValidationError("Serial number is required for serial product.")
            qty = 1
            if invoice.items.filter(product=product, serial_number=serial_number).exists():
                raise ValidationError("This serial number is already added to the invoice.")
        else:
            if qty <= 0:
                raise ValidationError("Quantity must be greater than zero.")
                
        item = InventoryOutputInvoiceItem.objects.create(
            invoice=invoice,
            product=product,
            serial_number=serial_number,
            mac_address_1=mac_1,
            mac_address_2=mac_2,
            quantity=qty,
            comment=comment
        )
        
        if invoice.status == InventoryOutputInvoice.STATUS_PENDING_CONFIRMATION:
            InventoryOutputInvoiceService._transfer_item_stock(invoice, item, user)
            
        InventoryOutputInvoiceService._log_action(
            invoice=invoice,
            user=user,
            action=InventoryOutputInvoiceLog.ACTION_ITEM_ADDED,
            new_value=f"Item: {product.sku}, Qty: {qty}, Serial: {serial_number or 'N/A'}"
        )
        return item

    @staticmethod
    @transaction.atomic
    def remove_invoice_item(invoice_item_id, user, reason=""):
        item = InventoryOutputInvoiceItem.objects.select_for_update().get(pk=invoice_item_id)
        invoice = item.invoice
        if invoice.status in [InventoryOutputInvoice.STATUS_CONFIRMED, InventoryOutputInvoice.STATUS_CANCELLED, InventoryOutputInvoice.STATUS_REVERSED]:
            raise ValidationError(f"Cannot remove items from invoice in {invoice.status} status.")
            
        if invoice.status == InventoryOutputInvoice.STATUS_PENDING_CONFIRMATION:
            InventoryOutputInvoiceService._revert_item_stock(invoice, item, user)
            
        InventoryOutputInvoiceService._log_action(
            invoice=invoice,
            user=user,
            action=InventoryOutputInvoiceLog.ACTION_ITEM_REMOVED,
            old_value=f"Item: {item.product.sku}, Qty: {item.quantity}, Serial: {item.serial_number or 'N/A'}",
            reason=reason
        )
        
        item.delete()

    @staticmethod
    @transaction.atomic
    def confirm_invoice(invoice_id, authorized_by):
        invoice = InventoryOutputInvoice.objects.select_for_update().get(pk=invoice_id)
        if invoice.status != InventoryOutputInvoice.STATUS_PENDING_CONFIRMATION:
            raise ValidationError("Only PENDING_CONFIRMATION invoices can be confirmed.")
            
        invoice.status = InventoryOutputInvoice.STATUS_CONFIRMED
        invoice.authorized_by = authorized_by
        invoice.authorized_at = timezone.now()
        invoice.save(update_fields=['status', 'authorized_by', 'authorized_at', 'updated_at'])
        
        InventoryOutputInvoiceService._log_action(
            invoice=invoice,
            user=authorized_by,
            action=InventoryOutputInvoiceLog.ACTION_AUTHORIZED,
            old_value=InventoryOutputInvoice.STATUS_PENDING_CONFIRMATION,
            new_value=InventoryOutputInvoice.STATUS_CONFIRMED,
            reason="Invoice confirmed and authorized"
        )
        return invoice

    @staticmethod
    @transaction.atomic
    def cancel_invoice(invoice_id, user, reason):
        if not reason:
            raise ValidationError("A reason is required to cancel the invoice.")
            
        invoice = InventoryOutputInvoice.objects.select_for_update().get(pk=invoice_id)
        if invoice.status in [InventoryOutputInvoice.STATUS_CONFIRMED, InventoryOutputInvoice.STATUS_CANCELLED, InventoryOutputInvoice.STATUS_REVERSED]:
            raise ValidationError(f"Cannot cancel invoice in {invoice.status} status.")
            
        if invoice.status == InventoryOutputInvoice.STATUS_PENDING_CONFIRMATION:
            for item in invoice.items.all():
                InventoryOutputInvoiceService._revert_item_stock(invoice, item, user)
                
        old_status = invoice.status
        invoice.status = InventoryOutputInvoice.STATUS_CANCELLED
        invoice.save(update_fields=['status', 'updated_at'])
        
        InventoryOutputInvoiceService._log_action(
            invoice=invoice,
            user=user,
            action=InventoryOutputInvoiceLog.ACTION_CANCELLED,
            old_value=old_status,
            new_value=InventoryOutputInvoice.STATUS_CANCELLED,
            reason=reason
        )
        return invoice

    @staticmethod
    @transaction.atomic
    def reverse_invoice(invoice_id, user, reason):
        if not reason:
            raise ValidationError("A reason is required to reverse the invoice.")
            
        invoice = InventoryOutputInvoice.objects.select_for_update().get(pk=invoice_id)
        if invoice.status not in [InventoryOutputInvoice.STATUS_CONFIRMED, InventoryOutputInvoice.STATUS_PENDING_CONFIRMATION]:
            raise ValidationError(f"Cannot reverse invoice in {invoice.status} status.")
            
        for item in invoice.items.all():
            InventoryOutputInvoiceService._revert_item_stock(invoice, item, user)
            
        old_status = invoice.status
        invoice.status = InventoryOutputInvoice.STATUS_REVERSED
        invoice.save(update_fields=['status', 'updated_at'])
        
        InventoryOutputInvoiceService._log_action(
            invoice=invoice,
            user=user,
            action=InventoryOutputInvoiceLog.ACTION_REVERSED,
            old_value=old_status,
            new_value=InventoryOutputInvoice.STATUS_REVERSED,
            reason=reason
        )
        return invoice

    @staticmethod
    def get_invoice_detail(invoice_id):
        return InventoryOutputInvoice.objects.select_related(
            'source_warehouse', 'technician', 'squad', 'delivered_by', 'authorized_by', 'created_by'
        ).prefetch_related(
            'items__product', 'logs__changed_by'
        ).filter(pk=invoice_id).first()

    @staticmethod
    def list_invoices(filters):
        qs = InventoryOutputInvoice.objects.select_related(
            'source_warehouse', 'technician', 'squad', 'delivered_by', 'authorized_by', 'created_by'
        ).all()
        
        if 'status' in filters:
            qs = qs.filter(status=filters['status'])
        if 'technician_id' in filters:
            qs = qs.filter(technician_id=filters['technician_id'])
        if 'squad_id' in filters:
            qs = qs.filter(squad_id=filters['squad_id'])
        if 'invoice_number' in filters:
            qs = qs.filter(invoice_number__icontains=filters['invoice_number'])
        if 'start_date' in filters:
            qs = qs.filter(output_date__gte=filters['start_date'])
        if 'end_date' in filters:
            qs = qs.filter(output_date__lte=filters['end_date'])
            
        return qs

    @staticmethod
    def generate_invoice_pdf(invoice_id, user=None):
        invoice = InventoryOutputInvoice.objects.select_related(
            'source_warehouse', 'technician', 'squad', 'delivered_by', 'authorized_by'
        ).prefetch_related('items__product').filter(pk=invoice_id).first()
        
        if not invoice:
            raise ValidationError("Invoice not found.")
            
        buffer = BytesIO()
        doc = SimpleDocTemplate(
            buffer,
            pagesize=letter,
            rightMargin=36,
            leftMargin=36,
            topMargin=36,
            bottomMargin=36
        )
        
        styles = getSampleStyleSheet()
        
        title_style = ParagraphStyle(
            'DocTitle',
            parent=styles['Heading1'],
            fontName='Helvetica-Bold',
            fontSize=20,
            textColor=colors.HexColor('#1e293b'),
            spaceAfter=4
        )
        subtitle_style = ParagraphStyle(
            'DocSubtitle',
            parent=styles['Normal'],
            fontName='Helvetica-Bold',
            fontSize=10,
            textColor=colors.HexColor('#64748b'),
            spaceAfter=15
        )
        normal_style = ParagraphStyle(
            'DocNormal',
            parent=styles['Normal'],
            fontName='Helvetica',
            fontSize=9,
            textColor=colors.HexColor('#334155'),
            leading=12
        )
        bold_style = ParagraphStyle(
            'DocBold',
            parent=normal_style,
            fontName='Helvetica-Bold'
        )
        header_title_style = ParagraphStyle(
            'HeaderTitle',
            parent=normal_style,
            fontName='Helvetica-Bold',
            textColor=colors.HexColor('#1e293b'),
            fontSize=11
        )
        table_header_style = ParagraphStyle(
            'TableHeader',
            parent=normal_style,
            fontName='Helvetica-Bold',
            textColor=colors.white,
            fontSize=9
        )
        
        story = []
        
        company_info = [
            Paragraph("PROCONTEL S.A.", title_style),
            Paragraph("<b>Dirección:</b> Av. Principal Nro. 123, Ciudad", normal_style),
            Paragraph("<b>Teléfono:</b> +504 2222-3333 | <b>Email:</b> info@procontel.com", normal_style),
            Paragraph("<b>Bodega de Origen:</b> " + invoice.source_warehouse.name, normal_style),
        ]
        
        dest_name = ""
        if invoice.destination_type == InventoryOutputInvoice.DEST_TECHNICIAN and invoice.technician:
            dest_name = f"Téc. {invoice.technician.first_name} {invoice.technician.last_name} ({invoice.technician.username})"
        elif invoice.destination_type == InventoryOutputInvoice.DEST_SQUAD and invoice.squad:
            dest_name = f"Cuadrilla: {invoice.squad.name}"
            
        invoice_meta = [
            Paragraph("<b>COMPROBANTE DE SALIDA</b>", header_title_style),
            Paragraph(f"<b>Nº Documento:</b> {invoice.invoice_number}", normal_style),
            Paragraph(f"<b>Fecha Salida:</b> {invoice.output_date.strftime('%Y-%m-%d')}", normal_style),
            Paragraph(f"<b>Estado:</b> {invoice.status}", normal_style),
            Paragraph(f"<b>Destino:</b> {dest_name}", normal_style),
        ]
        
        header_table_data = [
            [company_info, invoice_meta]
        ]
        
        header_table = Table(header_table_data, colWidths=[270, 270])
        header_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
            ('TOPPADDING', (0, 0), (-1, -1), 0),
        ]))
        story.append(header_table)
        story.append(Spacer(1, 15))
        
        story.append(Paragraph("HERRAMIENTAS Y MATERIALES ENTREGADOS", subtitle_style))
        
        table_data = [[
            Paragraph("Nº", table_header_style),
            Paragraph("Producto / SKU", table_header_style),
            Paragraph("Descripción", table_header_style),
            Paragraph("Identificadores (Serie / MAC)", table_header_style),
            Paragraph("Cant.", table_header_style),
            Paragraph("Comentario", table_header_style),
        ]]
        
        for idx, item in enumerate(invoice.items.all(), 1):
            ident_parts = []
            if item.serial_number:
                ident_parts.append(f"S/N: {item.serial_number}")
            if item.mac_address_1:
                ident_parts.append(f"MAC1: {item.mac_address_1}")
            if item.mac_address_2:
                ident_parts.append(f"MAC2: {item.mac_address_2}")
            ident_str = "<br/>".join(ident_parts) if ident_parts else "N/A"
            
            table_data.append([
                Paragraph(str(idx), normal_style),
                Paragraph(item.product.sku, normal_style),
                Paragraph(item.product.name, normal_style),
                Paragraph(ident_str, normal_style),
                Paragraph(str(item.quantity), normal_style),
                Paragraph(item.comment or "", normal_style),
            ])
            
        item_table = Table(table_data, colWidths=[30, 80, 140, 130, 40, 120])
        item_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1e293b')),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f8fafc')]),
        ]))
        story.append(item_table)
        story.append(Spacer(1, 20))
        
        comments_text = invoice.comments or "Sin observaciones adicionales."
        comments_table_data = [
            [Paragraph("<b>Observaciones Generales:</b>", bold_style)],
            [Paragraph(comments_text, normal_style)]
        ]
        comments_table = Table(comments_table_data, colWidths=[540])
        comments_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f1f5f9')),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
            ('LEFTPADDING', (0, 0), (-1, -1), 10),
            ('RIGHTPADDING', (0, 0), (-1, -1), 10),
        ]))
        story.append(comments_table)
        story.append(Spacer(1, 40))
        
        delivered_name = f"{invoice.delivered_by.first_name} {invoice.delivered_by.last_name}" if invoice.delivered_by else "N/A"
        auth_name = f"{invoice.authorized_by.first_name} {invoice.authorized_by.last_name}" if invoice.authorized_by else "Pendiente de Autorización"
        
        signature_data = [
            [
                Paragraph("___________________________<br/><b>Entregado por:</b><br/>" + delivered_name, normal_style),
                Paragraph("___________________________<br/><b>Recibido por (Firma Receptor):</b><br/>" + dest_name, normal_style),
                Paragraph("___________________________<br/><b>Autorizado por:</b><br/>" + auth_name, normal_style),
            ]
        ]
        signature_table = Table(signature_data, colWidths=[180, 180, 180])
        signature_table.setStyle(TableStyle([
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 10),
        ]))
        
        story.append(KeepTogether([signature_table]))
        
        doc.build(story)
        pdf_content = buffer.getvalue()
        buffer.close()
        
        if user:
            InventoryOutputInvoiceService._log_action(
                invoice=invoice,
                user=user,
                action=InventoryOutputInvoiceLog.ACTION_PDF_GENERATED,
                reason="PDF document generated/downloaded"
            )
            
        return pdf_content


class InventoryReturnService:
    @staticmethod
    def get_returnable_items_from_invoice(invoice_id, technician):
        """
        Loads all materials, equipments, and miscellanies from a confirmed invoice
        and calculates how many can still be returned, based on what has already been
        returned and what is currently available in the technician's warehouse.
        """
        from django.db.models import Sum
        
        try:
            invoice = InventoryOutputInvoice.objects.get(pk=invoice_id)
        except InventoryOutputInvoice.DoesNotExist:
            raise ValidationError("Invoice does not exist.")
            
        if invoice.status != InventoryOutputInvoice.STATUS_CONFIRMED:
            raise ValidationError("Only confirmed invoices can have returns.")
            
        # Check that the invoice belongs to the technician or their squad
        profile = getattr(technician, 'squad_profile', None)
        tech_squad = profile.squad if profile else None
        
        if invoice.technician != technician and (invoice.squad is None or invoice.squad != tech_squad):
            raise ValidationError("This invoice does not belong to the technician or their squad.")
            
        tech_wh = Warehouse.objects.filter(user=technician, warehouse_type=Warehouse.TYPE_TECHNICIAN, is_active=True).first()
        if not tech_wh:
            raise ValidationError("Technician does not have an active warehouse.")
            
        return_items = []
        for item in invoice.items.all():
            product = item.product
            
            # 1. Calculate how much has already been returned in active returns
            returned_qty = InventoryReturnItem.objects.filter(
                output_invoice_item=item,
                return_request__status__in=[
                    InventoryReturnRequest.STATUS_DRAFT,
                    InventoryReturnRequest.STATUS_PENDING_REVIEW,
                    InventoryReturnRequest.STATUS_RECEIVED,
                    InventoryReturnRequest.STATUS_APPROVED
                ]
            ).aggregate(total=Sum('quantity'))['total'] or 0
            
            remaining_invoice_qty = item.quantity - returned_qty
            if remaining_invoice_qty <= 0:
                continue
                
            # 2. Check stock currently available in technician warehouse
            if product.tracking_type == Product.TRACKING_SERIAL:
                # Serial must be in tech's warehouse and not reserved in pending transfers
                reserved = InventoryTransferItem.objects.filter(
                    transfer_request__source_warehouse=tech_wh,
                    transfer_request__status__in=[
                        InventoryTransferRequest.STATUS_PENDING_RECEIPT,
                        InventoryTransferRequest.STATUS_PENDING_APPROVAL
                    ],
                    product=product,
                    serial_number=item.serial_number
                ).exists()
                
                if reserved:
                    available_qty = 0
                else:
                    bal = StockBalance.objects.filter(
                        warehouse=tech_wh,
                        product=product,
                        inventory_lot__serial_number=item.serial_number,
                        quantity_available__gt=0
                    ).first()
                    available_qty = bal.quantity_available if bal else 0
            else:
                # Non-serial: check overall stock minus reserved quantity
                reserved_qty = InventoryTransferItem.objects.filter(
                    transfer_request__source_warehouse=tech_wh,
                    transfer_request__status__in=[
                        InventoryTransferRequest.STATUS_PENDING_RECEIPT,
                        InventoryTransferRequest.STATUS_PENDING_APPROVAL
                    ],
                    product=product,
                    serial_number__isnull=True
                ).aggregate(total=Sum('quantity'))['total'] or 0
                
                total_qty = StockBalance.objects.filter(
                    warehouse=tech_wh,
                    product=product
                ).aggregate(total=Sum('quantity_available'))['total'] or 0
                
                available_qty = max(0, total_qty - reserved_qty)
                
            returnable_qty = min(remaining_invoice_qty, available_qty)
            if returnable_qty > 0:
                return_items.append({
                    'output_invoice_item_id': item.id,
                    'product_id': product.id,
                    'sku': product.sku,
                    'name': product.name,
                    'serial_number': item.serial_number,
                    'mac_address_1': item.mac_address_1,
                    'mac_address_2': item.mac_address_2,
                    'delivered_quantity': item.quantity,
                    'already_returned_quantity': returned_qty,
                    'returnable_quantity': returnable_qty,
                })
                
        return return_items

    @staticmethod
    @transaction.atomic
    def create_return_from_invoice(invoice_id, technician, data):
        """
        Creates an inventory return request (DRAFT) based on a confirmed invoice.
        """
        try:
            invoice = InventoryOutputInvoice.objects.get(pk=invoice_id)
        except InventoryOutputInvoice.DoesNotExist:
            raise ValidationError("Invoice does not exist.")
            
        if invoice.status != InventoryOutputInvoice.STATUS_CONFIRMED:
            raise ValidationError("Only confirmed invoices can have returns.")
            
        profile = getattr(technician, 'squad_profile', None)
        tech_squad = profile.squad if profile else None
        
        if invoice.technician != technician and (invoice.squad is None or invoice.squad != tech_squad):
            raise ValidationError("This invoice does not belong to the technician or their squad.")
            
        tech_wh = Warehouse.objects.filter(user=technician, warehouse_type=Warehouse.TYPE_TECHNICIAN, is_active=True).first()
        if not tech_wh:
            raise ValidationError("Technician does not have an active warehouse.")
            
        # Default destination is CENTRAL warehouse
        central_wh = InventoryService.ensure_central_warehouse()
        
        # Generate return number
        timestamp = datetime.datetime.now().strftime('%Y%m%d%H%M%S')
        import random
        rand_suffix = random.randint(1000, 9999)
        return_number = f"RET-{timestamp}-{rand_suffix}"
        
        return_request = InventoryReturnRequest.objects.create(
            return_number=return_number,
            output_invoice=invoice,
            technician=technician,
            squad=tech_squad,
            source_warehouse=tech_wh,
            destination_warehouse=central_wh,
            returned_by=technician,
            return_date=datetime.date.today(),
            status=InventoryReturnRequest.STATUS_DRAFT,
            reason=data.get('reason', ''),
            comments=data.get('comments', '')
        )
        return return_request

    @staticmethod
    @transaction.atomic
    def add_return_item(return_request, product, output_invoice_item, quantity, serial_number=None, mac_address_1=None, mac_address_2=None, condition=InventoryReturnItem.COND_GOOD, comment=''):
        """
        Adds an item to a draft return request, validating invoice quantities and warehouse availability.
        """
        from django.db.models import Sum
        
        if return_request.status != InventoryReturnRequest.STATUS_DRAFT:
            raise ValidationError("Items can only be added to a DRAFT return request.")
            
        # Validate invoice item limits
        if output_invoice_item:
            if output_invoice_item.invoice != return_request.output_invoice:
                raise ValidationError("Invoice item does not match return request invoice.")
            if output_invoice_item.product != product:
                raise ValidationError("Product does not match invoice item product.")
                
            returned_qty = InventoryReturnItem.objects.filter(
                output_invoice_item=output_invoice_item,
                return_request__status__in=[
                    InventoryReturnRequest.STATUS_DRAFT,
                    InventoryReturnRequest.STATUS_PENDING_REVIEW,
                    InventoryReturnRequest.STATUS_RECEIVED,
                    InventoryReturnRequest.STATUS_APPROVED
                ]
            ).aggregate(total=Sum('quantity'))['total'] or 0
            
            if returned_qty + quantity > output_invoice_item.quantity:
                raise ValidationError(f"Cannot return more than delivered. Delivered: {output_invoice_item.quantity}, Already returned: {returned_qty}, Requested: {quantity}")
                
        # Validate stock availability in technician's warehouse
        tech_wh = return_request.source_warehouse
        if product.tracking_type == Product.TRACKING_SERIAL:
            if not serial_number:
                raise ValidationError("Serial number is required for serialized products.")
            if quantity != 1:
                raise ValidationError("Quantity for serial products must be 1.")
                
            # Exclude transfer reservations
            reserved = InventoryTransferItem.objects.filter(
                transfer_request__source_warehouse=tech_wh,
                transfer_request__status__in=[
                    InventoryTransferRequest.STATUS_PENDING_RECEIPT,
                    InventoryTransferRequest.STATUS_PENDING_APPROVAL
                ],
                product=product,
                serial_number=serial_number
            ).exists()
            if reserved:
                raise ValidationError(f"Serial {serial_number} is reserved in a pending transfer.")
                
            bal = StockBalance.objects.filter(
                warehouse=tech_wh,
                product=product,
                inventory_lot__serial_number=serial_number,
                quantity_available__gt=0
            ).first()
            if not bal:
                raise ValidationError(f"Serial {serial_number} is not available in your warehouse.")
        else:
            # Non-serial
            reserved_qty = InventoryTransferItem.objects.filter(
                transfer_request__source_warehouse=tech_wh,
                transfer_request__status__in=[
                    InventoryTransferRequest.STATUS_PENDING_RECEIPT,
                    InventoryTransferRequest.STATUS_PENDING_APPROVAL
                ],
                product=product,
                serial_number__isnull=True
            ).aggregate(total=Sum('quantity'))['total'] or 0
            
            total_qty = StockBalance.objects.filter(
                warehouse=tech_wh,
                product=product
            ).aggregate(total=Sum('quantity_available'))['total'] or 0
            
            available_qty = total_qty - reserved_qty
            if available_qty < quantity:
                raise ValidationError(f"Insufficient stock in technician warehouse. Available: {available_qty}, Requested: {quantity}")

        return InventoryReturnItem.objects.create(
            return_request=return_request,
            product=product,
            output_invoice_item=output_invoice_item,
            serial_number=serial_number,
            mac_address_1=mac_address_1,
            mac_address_2=mac_address_2,
            quantity=quantity,
            condition=condition,
            comment=comment
        )

    @staticmethod
    @transaction.atomic
    def submit_return(return_id, user):
        """
        Submits the return request to PENDING_REVIEW.
        """
        try:
            ret = InventoryReturnRequest.objects.select_for_update().get(pk=return_id)
        except InventoryReturnRequest.DoesNotExist:
            raise ValidationError("Return request does not exist.")
            
        if ret.status != InventoryReturnRequest.STATUS_DRAFT:
            raise ValidationError("Only DRAFT return requests can be submitted.")
        if not ret.items.exists():
            raise ValidationError("Cannot submit an empty return request.")
            
        ret.status = InventoryReturnRequest.STATUS_PENDING_REVIEW
        ret.save()
        return ret

    @staticmethod
    @transaction.atomic
    def receive_return_physically(return_id, user, items_conditions):
        """
        Physically receives the returned items in bodega, updating their condition.
        """
        try:
            ret = InventoryReturnRequest.objects.select_for_update().get(pk=return_id)
        except InventoryReturnRequest.DoesNotExist:
            raise ValidationError("Return request does not exist.")
            
        if ret.status != InventoryReturnRequest.STATUS_PENDING_REVIEW:
            raise ValidationError("Only PENDING_REVIEW return requests can be received.")
            
        for cond_data in items_conditions:
            try:
                item = ret.items.select_for_update().get(pk=cond_data['item_id'])
            except InventoryReturnItem.DoesNotExist:
                raise ValidationError(f"Item {cond_data['item_id']} does not belong to this return request.")
            item.condition = cond_data['condition']
            item.comment = cond_data.get('comment', item.comment)
            item.save()
            
        ret.status = InventoryReturnRequest.STATUS_RECEIVED
        ret.received_by = user
        ret.received_at = timezone.now()
        ret.save()
        return ret

    @staticmethod
    @transaction.atomic
    def approve_return(return_id, supervisor):
        """
        Approves the return request, moving the items from the technician warehouse
        to the central or defective warehouse depending on the received condition.
        """
        try:
            ret = InventoryReturnRequest.objects.select_for_update().get(pk=return_id)
        except InventoryReturnRequest.DoesNotExist:
            raise ValidationError("Return request does not exist.")
            
        if ret.status not in [InventoryReturnRequest.STATUS_RECEIVED, InventoryReturnRequest.STATUS_PENDING_REVIEW]:
            raise ValidationError("Only RECEIVED or PENDING_REVIEW returns can be approved.")
            
        # Default destination if RECEIVED is Central
        central_wh = InventoryService.ensure_central_warehouse()
        
        # Get or create active DEFECTIVE warehouse
        defective_wh = Warehouse.objects.filter(warehouse_type=Warehouse.TYPE_DEFECTIVE, is_active=True).first()
        if not defective_wh:
            defective_wh = Warehouse.objects.create(
                code='DEFECTIVE',
                name='Almacén de Defectuosos',
                warehouse_type=Warehouse.TYPE_DEFECTIVE,
                is_active=True
            )
            
        source_wh = ret.source_warehouse
        
        for item in ret.items.all():
            product = item.product
            qty = item.quantity
            
            # Determine destination warehouse based on item condition
            if item.condition in [InventoryReturnItem.COND_DEFECTIVE, InventoryReturnItem.COND_WARRANTY]:
                dest_wh = defective_wh
            else:
                dest_wh = central_wh
                
            # Select stock from technician warehouse
            # If serial, pass serial number
            serial_no = item.serial_number if product.tracking_type == Product.TRACKING_SERIAL else None
            balances = InventoryService.select_fifo_stock(
                warehouse=source_wh,
                product=product,
                quantity=qty,
                serial_number=serial_no
            )
            
            remaining = qty
            for bal in balances:
                if remaining <= 0:
                    break
                take = min(bal.quantity_available, remaining)
                lot = bal.inventory_lot
                
                # Decrease from source
                InventoryService._decrease_balance_and_lot(balance=bal, inventory_lot=lot, quantity=take)
                
                # Move or add to destination
                if product.tracking_type == Product.TRACKING_SERIAL:
                    lot.warehouse = dest_wh
                    if item.condition == InventoryReturnItem.COND_DEFECTIVE:
                        lot.condition_status = InventoryLot.STATUS_DEFECTIVE
                    elif item.condition == InventoryReturnItem.COND_WARRANTY:
                        lot.condition_status = InventoryLot.STATUS_WARRANTY
                    else:
                        lot.condition_status = InventoryLot.STATUS_ACTIVE
                    lot.save(update_fields=['warehouse', 'condition_status', 'updated_at'])
                    
                    dest_balance = InventoryService._increase_balance_and_lot(
                        warehouse=dest_wh,
                        product=product,
                        inventory_lot=lot,
                        quantity=take,
                        increment_lot=False
                    )
                else:
                    # Non-serial (LOT or NONE)
                    dest_lot = None
                    if lot:
                        dest_cond = InventoryLot.STATUS_ACTIVE
                        if item.condition == InventoryReturnItem.COND_DEFECTIVE:
                            dest_cond = InventoryLot.STATUS_DEFECTIVE
                        elif item.condition == InventoryReturnItem.COND_WARRANTY:
                            dest_cond = InventoryLot.STATUS_WARRANTY
                            
                        dest_lot, created = InventoryLot.objects.get_or_create(
                            product=product,
                            warehouse=dest_wh,
                            lot_code=lot.lot_code,
                            defaults={
                                'quantity': take,
                                'supply_date': lot.supply_date,
                                'mac_1': lot.mac_1,
                                'mac_2': lot.mac_2,
                                'condition_status': dest_cond
                            }
                        )
                        if not created:
                            dest_lot = InventoryLot.objects.select_for_update().get(pk=dest_lot.pk)
                            dest_lot.quantity += take
                            dest_lot.save(update_fields=['quantity', 'updated_at'])
                            dest_lot.refresh_from_db()
                            
                    dest_balance = InventoryService._increase_balance_and_lot(
                        warehouse=dest_wh,
                        product=product,
                        inventory_lot=dest_lot,
                        quantity=take,
                        increment_lot=False
                    )
                    
                # Register movements
                m_out = InventoryService._register_movement(
                    movement_type=StockMovement.MOVEMENT_RETURN,
                    product=product,
                    quantity=take,
                    source_warehouse=source_wh,
                    destination_warehouse=dest_wh,
                    inventory_lot=lot,
                    reference=ret.return_number,
                    notes=f"Return {ret.return_number} - Out",
                    balance_after_source=bal.quantity_available,
                    balance_after_destination=0,
                    user=supervisor
                )
                m_in = InventoryService._register_movement(
                    movement_type=StockMovement.MOVEMENT_RETURN,
                    product=product,
                    quantity=take,
                    source_warehouse=source_wh,
                    destination_warehouse=dest_wh,
                    inventory_lot=lot if product.tracking_type == Product.TRACKING_SERIAL else dest_lot,
                    reference=ret.return_number,
                    notes=f"Return {ret.return_number} - In",
                    balance_after_source=0,
                    balance_after_destination=dest_balance.quantity_available,
                    user=supervisor
                )
                
                # Link movement to return item
                item.stock_movement = m_in
                item.save(update_fields=['stock_movement'])
                remaining -= take
                
        ret.status = InventoryReturnRequest.STATUS_APPROVED
        ret.approved_by = supervisor
        ret.approved_at = timezone.now()
        ret.save()
        return ret

    @staticmethod
    @transaction.atomic
    def reject_return(return_id, supervisor, reason):
        """
        Rejects the return request with a mandatory reason.
        """
        if not reason:
            raise ValidationError("Reason is required to reject a return.")
            
        try:
            ret = InventoryReturnRequest.objects.select_for_update().get(pk=return_id)
        except InventoryReturnRequest.DoesNotExist:
            raise ValidationError("Return request does not exist.")
            
        if ret.status not in [InventoryReturnRequest.STATUS_PENDING_REVIEW, InventoryReturnRequest.STATUS_RECEIVED]:
            raise ValidationError("Only pending review or received returns can be rejected.")
            
        ret.status = InventoryReturnRequest.STATUS_REJECTED
        ret.approved_by = supervisor
        ret.approved_at = timezone.now()
        ret.reason = reason
        ret.save()
        return ret

    @staticmethod
    @transaction.atomic
    def cancel_return(return_id, user, reason):
        """
        Cancels a draft or pending return request.
        """
        try:
            ret = InventoryReturnRequest.objects.select_for_update().get(pk=return_id)
        except InventoryReturnRequest.DoesNotExist:
            raise ValidationError("Return request does not exist.")
            
        if ret.status not in [InventoryReturnRequest.STATUS_DRAFT, InventoryReturnRequest.STATUS_PENDING_REVIEW]:
            raise ValidationError("Only DRAFT or PENDING_REVIEW returns can be cancelled.")
            
        # Check permissions: only returned_by or admin/supervisor can cancel
        profile = getattr(user, 'squad_profile', None)
        is_admin_or_super = profile and profile.role in [UserSquad.ROLE_ADMIN, UserSquad.ROLE_SUPERVISOR]
        if ret.returned_by != user and not is_admin_or_super and not user.is_superuser:
            raise ValidationError("You do not have permission to cancel this return.")
            
        ret.status = InventoryReturnRequest.STATUS_CANCELLED
        ret.reason = reason or "Cancelled by user."
        ret.save()
        return ret

    @staticmethod
    @transaction.atomic
    def reverse_return(return_id, user, reason):
        """
        Reverses an approved return request, putting stock back in the technician warehouse.
        """
        if not reason:
            raise ValidationError("Reason is required to reverse a return.")
            
        try:
            ret = InventoryReturnRequest.objects.select_for_update().get(pk=return_id)
        except InventoryReturnRequest.DoesNotExist:
            raise ValidationError("Return request does not exist.")
            
        if ret.status != InventoryReturnRequest.STATUS_APPROVED:
            raise ValidationError("Only APPROVED returns can be reversed.")
            
        # Undoing stock movements: deduct from destination (Central/Defective) and add to source (Technician)
        source_wh = ret.source_warehouse
        
        for item in ret.items.all():
            product = item.product
            qty = item.quantity
            
            # Find where the items were moved (Central or Defective)
            if item.condition in [InventoryReturnItem.COND_DEFECTIVE, InventoryReturnItem.COND_WARRANTY]:
                dest_wh = Warehouse.objects.filter(warehouse_type=Warehouse.TYPE_DEFECTIVE, is_active=True).first()
            else:
                dest_wh = InventoryService.ensure_central_warehouse()
                
            serial_no = item.serial_number if product.tracking_type == Product.TRACKING_SERIAL else None
            
            # Select stock from dest_wh to reverse
            balances = InventoryService.select_fifo_stock(
                warehouse=dest_wh,
                product=product,
                quantity=qty,
                serial_number=serial_no
            )
            
            remaining = qty
            for bal in balances:
                if remaining <= 0:
                    break
                take = min(bal.quantity_available, remaining)
                lot = bal.inventory_lot
                
                # Decrease from dest_wh
                InventoryService._decrease_balance_and_lot(balance=bal, inventory_lot=lot, quantity=take)
                
                # Move back or add to technician warehouse
                if product.tracking_type == Product.TRACKING_SERIAL:
                    lot.warehouse = source_wh
                    lot.condition_status = InventoryLot.STATUS_ACTIVE
                    lot.save(update_fields=['warehouse', 'condition_status', 'updated_at'])
                    
                    source_balance = InventoryService._increase_balance_and_lot(
                        warehouse=source_wh,
                        product=product,
                        inventory_lot=lot,
                        quantity=take,
                        increment_lot=False
                    )
                else:
                    # Non-serial (LOT or NONE)
                    source_lot = None
                    if lot:
                        source_lot, created = InventoryLot.objects.get_or_create(
                            product=product,
                            warehouse=source_wh,
                            lot_code=lot.lot_code,
                            defaults={
                                'quantity': take,
                                'supply_date': lot.supply_date,
                                'mac_1': lot.mac_1,
                                'mac_2': lot.mac_2,
                                'condition_status': InventoryLot.STATUS_ACTIVE
                            }
                        )
                        if not created:
                            source_lot = InventoryLot.objects.select_for_update().get(pk=source_lot.pk)
                            source_lot.quantity += take
                            source_lot.save(update_fields=['quantity', 'updated_at'])
                            source_lot.refresh_from_db()
                            
                    source_balance = InventoryService._increase_balance_and_lot(
                        warehouse=source_wh,
                        product=product,
                        inventory_lot=source_lot,
                        quantity=take,
                        increment_lot=False
                    )
                    
                # Register reversal movements
                InventoryService._register_movement(
                    movement_type=StockMovement.MOVEMENT_REVERSAL,
                    product=product,
                    quantity=take,
                    source_warehouse=dest_wh,
                    destination_warehouse=source_wh,
                    inventory_lot=lot,
                    reference=ret.return_number,
                    notes=f"Reverse Return {ret.return_number}",
                    balance_after_source=bal.quantity_available,
                    balance_after_destination=source_balance.quantity_available,
                    user=user
                )
                remaining -= take
                
        ret.status = InventoryReturnRequest.STATUS_REVERSED
        ret.reason = f"Reversed by {user.username}. Reason: {reason}"
        ret.save()
        return ret

    @staticmethod
    def generate_return_pdf(return_request, user=None):
        """
        Generates a professional PDF receipt for the return request.
        """
        buffer = BytesIO()
        doc = SimpleDocTemplate(
            buffer,
            pagesize=letter,
            rightMargin=36,
            leftMargin=36,
            topMargin=36,
            bottomMargin=36
        )
        
        styles = getSampleStyleSheet()
        title_style = ParagraphStyle(
            'DocTitle',
            parent=styles['Heading1'],
            fontName='Helvetica-Bold',
            fontSize=22,
            textColor=colors.HexColor('#1e293b'),
            spaceAfter=15
        )
        bold_style = ParagraphStyle(
            'DocBold',
            parent=styles['Normal'],
            fontName='Helvetica-Bold',
            fontSize=9,
            textColor=colors.HexColor('#334155')
        )
        normal_style = ParagraphStyle(
            'DocNormal',
            parent=styles['Normal'],
            fontName='Helvetica',
            fontSize=9,
            textColor=colors.HexColor('#334155')
        )
        
        story = []
        
        # Header Table
        header_data = [
            [
                Paragraph("<b>PROCONTEL</b><br/>Comprobante de Devolución", title_style),
                Paragraph(
                    f"<b>Nº Devolución:</b> {return_request.return_number}<br/>"
                    f"<b>Fecha:</b> {return_request.return_date.strftime('%d/%m/%Y')}<br/>"
                    f"<b>Estado:</b> {return_request.status}",
                    normal_style
                )
            ]
        ]
        header_table = Table(header_data, colWidths=[300, 240])
        header_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
        ]))
        story.append(header_table)
        story.append(Spacer(1, 10))
        
        # Details Table
        tech_name = f"{return_request.technician.first_name} {return_request.technician.last_name}" if return_request.technician else "N/A"
        squad_name = return_request.squad.name if return_request.squad else "N/A"
        dest_wh_name = return_request.destination_warehouse.name if return_request.destination_warehouse else "N/A"
        returned_by_name = f"{return_request.returned_by.first_name} {return_request.returned_by.last_name}" if return_request.returned_by else "N/A"
        received_by_name = f"{return_request.received_by.first_name} {return_request.received_by.last_name}" if return_request.received_by else "N/A"
        approved_by_name = f"{return_request.approved_by.first_name} {return_request.approved_by.last_name}" if return_request.approved_by else "N/A"
        
        details_data = [
            [Paragraph("<b>Técnico:</b>", bold_style), Paragraph(tech_name, normal_style),
             Paragraph("<b>Cuadrilla:</b>", bold_style), Paragraph(squad_name, normal_style)],
            [Paragraph("<b>Bodega Destino:</b>", bold_style), Paragraph(dest_wh_name, normal_style),
             Paragraph("<b>Entregado por:</b>", bold_style), Paragraph(returned_by_name, normal_style)],
            [Paragraph("<b>Recibido por:</b>", bold_style), Paragraph(received_by_name, normal_style),
             Paragraph("<b>Supervisor Aprobador:</b>", bold_style), Paragraph(approved_by_name, normal_style)]
        ]
        details_table = Table(details_data, colWidths=[110, 160, 110, 160])
        details_table.setStyle(TableStyle([
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f8fafc')),
            ('PADDING', (0, 0), (-1, -1), 6),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ]))
        story.append(details_table)
        story.append(Spacer(1, 15))
        
        # Items Table Header
        table_data = [[
            Paragraph("<b>Nº</b>", bold_style),
            Paragraph("<b>SKU</b>", bold_style),
            Paragraph("<b>Descripción</b>", bold_style),
            Paragraph("<b>Identificadores</b>", bold_style),
            Paragraph("<b>Cant.</b>", bold_style),
            Paragraph("<b>Condición</b>", bold_style),
            Paragraph("<b>Comentario</b>", bold_style),
        ]]
        
        for idx, item in enumerate(return_request.items.all(), 1):
            ident_parts = []
            if item.serial_number:
                ident_parts.append(f"S/N: {item.serial_number}")
            if item.mac_address_1:
                ident_parts.append(f"MAC1: {item.mac_address_1}")
            if item.mac_address_2:
                ident_parts.append(f"MAC2: {item.mac_address_2}")
            ident_str = "<br/>".join(ident_parts) if ident_parts else "N/A"
            
            table_data.append([
                Paragraph(str(idx), normal_style),
                Paragraph(item.product.sku, normal_style),
                Paragraph(item.product.name, normal_style),
                Paragraph(ident_str, normal_style),
                Paragraph(str(item.quantity), normal_style),
                Paragraph(item.get_condition_display(), normal_style),
                Paragraph(item.comment or "", normal_style),
            ])
            
        item_table = Table(table_data, colWidths=[25, 65, 120, 110, 35, 80, 105])
        item_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#e2e8f0')),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
            ('PADDING', (0, 0), (-1, -1), 5),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f8fafc')]),
        ]))
        story.append(item_table)
        story.append(Spacer(1, 15))
        
        # Comments
        comments_text = return_request.comments or "Sin comentarios adicionales."
        if return_request.reason:
            comments_text += f"\nMotivo: {return_request.reason}"
        comments_table_data = [
            [Paragraph("<b>Comentarios / Observaciones:</b>", bold_style)],
            [Paragraph(comments_text, normal_style)]
        ]
        comments_table = Table(comments_table_data, colWidths=[540])
        comments_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f1f5f9')),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
            ('PADDING', (0, 0), (-1, -1), 6),
        ]))
        story.append(comments_table)
        story.append(Spacer(1, 35))
        
        # Signatures
        signature_data = [
            [
                Paragraph("___________________________<br/><b>Firma Técnico (Entrega)</b><br/>" + returned_by_name, normal_style),
                Paragraph("___________________________<br/><b>Firma Bodega (Recibe)</b><br/>" + received_by_name, normal_style),
                Paragraph("___________________________<br/><b>Firma Supervisor (Aprueba)</b><br/>" + approved_by_name, normal_style),
            ]
        ]
        signature_table = Table(signature_data, colWidths=[180, 180, 180])
        signature_table.setStyle(TableStyle([
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 10),
        ]))
        
        story.append(KeepTogether([signature_table]))
        
        doc.build(story)
        pdf_content = buffer.getvalue()
        buffer.close()
        return pdf_content


class InventoryTransferService:
    @staticmethod
    @transaction.atomic
    def create_transfer(data, requested_by):
        """
        Creates an inventory transfer request (DRAFT) between technicians/squads.
        """
        source_type = data.get('source_type')
        destination_type = data.get('destination_type')
        
        if source_type not in [InventoryTransferRequest.DEST_TECHNICIAN, InventoryTransferRequest.DEST_SQUAD]:
            raise ValidationError("Invalid source_type.")
        if destination_type not in [InventoryTransferRequest.DEST_TECHNICIAN, InventoryTransferRequest.DEST_SQUAD]:
            raise ValidationError("Invalid destination_type.")
            
        source_technician = None
        source_squad = None
        destination_technician = None
        destination_squad = None
        
        # Source Warehouse Lookup
        if source_type == InventoryTransferRequest.DEST_TECHNICIAN:
            from django.contrib.auth.models import User
            try:
                source_technician = User.objects.get(pk=data.get('source_technician_id'))
            except User.DoesNotExist:
                raise ValidationError("Source technician does not exist.")
            source_wh = Warehouse.objects.filter(user=source_technician, warehouse_type=Warehouse.TYPE_TECHNICIAN, is_active=True).first()
            if not source_wh:
                raise ValidationError("Source technician does not have an active warehouse.")
            profile = getattr(source_technician, 'squad_profile', None)
            source_squad = profile.squad if profile else None
        else:
            # SQUAD
            from squad_api_app.models import Squad
            try:
                source_squad = Squad.objects.get(pk=data.get('source_squad_id'))
            except Squad.DoesNotExist:
                raise ValidationError("Source squad does not exist.")
            source_wh = Warehouse.objects.filter(squad=source_squad, warehouse_type=Warehouse.TYPE_TECHNICIAN, is_active=True).first()
            if not source_wh:
                raise ValidationError("Source squad does not have an active warehouse.")
                
        # Destination Warehouse Lookup
        if destination_type == InventoryTransferRequest.DEST_TECHNICIAN:
            from django.contrib.auth.models import User
            try:
                destination_technician = User.objects.get(pk=data.get('destination_technician_id'))
            except User.DoesNotExist:
                raise ValidationError("Destination technician does not exist.")
            destination_wh = Warehouse.objects.filter(user=destination_technician, warehouse_type=Warehouse.TYPE_TECHNICIAN, is_active=True).first()
            if not destination_wh:
                raise ValidationError("Destination technician does not have an active warehouse.")
            profile = getattr(destination_technician, 'squad_profile', None)
            destination_squad = profile.squad if profile else None
        else:
            # SQUAD
            from squad_api_app.models import Squad
            try:
                destination_squad = Squad.objects.get(pk=data.get('destination_squad_id'))
            except Squad.DoesNotExist:
                raise ValidationError("Destination squad does not exist.")
            destination_wh = Warehouse.objects.filter(squad=destination_squad, warehouse_type=Warehouse.TYPE_TECHNICIAN, is_active=True).first()
            if not destination_wh:
                raise ValidationError("Destination squad does not have an active warehouse.")

        # Generate transfer number
        timestamp = datetime.datetime.now().strftime('%Y%m%d%H%M%S')
        import random
        rand_suffix = random.randint(1000, 9999)
        transfer_number = f"TR-{timestamp}-{rand_suffix}"
        
        transfer_request = InventoryTransferRequest.objects.create(
            transfer_number=transfer_number,
            source_type=source_type,
            source_technician=source_technician,
            source_squad=source_squad,
            source_warehouse=source_wh,
            destination_type=destination_type,
            destination_technician=destination_technician,
            destination_squad=destination_squad,
            destination_warehouse=destination_wh,
            requested_by=requested_by,
            transfer_date=datetime.date.today(),
            status=InventoryTransferRequest.STATUS_DRAFT,
            reason=data.get('reason', ''),
            comments=data.get('comments', '')
        )
        return transfer_request

    @staticmethod
    @transaction.atomic
    def add_transfer_item(transfer_request, product, quantity, serial_number=None, mac_address_1=None, mac_address_2=None, comment=''):
        """
        Adds an item to a draft transfer request, validating available stock (and excluding reservations).
        """
        if transfer_request.status != InventoryTransferRequest.STATUS_DRAFT:
            raise ValidationError("Items can only be added to a DRAFT transfer request.")
            
        source_wh = transfer_request.source_warehouse
        
        # Validate stock availability
        if product.tracking_type == Product.TRACKING_SERIAL:
            if not serial_number:
                raise ValidationError("Serial number is required for serialized products.")
            if quantity != 1:
                raise ValidationError("Quantity for serial products must be exactly 1.")
                
            # Exclude other transfer reservations
            reserved = InventoryTransferItem.objects.filter(
                transfer_request__source_warehouse=source_wh,
                transfer_request__status__in=[
                    InventoryTransferRequest.STATUS_PENDING_RECEIPT,
                    InventoryTransferRequest.STATUS_PENDING_APPROVAL
                ],
                product=product,
                serial_number=serial_number
            ).exists()
            if reserved:
                raise ValidationError(f"Serial {serial_number} is already reserved in a pending transfer.")
                
            bal = StockBalance.objects.filter(
                warehouse=source_wh,
                product=product,
                inventory_lot__serial_number=serial_number,
                quantity_available__gt=0
            ).first()
            if not bal:
                raise ValidationError(f"Serial {serial_number} is not available in source warehouse.")
        else:
            # Non-serial (LOT or NONE)
            from django.db.models import Sum
            reserved_qty = InventoryTransferItem.objects.filter(
                transfer_request__source_warehouse=source_wh,
                transfer_request__status__in=[
                    InventoryTransferRequest.STATUS_PENDING_RECEIPT,
                    InventoryTransferRequest.STATUS_PENDING_APPROVAL
                ],
                product=product,
                serial_number__isnull=True
            ).aggregate(total=Sum('quantity'))['total'] or 0
            
            total_qty = StockBalance.objects.filter(
                warehouse=source_wh,
                product=product
            ).aggregate(total=Sum('quantity_available'))['total'] or 0
            
            available_qty = total_qty - reserved_qty
            if available_qty < quantity:
                raise ValidationError(f"Insufficient stock in source warehouse. Available: {available_qty}, Requested: {quantity}")
                
        return InventoryTransferItem.objects.create(
            transfer_request=transfer_request,
            product=product,
            serial_number=serial_number,
            mac_address_1=mac_address_1,
            mac_address_2=mac_address_2,
            quantity=quantity,
            comment=comment
        )

    @staticmethod
    @transaction.atomic
    def submit_transfer(transfer_id, user):
        """
        Submits the transfer request to PENDING_RECEIPT.
        """
        try:
            transfer = InventoryTransferRequest.objects.select_for_update().get(pk=transfer_id)
        except InventoryTransferRequest.DoesNotExist:
            raise ValidationError("Transfer request does not exist.")
            
        if transfer.status != InventoryTransferRequest.STATUS_DRAFT:
            raise ValidationError("Only DRAFT transfers can be submitted.")
        if not transfer.items.exists():
            raise ValidationError("Cannot submit an empty transfer request.")
            
        transfer.status = InventoryTransferRequest.STATUS_PENDING_RECEIPT
        transfer.delivered_by = user
        transfer.save()
        return transfer

    @staticmethod
    @transaction.atomic
    def confirm_transfer_received(transfer_id, receiver):
        """
        Receptor confirms they have received the items, changing status to PENDING_APPROVAL.
        """
        try:
            transfer = InventoryTransferRequest.objects.select_for_update().get(pk=transfer_id)
        except InventoryTransferRequest.DoesNotExist:
            raise ValidationError("Transfer request does not exist.")
            
        if transfer.status != InventoryTransferRequest.STATUS_PENDING_RECEIPT:
            raise ValidationError("Only transfers in PENDING_RECEIPT status can be confirmed.")
            
        # Verify receiver belongs to destination squad or is destination technician
        profile = getattr(receiver, 'squad_profile', None)
        receiver_squad = profile.squad if profile else None
        
        is_dest_tech = (transfer.destination_type == InventoryTransferRequest.DEST_TECHNICIAN and transfer.destination_technician == receiver)
        is_dest_squad = (transfer.destination_type == InventoryTransferRequest.DEST_SQUAD and transfer.destination_squad == receiver_squad)
        is_admin = profile and profile.role == UserSquad.ROLE_ADMIN
        
        if not (is_dest_tech or is_dest_squad or is_admin or receiver.is_superuser):
            raise ValidationError("You do not have permission to confirm receipt for this transfer.")
            
        transfer.status = InventoryTransferRequest.STATUS_PENDING_APPROVAL
        transfer.received_by = receiver
        transfer.received_at = timezone.now()
        transfer.save()
        return transfer

    @staticmethod
    @transaction.atomic
    def approve_transfer(transfer_id, supervisor):
        """
        Supervisor approves the transfer, executing stock movements from source to destination.
        """
        try:
            transfer = InventoryTransferRequest.objects.select_for_update().get(pk=transfer_id)
        except InventoryTransferRequest.DoesNotExist:
            raise ValidationError("Transfer request does not exist.")
            
        if transfer.status != InventoryTransferRequest.STATUS_PENDING_APPROVAL:
            raise ValidationError("Only transfers in PENDING_APPROVAL status can be approved.")
            
        source_wh = transfer.source_warehouse
        dest_wh = transfer.destination_warehouse
        
        for item in transfer.items.all():
            product = item.product
            qty = item.quantity
            
            serial_no = item.serial_number if product.tracking_type == Product.TRACKING_SERIAL else None
            
            # Select stock from source using FIFO (which excludes other reservations but locks records)
            balances = InventoryService.select_fifo_stock(
                warehouse=source_wh,
                product=product,
                quantity=qty,
                serial_number=serial_no,
                exclude_transfer_id=transfer.id
            )
            
            remaining = qty
            for bal in balances:
                if remaining <= 0:
                    break
                take = min(bal.quantity_available, remaining)
                lot = bal.inventory_lot
                
                # Decrease from source
                InventoryService._decrease_balance_and_lot(balance=bal, inventory_lot=lot, quantity=take)
                
                # Move or add to destination
                if product.tracking_type == Product.TRACKING_SERIAL:
                    lot.warehouse = dest_wh
                    lot.condition_status = InventoryLot.STATUS_ACTIVE
                    lot.save(update_fields=['warehouse', 'condition_status', 'updated_at'])
                    
                    dest_balance = InventoryService._increase_balance_and_lot(
                        warehouse=dest_wh,
                        product=product,
                        inventory_lot=lot,
                        quantity=take,
                        increment_lot=False
                    )
                else:
                    # Non-serial (LOT or NONE)
                    dest_lot = None
                    if lot:
                        dest_lot, created = InventoryLot.objects.get_or_create(
                            product=product,
                            warehouse=dest_wh,
                            lot_code=lot.lot_code,
                            defaults={
                                'quantity': take,
                                'supply_date': lot.supply_date,
                                'mac_1': lot.mac_1,
                                'mac_2': lot.mac_2,
                                'condition_status': InventoryLot.STATUS_ACTIVE
                            }
                        )
                        if not created:
                            dest_lot = InventoryLot.objects.select_for_update().get(pk=dest_lot.pk)
                            dest_lot.quantity += take
                            dest_lot.save(update_fields=['quantity', 'updated_at'])
                            dest_lot.refresh_from_db()
                            
                    dest_balance = InventoryService._increase_balance_and_lot(
                        warehouse=dest_wh,
                        product=product,
                        inventory_lot=dest_lot,
                        quantity=take,
                        increment_lot=False
                    )
                    
                # Register movements
                m_out = InventoryService._register_movement(
                    movement_type=StockMovement.MOVEMENT_TRANSFER,
                    product=product,
                    quantity=take,
                    source_warehouse=source_wh,
                    destination_warehouse=dest_wh,
                    inventory_lot=lot,
                    reference=transfer.transfer_number,
                    notes=f"Transfer {transfer.transfer_number} - Out",
                    balance_after_source=bal.quantity_available,
                    balance_after_destination=0,
                    user=supervisor
                )
                m_in = InventoryService._register_movement(
                    movement_type=StockMovement.MOVEMENT_TRANSFER,
                    product=product,
                    quantity=take,
                    source_warehouse=source_wh,
                    destination_warehouse=dest_wh,
                    inventory_lot=lot if product.tracking_type == Product.TRACKING_SERIAL else dest_lot,
                    reference=transfer.transfer_number,
                    notes=f"Transfer {transfer.transfer_number} - In",
                    balance_after_source=0,
                    balance_after_destination=dest_balance.quantity_available,
                    user=supervisor
                )
                
                # Link movements to transfer item
                item.stock_movement_out = m_out
                item.stock_movement_in = m_in
                item.save(update_fields=['stock_movement_out', 'stock_movement_in'])
                remaining -= take
                
        transfer.status = InventoryTransferRequest.STATUS_APPROVED
        transfer.approved_by = supervisor
        transfer.approved_at = timezone.now()
        transfer.save()
        return transfer

    @staticmethod
    @transaction.atomic
    def reject_transfer(transfer_id, supervisor, reason):
        """
        Rejects the transfer with a mandatory reason.
        """
        if not reason:
            raise ValidationError("Reason is required to reject a transfer.")
            
        try:
            transfer = InventoryTransferRequest.objects.select_for_update().get(pk=transfer_id)
        except InventoryTransferRequest.DoesNotExist:
            raise ValidationError("Transfer request does not exist.")
            
        if transfer.status not in [InventoryTransferRequest.STATUS_PENDING_RECEIPT, InventoryTransferRequest.STATUS_PENDING_APPROVAL]:
            raise ValidationError("Only pending transfers can be rejected.")
            
        transfer.status = InventoryTransferRequest.STATUS_REJECTED
        transfer.approved_by = supervisor
        transfer.approved_at = timezone.now()
        transfer.reason = reason
        transfer.save()
        return transfer

    @staticmethod
    @transaction.atomic
    def cancel_transfer(transfer_id, user, reason):
        """
        Cancels a transfer request before it gets approved.
        """
        try:
            transfer = InventoryTransferRequest.objects.select_for_update().get(pk=transfer_id)
        except InventoryTransferRequest.DoesNotExist:
            raise ValidationError("Transfer request does not exist.")
            
        if transfer.status not in [InventoryTransferRequest.STATUS_DRAFT, InventoryTransferRequest.STATUS_PENDING_RECEIPT, InventoryTransferRequest.STATUS_PENDING_APPROVAL]:
            raise ValidationError("Only DRAFT, PENDING_RECEIPT, or PENDING_APPROVAL transfers can be cancelled.")
            
        profile = getattr(user, 'squad_profile', None)
        is_admin_or_super = profile and profile.role in [UserSquad.ROLE_ADMIN, UserSquad.ROLE_SUPERVISOR]
        if transfer.requested_by != user and not is_admin_or_super and not user.is_superuser:
            raise ValidationError("You do not have permission to cancel this transfer.")
            
        transfer.status = InventoryTransferRequest.STATUS_CANCELLED
        transfer.reason = reason or "Cancelled by user."
        transfer.save()
        return transfer

    @staticmethod
    @transaction.atomic
    def reverse_transfer(transfer_id, user, reason):
        """
        Reverses an approved transfer request, putting stock back in the source warehouse.
        """
        if not reason:
            raise ValidationError("Reason is required to reverse a transfer.")
            
        try:
            transfer = InventoryTransferRequest.objects.select_for_update().get(pk=transfer_id)
        except InventoryTransferRequest.DoesNotExist:
            raise ValidationError("Transfer request does not exist.")
            
        if transfer.status != InventoryTransferRequest.STATUS_APPROVED:
            raise ValidationError("Only APPROVED transfers can be reversed.")
            
        source_wh = transfer.source_warehouse
        dest_wh = transfer.destination_warehouse
        
        for item in transfer.items.all():
            product = item.product
            qty = item.quantity
            
            serial_no = item.serial_number if product.tracking_type == Product.TRACKING_SERIAL else None
            
            # Select stock from dest_wh to reverse
            balances = InventoryService.select_fifo_stock(
                warehouse=dest_wh,
                product=product,
                quantity=qty,
                serial_number=serial_no
            )
            
            remaining = qty
            for bal in balances:
                if remaining <= 0:
                    break
                take = min(bal.quantity_available, remaining)
                lot = bal.inventory_lot
                
                # Decrease from dest_wh
                InventoryService._decrease_balance_and_lot(balance=bal, inventory_lot=lot, quantity=take)
                
                # Move back or add to source warehouse
                if product.tracking_type == Product.TRACKING_SERIAL:
                    lot.warehouse = source_wh
                    lot.condition_status = InventoryLot.STATUS_ACTIVE
                    lot.save(update_fields=['warehouse', 'condition_status', 'updated_at'])
                    
                    source_balance = InventoryService._increase_balance_and_lot(
                        warehouse=source_wh,
                        product=product,
                        inventory_lot=lot,
                        quantity=take,
                        increment_lot=False
                    )
                else:
                    # Non-serial (LOT or NONE)
                    source_lot = None
                    if lot:
                        source_lot, created = InventoryLot.objects.get_or_create(
                            product=product,
                            warehouse=source_wh,
                            lot_code=lot.lot_code,
                            defaults={
                                'quantity': take,
                                'supply_date': lot.supply_date,
                                'mac_1': lot.mac_1,
                                'mac_2': lot.mac_2,
                                'condition_status': InventoryLot.STATUS_ACTIVE
                            }
                        )
                        if not created:
                            source_lot = InventoryLot.objects.select_for_update().get(pk=source_lot.pk)
                            source_lot.quantity += take
                            source_lot.save(update_fields=['quantity', 'updated_at'])
                            source_lot.refresh_from_db()
                            
                    source_balance = InventoryService._increase_balance_and_lot(
                        warehouse=source_wh,
                        product=product,
                        inventory_lot=source_lot,
                        quantity=take,
                        increment_lot=False
                    )
                    
                # Register reversal movements
                InventoryService._register_movement(
                    movement_type=StockMovement.MOVEMENT_REVERSAL,
                    product=product,
                    quantity=take,
                    source_warehouse=dest_wh,
                    destination_warehouse=source_wh,
                    inventory_lot=lot,
                    reference=transfer.transfer_number,
                    notes=f"Reverse Transfer {transfer.transfer_number}",
                    balance_after_source=bal.quantity_available,
                    balance_after_destination=source_balance.quantity_available,
                    user=user
                )
                remaining -= take
                
        transfer.status = InventoryTransferRequest.STATUS_REVERSED
        transfer.reason = f"Reversed by {user.username}. Reason: {reason}"
        transfer.save()
        return transfer

    @staticmethod
    def generate_transfer_pdf(transfer_request, user=None):
        """
        Generates a professional PDF receipt for the transfer request.
        """
        buffer = BytesIO()
        doc = SimpleDocTemplate(
            buffer,
            pagesize=letter,
            rightMargin=36,
            leftMargin=36,
            topMargin=36,
            bottomMargin=36
        )
        
        styles = getSampleStyleSheet()
        title_style = ParagraphStyle(
            'DocTitle',
            parent=styles['Heading1'],
            fontName='Helvetica-Bold',
            fontSize=20,
            textColor=colors.HexColor('#1e293b'),
            spaceAfter=15
        )
        bold_style = ParagraphStyle(
            'DocBold',
            parent=styles['Normal'],
            fontName='Helvetica-Bold',
            fontSize=9,
            textColor=colors.HexColor('#334155')
        )
        normal_style = ParagraphStyle(
            'DocNormal',
            parent=styles['Normal'],
            fontName='Helvetica',
            fontSize=9,
            textColor=colors.HexColor('#334155')
        )
        
        story = []
        
        # Header Table
        header_data = [
            [
                Paragraph("<b>PROCONTEL</b><br/>Comprobante de Transferencia de Campo", title_style),
                Paragraph(
                    f"<b>Nº Transferencia:</b> {transfer_request.transfer_number}<br/>"
                    f"<b>Fecha:</b> {transfer_request.transfer_date.strftime('%d/%m/%Y')}<br/>"
                    f"<b>Estado:</b> {transfer_request.status}",
                    normal_style
                )
            ]
        ]
        header_table = Table(header_data, colWidths=[310, 230])
        header_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
        ]))
        story.append(header_table)
        story.append(Spacer(1, 10))
        
        # Origin / Destination Info
        src_name = f"{transfer_request.source_technician.first_name} {transfer_request.source_technician.last_name}" if transfer_request.source_technician else "N/A"
        if transfer_request.source_squad:
            src_name += f" (Cuadrilla: {transfer_request.source_squad.name})"
            
        dest_name = f"{transfer_request.destination_technician.first_name} {transfer_request.destination_technician.last_name}" if transfer_request.destination_technician else "N/A"
        if transfer_request.destination_squad:
            dest_name += f" (Cuadrilla: {transfer_request.destination_squad.name})"
            
        requested_by_name = f"{transfer_request.requested_by.first_name} {transfer_request.requested_by.last_name}" if transfer_request.requested_by else "N/A"
        received_by_name = f"{transfer_request.received_by.first_name} {transfer_request.received_by.last_name}" if transfer_request.received_by else "N/A"
        approved_by_name = f"{transfer_request.approved_by.first_name} {transfer_request.approved_by.last_name}" if transfer_request.approved_by else "N/A"
        
        details_data = [
            [Paragraph("<b>Origen:</b>", bold_style), Paragraph(src_name, normal_style),
             Paragraph("<b>Destino:</b>", bold_style), Paragraph(dest_name, normal_style)],
            [Paragraph("<b>Solicitado por:</b>", bold_style), Paragraph(requested_by_name, normal_style),
             Paragraph("<b>Recibido por (Confirmó):</b>", bold_style), Paragraph(received_by_name, normal_style)],
            [Paragraph("<b>Aprobador:</b>", bold_style), Paragraph(approved_by_name, normal_style),
             Paragraph("<b>Bodega Origen:</b>", bold_style), Paragraph(transfer_request.source_warehouse.name, normal_style)]
        ]
        details_table = Table(details_data, colWidths=[100, 170, 100, 170])
        details_table.setStyle(TableStyle([
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f8fafc')),
            ('PADDING', (0, 0), (-1, -1), 6),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ]))
        story.append(details_table)
        story.append(Spacer(1, 15))
        
        # Items Table Header
        table_data = [[
            Paragraph("<b>Nº</b>", bold_style),
            Paragraph("<b>SKU</b>", bold_style),
            Paragraph("<b>Descripción</b>", bold_style),
            Paragraph("<b>Identificadores</b>", bold_style),
            Paragraph("<b>Cantidad</b>", bold_style),
            Paragraph("<b>Comentario</b>", bold_style),
        ]]
        
        for idx, item in enumerate(transfer_request.items.all(), 1):
            ident_parts = []
            if item.serial_number:
                ident_parts.append(f"S/N: {item.serial_number}")
            if item.mac_address_1:
                ident_parts.append(f"MAC1: {item.mac_address_1}")
            if item.mac_address_2:
                ident_parts.append(f"MAC2: {item.mac_address_2}")
            ident_str = "<br/>".join(ident_parts) if ident_parts else "N/A"
            
            table_data.append([
                Paragraph(str(idx), normal_style),
                Paragraph(item.product.sku, normal_style),
                Paragraph(item.product.name, normal_style),
                Paragraph(ident_str, normal_style),
                Paragraph(str(item.quantity), normal_style),
                Paragraph(item.comment or "", normal_style),
            ])
            
        item_table = Table(table_data, colWidths=[30, 80, 140, 130, 50, 110])
        item_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#e2e8f0')),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
            ('PADDING', (0, 0), (-1, -1), 5),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f8fafc')]),
        ]))
        story.append(item_table)
        story.append(Spacer(1, 15))
        
        # Comments
        comments_text = transfer_request.comments or "Sin comentarios adicionales."
        if transfer_request.reason:
            comments_text += f"\nMotivo: {transfer_request.reason}"
        comments_table_data = [
            [Paragraph("<b>Comentarios / Observaciones:</b>", bold_style)],
            [Paragraph(comments_text, normal_style)]
        ]
        comments_table = Table(comments_table_data, colWidths=[540])
        comments_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f1f5f9')),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
            ('PADDING', (0, 0), (-1, -1), 6),
        ]))
        story.append(comments_table)
        story.append(Spacer(1, 35))
        
        # Signatures
        signature_data = [
            [
                Paragraph("___________________________<br/><b>Firma Técnico Origen</b><br/>" + requested_by_name, normal_style),
                Paragraph("___________________________<br/><b>Firma Técnico Destino</b><br/>" + received_by_name, normal_style),
                Paragraph("___________________________<br/><b>Firma Supervisor</b><br/>" + approved_by_name, normal_style),
            ]
        ]
        signature_table = Table(signature_data, colWidths=[180, 180, 180])
        signature_table.setStyle(TableStyle([
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 10),
        ]))
        
        story.append(KeepTogether([signature_table]))
        
        doc.build(story)
        pdf_content = buffer.getvalue()
        buffer.close()
        return pdf_content

