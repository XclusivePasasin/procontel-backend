from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from inventory_api_app.models import InventoryLot, Product, StockMovement, Warehouse
from inventory_api_app.services import InventoryService
from squad_api_app.models import UserSquad

from .models import InventoryDocument, InventoryDocumentLine


class InventoryDocumentService:
    @staticmethod
    def create_stock_movement(*, movement_type, product, quantity, source_warehouse=None, destination_warehouse=None, inventory_lot=None, reference='', notes=''):
        return StockMovement.objects.create(
            movement_type=movement_type,
            product=product,
            quantity=quantity,
            source_warehouse=source_warehouse,
            destination_warehouse=destination_warehouse,
            inventory_lot=inventory_lot,
            reference=reference,
            notes=notes,
        )

    @staticmethod
    def update_stock_balance(*, source_warehouse, destination_warehouse, product, quantity, serial_number=None, reference='', movement_type=StockMovement.MOVEMENT_TRANSFER, lot_condition_status=None):
        return InventoryService.transfer_stock(
            source_warehouse=source_warehouse,
            destination_warehouse=destination_warehouse,
            product=product,
            quantity=quantity,
            serial_number=serial_number,
            reference=reference,
            movement_type=movement_type,
            lot_condition_status=lot_condition_status,
        )

    @staticmethod
    def apply_fifo_movement(*, source_warehouse, destination_warehouse, product, quantity, reference, movement_type):
        return InventoryDocumentService.update_stock_balance(
            source_warehouse=source_warehouse,
            destination_warehouse=destination_warehouse,
            product=product,
            quantity=quantity,
            reference=reference,
            movement_type=movement_type,
        )

    @staticmethod
    def move_serial_product(*, source_warehouse, destination_warehouse, product, serial_number, reference, movement_type, lot_condition_status=None):
        return InventoryDocumentService.update_stock_balance(
            source_warehouse=source_warehouse,
            destination_warehouse=destination_warehouse,
            product=product,
            quantity=1,
            serial_number=serial_number,
            reference=reference,
            movement_type=movement_type,
            lot_condition_status=lot_condition_status,
        )

    @staticmethod
    def _get_technician(technician_id):
        technician = User.objects.select_related('squad_profile__squad').filter(pk=technician_id).first()
        if not technician:
            raise ValidationError('Technician not found.')
        profile = getattr(technician, 'squad_profile', None)
        if not profile or profile.role != UserSquad.ROLE_TECHNICIAN:
            raise ValidationError('Provided user is not a technician.')
        return technician, profile

    @staticmethod
    def _validate_status_for_approval(document):
        if document.status == InventoryDocument.STATUS_COMPLETED:
            raise ValidationError('Completed documents cannot be approved again.')
        if document.status != InventoryDocument.STATUS_PENDING_APPROVAL:
            raise ValidationError('Only PENDING_APPROVAL documents can be approved.')

    @staticmethod
    def _validate_can_reject(document):
        if document.status == InventoryDocument.STATUS_COMPLETED:
            raise ValidationError('Completed documents cannot be rejected.')
        if document.status != InventoryDocument.STATUS_PENDING_APPROVAL:
            raise ValidationError('Only PENDING_APPROVAL documents can be rejected.')

    @staticmethod
    def _validate_can_cancel(document):
        if document.status == InventoryDocument.STATUS_COMPLETED:
            raise ValidationError('Completed documents cannot be cancelled.')
        if document.status not in [InventoryDocument.STATUS_DRAFT, InventoryDocument.STATUS_PENDING_APPROVAL]:
            raise ValidationError('Only DRAFT or PENDING_APPROVAL documents can be cancelled.')

    @staticmethod
    def _create_line(document, line_data):
        product = Product.objects.get(pk=line_data['product_id'])
        inventory_lot = None
        inventory_lot_id = line_data.get('inventory_lot_id')
        if inventory_lot_id:
            inventory_lot = InventoryLot.objects.filter(pk=inventory_lot_id).first()
            if inventory_lot is None:
                raise ValidationError(f'Inventory lot {inventory_lot_id} does not exist.')
            if inventory_lot.product_id != product.id:
                raise ValidationError('Inventory lot does not match product.')
        return InventoryDocumentLine.objects.create(
            inventory_document=document,
            product=product,
            inventory_lot=inventory_lot,
            quantity=line_data['quantity'],
            lot_code=(line_data.get('lot_code') or ''),
            serial_number=(line_data.get('serial_number') or ''),
            mac_1=(line_data.get('mac_1') or ''),
            mac_2=(line_data.get('mac_2') or ''),
            supply_date=line_data.get('supply_date'),
            notes=(line_data.get('notes') or ''),
        )

    @staticmethod
    def _validate_unique_serials_and_macs(lines):
        serials = set()
        macs = set()
        for line in lines:
            product = Product.objects.get(pk=line['product_id'])
            if product.tracking_type == Product.TRACKING_SERIAL:
                serial_number = line.get('serial_number')
                if not serial_number:
                    raise ValidationError('SERIAL entry lines require serial_number.')
                if serial_number in serials:
                    raise ValidationError(f'Duplicate serial {serial_number} in document lines.')
                serials.add(serial_number)
                if InventoryLot.objects.filter(serial_number=serial_number).exists():
                    raise ValidationError(f'Serial {serial_number} already exists.')

                mac_1 = line.get('mac_1')
                mac_2 = line.get('mac_2')
                if not mac_1 or not mac_2:
                    raise ValidationError('SERIAL entry lines require mac_1 and mac_2.')
                for mac_value in [mac_1, mac_2]:
                    if mac_value in macs:
                        raise ValidationError(f'Duplicate MAC {mac_value} in document lines.')
                    macs.add(mac_value)
                    if InventoryLot.objects.filter(Q(mac_1=mac_value) | Q(mac_2=mac_value), quantity__gt=0).exists():
                        raise ValidationError(f'MAC {mac_value} already exists in active inventory.')

    @staticmethod
    @transaction.atomic
    def create_entry_document(*, requested_by, payload):
        destination = Warehouse.objects.filter(pk=payload['destination_warehouse_id']).first()
        if not destination:
            raise ValidationError('Destination warehouse does not exist.')
        if destination.warehouse_type != Warehouse.TYPE_CENTRAL:
            raise ValidationError('Entry destination must be a CENTRAL warehouse.')
        lines = payload.get('lines', [])
        if not lines:
            raise ValidationError('Entry document requires at least one line.')
        InventoryDocumentService._validate_unique_serials_and_macs(lines)

        document = InventoryDocument.objects.create(
            document_type=InventoryDocument.TYPE_ENTRY_FROM_CLARO,
            status=InventoryDocument.STATUS_PENDING_APPROVAL,
            destination_warehouse=destination,
            invoice_number=payload.get('invoice_number', ''),
            external_reference=payload.get('external_reference', ''),
            supplier_name=payload.get('supplier_name', ''),
            requested_by=requested_by,
            notes=payload.get('notes', ''),
        )

        for line_data in lines:
            product = Product.objects.get(pk=line_data['product_id'])
            if product.tracking_type == Product.TRACKING_LOT and not line_data.get('supply_date'):
                raise ValidationError('LOT lines require supply_date for entries.')
            if product.tracking_type == Product.TRACKING_SERIAL and not line_data.get('supply_date'):
                raise ValidationError('SERIAL lines require supply_date for entries.')
            InventoryDocumentService._create_line(document, line_data)
        return document

    @staticmethod
    @transaction.atomic
    def create_assignment_document(*, requested_by, payload):
        technician, profile = InventoryDocumentService._get_technician(payload['technician_id'])
        origin = Warehouse.objects.filter(pk=payload.get('origin_warehouse_id')).first() if payload.get('origin_warehouse_id') else InventoryService.ensure_central_warehouse()
        if not origin:
            raise ValidationError('Origin warehouse does not exist.')
        if origin.warehouse_type != Warehouse.TYPE_CENTRAL:
            raise ValidationError('Assignments must originate from CENTRAL warehouse.')
        destination = InventoryService.ensure_technician_warehouse(technician, profile.squad)
        lines = payload.get('lines', [])
        if not lines:
            raise ValidationError('Assignment document requires at least one line.')

        document = InventoryDocument.objects.create(
            document_type=InventoryDocument.TYPE_ASSIGNMENT_TO_TECHNICIAN,
            status=InventoryDocument.STATUS_PENDING_APPROVAL,
            origin_warehouse=origin,
            destination_warehouse=destination,
            technician=technician,
            squad=profile.squad,
            requested_by=requested_by,
            notes=payload.get('notes', ''),
        )

        for line_data in lines:
            product = Product.objects.get(pk=line_data['product_id'])
            if product.tracking_type == Product.TRACKING_SERIAL and not line_data.get('inventory_lot_id') and not line_data.get('serial_number'):
                raise ValidationError('SERIAL assignment lines require inventory_lot_id or serial_number.')
            InventoryDocumentService._create_line(document, line_data)
        return document

    @staticmethod
    @transaction.atomic
    def create_return_document(*, requested_by, payload):
        technician, profile = InventoryDocumentService._get_technician(payload['technician_id'])
        origin = InventoryService.ensure_technician_warehouse(technician, profile.squad)
        return_type = payload['return_type']

        destination = None
        destination_id = payload.get('destination_warehouse_id')
        if destination_id:
            destination = Warehouse.objects.filter(pk=destination_id).first()
            if not destination:
                raise ValidationError('Destination warehouse does not exist.')
        if return_type == InventoryDocument.RETURN_GOOD_CONDITION:
            destination = destination or InventoryService.ensure_central_warehouse()
            if destination.warehouse_type != Warehouse.TYPE_CENTRAL:
                raise ValidationError('GOOD_CONDITION returns must go to CENTRAL warehouse.')
        elif return_type in [InventoryDocument.RETURN_DEFECTIVE, InventoryDocument.RETURN_WARRANTY]:
            if destination is None:
                destination = Warehouse.objects.filter(warehouse_type=Warehouse.TYPE_DEFECTIVE, is_active=True).first()
            if destination is None:
                destination = Warehouse.objects.create(
                    code='DEFECTIVE',
                    name='Almacén Defectuoso',
                    warehouse_type=Warehouse.TYPE_DEFECTIVE,
                    is_active=True,
                )
            if destination.warehouse_type != Warehouse.TYPE_DEFECTIVE:
                raise ValidationError('DEFECTIVE/WARRANTY returns must go to DEFECTIVE warehouse.')

        lines = payload.get('lines', [])
        if not lines:
            raise ValidationError('Return document requires at least one line.')

        document = InventoryDocument.objects.create(
            document_type=InventoryDocument.TYPE_RETURN_FROM_TECHNICIAN,
            status=InventoryDocument.STATUS_PENDING_APPROVAL,
            return_type=return_type,
            origin_warehouse=origin,
            destination_warehouse=destination,
            technician=technician,
            squad=profile.squad,
            requested_by=requested_by,
            notes=payload.get('notes', ''),
        )

        for line_data in lines:
            product = Product.objects.get(pk=line_data['product_id'])
            if product.tracking_type == Product.TRACKING_SERIAL and not line_data.get('inventory_lot_id') and not line_data.get('serial_number'):
                raise ValidationError('SERIAL return lines require inventory_lot_id or serial_number.')
            InventoryDocumentService._create_line(document, line_data)
        return document

    @staticmethod
    @transaction.atomic
    def approve_document(*, document, approved_by):
        InventoryDocumentService._validate_status_for_approval(document)
        if not document.lines.exists():
            raise ValidationError('Cannot approve a document without lines.')

        if document.document_type == InventoryDocument.TYPE_ENTRY_FROM_CLARO:
            movements_created = InventoryDocumentService.approve_entry_document(document=document)
        elif document.document_type == InventoryDocument.TYPE_ASSIGNMENT_TO_TECHNICIAN:
            movements_created = InventoryDocumentService.approve_assignment_document(document=document)
        elif document.document_type == InventoryDocument.TYPE_RETURN_FROM_TECHNICIAN:
            movements_created = InventoryDocumentService.approve_return_document(document=document)
        else:
            raise ValidationError('Unsupported document type.')

        document.status = InventoryDocument.STATUS_COMPLETED
        document.approved_by = approved_by
        document.approved_at = timezone.now()
        document.rejected_by = None
        document.rejected_at = None
        document.rejection_reason = ''
        document.save(update_fields=['status', 'approved_by', 'approved_at', 'rejected_by', 'rejected_at', 'rejection_reason', 'updated_at'])
        return movements_created

    @staticmethod
    @transaction.atomic
    def approve_entry_document(*, document):
        if document.destination_warehouse is None:
            raise ValidationError('Entry document requires destination warehouse.')
        if document.destination_warehouse.warehouse_type != Warehouse.TYPE_CENTRAL:
            raise ValidationError('Entry document destination must be CENTRAL warehouse.')

        before = StockMovement.objects.filter(reference=document.document_number).count()
        for line in document.lines.select_related('product', 'inventory_lot'):
            if line.quantity <= 0:
                raise ValidationError('Line quantity must be greater than zero.')
            lot = InventoryService.create_inventory_entry(
                warehouse=document.destination_warehouse,
                product=line.product,
                quantity=line.quantity,
                supply_date=line.supply_date,
                lot_code=line.lot_code or None,
                serial_number=line.serial_number or None,
                mac_1=line.mac_1 or None,
                mac_2=line.mac_2 or None,
                reference=document.document_number,
            )
            line.inventory_lot = lot
            line.processed_quantity = line.quantity
            line.save(update_fields=['inventory_lot', 'processed_quantity', 'updated_at'])
        after = StockMovement.objects.filter(reference=document.document_number).count()
        return after - before

    @staticmethod
    @transaction.atomic
    def approve_assignment_document(*, document):
        if not document.origin_warehouse or not document.destination_warehouse:
            raise ValidationError('Assignment document requires origin and destination warehouses.')
        if document.origin_warehouse.warehouse_type != Warehouse.TYPE_CENTRAL:
            raise ValidationError('Assignment origin must be CENTRAL warehouse.')
        if document.destination_warehouse.warehouse_type != Warehouse.TYPE_TECHNICIAN:
            raise ValidationError('Assignment destination must be TECHNICIAN warehouse.')

        before = StockMovement.objects.filter(reference=document.document_number).count()
        for line in document.lines.select_related('product', 'inventory_lot'):
            if line.quantity <= 0:
                raise ValidationError('Line quantity must be greater than zero.')
            if line.product.tracking_type == Product.TRACKING_SERIAL:
                serial_number = line.serial_number
                if line.inventory_lot and not serial_number:
                    serial_number = line.inventory_lot.serial_number
                if not serial_number:
                    raise ValidationError('SERIAL assignment requires serial_number or inventory_lot.')
                allocations = InventoryDocumentService.move_serial_product(
                    source_warehouse=document.origin_warehouse,
                    destination_warehouse=document.destination_warehouse,
                    product=line.product,
                    serial_number=serial_number,
                    reference=document.document_number,
                    movement_type=StockMovement.MOVEMENT_ASSIGNMENT,
                )
                line.processed_quantity = 1
            else:
                allocations = InventoryDocumentService.apply_fifo_movement(
                    source_warehouse=document.origin_warehouse,
                    destination_warehouse=document.destination_warehouse,
                    product=line.product,
                    quantity=line.quantity,
                    reference=document.document_number,
                    movement_type=StockMovement.MOVEMENT_ASSIGNMENT,
                )
                line.processed_quantity = sum(a['quantity'] for a in allocations)
            line.save(update_fields=['processed_quantity', 'updated_at'])
        after = StockMovement.objects.filter(reference=document.document_number).count()
        return after - before

    @staticmethod
    @transaction.atomic
    def approve_return_document(*, document):
        if not document.origin_warehouse or not document.destination_warehouse:
            raise ValidationError('Return document requires origin and destination warehouses.')
        if document.origin_warehouse.warehouse_type != Warehouse.TYPE_TECHNICIAN:
            raise ValidationError('Return origin must be TECHNICIAN warehouse.')
        if document.return_type == InventoryDocument.RETURN_GOOD_CONDITION and document.destination_warehouse.warehouse_type != Warehouse.TYPE_CENTRAL:
            raise ValidationError('GOOD_CONDITION returns must target CENTRAL warehouse.')
        if document.return_type in [InventoryDocument.RETURN_DEFECTIVE, InventoryDocument.RETURN_WARRANTY] and document.destination_warehouse.warehouse_type != Warehouse.TYPE_DEFECTIVE:
            raise ValidationError('DEFECTIVE/WARRANTY returns must target DEFECTIVE warehouse.')

        before = StockMovement.objects.filter(reference=document.document_number).count()
        for line in document.lines.select_related('product', 'inventory_lot'):
            if line.quantity <= 0:
                raise ValidationError('Line quantity must be greater than zero.')
            serial_number = line.serial_number
            if line.product.tracking_type == Product.TRACKING_SERIAL:
                if line.inventory_lot and not serial_number:
                    serial_number = line.inventory_lot.serial_number
                if not serial_number:
                    raise ValidationError('SERIAL return requires serial_number or inventory_lot.')
                allocations = InventoryDocumentService.move_serial_product(
                    source_warehouse=document.origin_warehouse,
                    destination_warehouse=document.destination_warehouse,
                    product=line.product,
                    serial_number=serial_number,
                    reference=document.document_number,
                    movement_type=StockMovement.MOVEMENT_RETURN,
                    lot_condition_status=(
                        InventoryLot.STATUS_DEFECTIVE
                        if document.return_type == InventoryDocument.RETURN_DEFECTIVE
                        else InventoryLot.STATUS_WARRANTY
                        if document.return_type == InventoryDocument.RETURN_WARRANTY
                        else InventoryLot.STATUS_ACTIVE
                    ),
                )
            else:
                allocations = InventoryDocumentService.apply_fifo_movement(
                    source_warehouse=document.origin_warehouse,
                    destination_warehouse=document.destination_warehouse,
                    product=line.product,
                    quantity=line.quantity,
                    reference=document.document_number,
                    movement_type=StockMovement.MOVEMENT_RETURN,
                )

            if document.return_type == InventoryDocument.RETURN_DEFECTIVE:
                InventoryDocumentService._mark_allocations_as_defective(
                    product=line.product,
                    destination_warehouse=document.destination_warehouse,
                    allocations=allocations,
                )
            if document.return_type == InventoryDocument.RETURN_WARRANTY:
                InventoryDocumentService._mark_allocations_as_warranty(
                    product=line.product,
                    destination_warehouse=document.destination_warehouse,
                    allocations=allocations,
                )

            line.processed_quantity = sum(a['quantity'] for a in allocations)
            line.save(update_fields=['processed_quantity', 'updated_at'])
        after = StockMovement.objects.filter(reference=document.document_number).count()
        return after - before

    @staticmethod
    def _mark_allocations_as_defective(*, product, destination_warehouse, allocations):
        for allocation in allocations:
            serial = allocation.get('serial_number')
            lot_code = allocation.get('lot_code')
            qs = InventoryLot.objects.filter(product=product, warehouse=destination_warehouse)
            if serial:
                qs = qs.filter(serial_number=serial)
            elif lot_code:
                qs = qs.filter(lot_code=lot_code)
            qs.update(condition_status=InventoryLot.STATUS_DEFECTIVE)

    @staticmethod
    def _mark_allocations_as_warranty(*, product, destination_warehouse, allocations):
        for allocation in allocations:
            serial = allocation.get('serial_number')
            lot_code = allocation.get('lot_code')
            qs = InventoryLot.objects.filter(product=product, warehouse=destination_warehouse)
            if serial:
                qs = qs.filter(serial_number=serial)
            elif lot_code:
                qs = qs.filter(lot_code=lot_code)
            qs.update(condition_status=InventoryLot.STATUS_WARRANTY)

    @staticmethod
    @transaction.atomic
    def reject_document(*, document, rejected_by, reason):
        InventoryDocumentService._validate_can_reject(document)
        document.status = InventoryDocument.STATUS_REJECTED
        document.rejected_by = rejected_by
        document.rejected_at = timezone.now()
        document.rejection_reason = reason
        document.save(update_fields=['status', 'rejected_by', 'rejected_at', 'rejection_reason', 'updated_at'])
        return document

    @staticmethod
    @transaction.atomic
    def cancel_document(*, document, cancelled_by, reason=''):
        InventoryDocumentService._validate_can_cancel(document)
        document.status = InventoryDocument.STATUS_CANCELLED
        notes_prefix = f'Cancelled by {cancelled_by.username}'
        document.notes = f'{notes_prefix}. {reason}'.strip()
        document.save(update_fields=['status', 'notes', 'updated_at'])
        return document
