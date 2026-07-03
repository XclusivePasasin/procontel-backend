from django.db import transaction
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.crypto import get_random_string
from squad_api_app.models import UserSquad
from inventory_api_app.models import Warehouse, Product, StockBalance, StockMovement
from inventory_api_app.services import InventoryService, InventoryReversalService
from .models import ServiceCatalog, ServiceRequestReport, ServiceReportItem, ServiceReportMaterial, ServiceReportChangeLog

class ServiceRequestService:
    @staticmethod
    @transaction.atomic
    def create_report(*, user, data):
        """
        Creates a service request report as a draft or as a completed report.
        Drafts do not consume inventory. Completed reports consume inventory atomically.
        """
        is_draft = data.get('is_draft', False)
        request_number = data.get('request_number') or ServiceRequestService._generate_draft_request_number(user)
        nd_identifier = data.get('nd_identifier', '')
        date_msv = data.get('date_msv')
        tv_additional_qty = data.get('tv_additional_qty', 0)
        comments = data.get('comments', '')
        services_data = data.get('services', [])
        materials_data = data.get('materials', [])

        # 1. Resolve technician's squad
        user_squad_profile = UserSquad.objects.filter(user=user).first()
        squad = user_squad_profile.squad if user_squad_profile else None

        report = ServiceRequestReport.objects.create(
            request_number=request_number,
            nd_identifier=nd_identifier,
            date_msv=date_msv,
            technician=user,
            squad=squad,
            tv_additional_qty=tv_additional_qty,
            comments=comments,
            status=ServiceRequestReport.STATUS_DRAFT if is_draft else ServiceRequestReport.STATUS_COMPLETED,
        )

        ServiceRequestService._replace_report_services(report=report, services_data=services_data)
        ServiceRequestService._store_materials_without_consumption(report=report, materials_data=materials_data)

        if not is_draft:
            ServiceRequestService._complete_report(report=report, user=user, materials_data=materials_data)

        return report

    @staticmethod
    def _generate_draft_request_number(user):
        while True:
            request_number = f'DRAFT-{user.id}-{timezone.now().strftime("%Y%m%d%H%M%S")}-{get_random_string(4).upper()}'
            if not ServiceRequestReport.objects.filter(request_number=request_number).exists():
                return request_number

    @staticmethod
    def _replace_report_services(*, report, services_data):
        report.services.all().delete()
        for svc_entry in services_data:
            svc_id = svc_entry.get('service_id')
            if not svc_id:
                raise ValidationError('Each service entry must have a service_id.')
            
            try:
                service = ServiceCatalog.objects.get(id=svc_id, is_active=True)
            except ServiceCatalog.DoesNotExist:
                raise ValidationError(f'Service with ID {svc_id} does not exist or is inactive.')

            ServiceReportItem.objects.create(
                report=report,
                service=service
            )

    @staticmethod
    def _store_materials_without_consumption(*, report, materials_data):
        report.materials.all().delete()
        for mat_entry in materials_data:
            product_id = mat_entry.get('product_id')
            qty = mat_entry.get('quantity', 1)
            serial_number = mat_entry.get('serial_number')

            if not product_id:
                raise ValidationError('Each material entry must have a product_id.')

            try:
                product = Product.objects.get(id=product_id, is_active=True)
            except Product.DoesNotExist:
                raise ValidationError(f'Product with ID {product_id} does not exist or is inactive.')

            ServiceRequestService._validate_material(product=product, quantity=qty, serial_number=serial_number)
            ServiceReportMaterial.objects.create(
                report=report,
                product=product,
                serial_number=serial_number,
                quantity=qty,
            )

    @staticmethod
    def _validate_material(*, product, quantity, serial_number):
        if product.tracking_type == Product.TRACKING_SERIAL:
            if quantity != 1:
                raise ValidationError(f'Product {product.sku} is SERIAL tracked and quantity must be 1.')
            if not serial_number:
                raise ValidationError(f'serial_number is required for SERIAL tracked product {product.sku}.')
        elif quantity <= 0:
            raise ValidationError(f'Quantity must be greater than zero for product {product.sku}.')

    @staticmethod
    def _validate_completion(report):
        if not report.request_number:
            raise ValidationError('request_number is required to complete the request.')
        if not report.nd_identifier:
            raise ValidationError('nd_identifier is required to complete the request.')
        if not report.date_msv:
            raise ValidationError('date_msv is required to complete the request.')
        if not report.services.exists():
            raise ValidationError('At least one service is required to complete the request.')

    @staticmethod
    def _consume_report_materials(*, report, user, warehouse):
        pending_materials = list(report.materials.select_related('product').filter(stock_movement__isnull=True))
        for material in pending_materials:
            product = material.product
            qty = material.quantity
            serial_number = material.serial_number

            if product.tracking_type == Product.TRACKING_SERIAL:
                if qty != 1:
                    raise ValidationError(f'Product {product.sku} is SERIAL tracked and quantity must be 1.')
                if not serial_number:
                    raise ValidationError(f'serial_number is required for SERIAL tracked product {product.sku}.')
            else:
                if qty <= 0:
                    raise ValidationError(f'Quantity must be greater than zero for product {product.sku}.')

            # Consume stock safely from warehouse (triggers PEPS/FIFO and StockMovement logging)
            # Reference field stores the request number
            allocations, movements = InventoryService.consume_stock(
                warehouse=warehouse,
                product=product,
                quantity=qty,
                serial_number=serial_number,
                reference=report.request_number,
                user=user,
                return_movements=True
            )

            material.delete()
            for mov in movements:
                ServiceReportMaterial.objects.create(
                    report=report,
                    product=product,
                    serial_number=mov.inventory_lot.serial_number if (mov.inventory_lot and product.tracking_type == Product.TRACKING_SERIAL) else serial_number,
                    quantity=mov.quantity,
                    stock_movement=mov
                )

        return report

    @staticmethod
    def _complete_report(*, report, user, materials_data=None):
        warehouse = _resolve_warehouse(report)
        ServiceRequestService._validate_completion(report)
        ServiceRequestService._consume_report_materials(report=report, user=user, warehouse=warehouse)
        old_status = report.status
        report.status = ServiceRequestReport.STATUS_COMPLETED
        report.save(update_fields=['status', 'updated_at'])
        if old_status != ServiceRequestReport.STATUS_COMPLETED:
            ServiceReportChangeLog.objects.create(
                report=report,
                changed_by=user,
                field_name="status",
                old_value=old_status,
                new_value=ServiceRequestReport.STATUS_COMPLETED,
                change_type=ServiceReportChangeLog.CHANGE_TYPE_STATUS,
                reason="Request completed by technician"
            )
        return report

    @staticmethod
    @transaction.atomic
    def complete_report(*, report, data, user):
        if report.technician != user:
            raise ValidationError("You can only complete your own service requests.")
        if report.status not in [ServiceRequestReport.STATUS_DRAFT, ServiceRequestReport.STATUS_RETURNED_FOR_CORRECTION]:
            raise ValidationError("Only draft or returned requests can be completed.")

        if data:
            report.request_number = data.get('request_number') or report.request_number
            report.nd_identifier = data.get('nd_identifier', report.nd_identifier)
            report.date_msv = data.get('date_msv', report.date_msv)
            report.tv_additional_qty = data.get('tv_additional_qty', report.tv_additional_qty)
            report.comments = data.get('comments', report.comments)
            report.save()
            if 'services' in data:
                ServiceRequestService._replace_report_services(report=report, services_data=data.get('services') or [])
            if 'materials' in data:
                for material in list(report.materials.select_related('stock_movement')):
                    if material.stock_movement:
                        InventoryReversalService.reverse_consumption_movement(
                            stock_movement=material.stock_movement,
                            supervisor=user,
                            reason="Request completion update"
                        )
                ServiceRequestService._store_materials_without_consumption(
                    report=report,
                    materials_data=data.get('materials') or [],
                )

        return ServiceRequestService._complete_report(report=report, user=user)

    @staticmethod
    @transaction.atomic
    def update_technician_report(*, report, data, user):
        """
        Updates a draft or returned report submitted by a technician.
        If previous materials were already consumed, they are reversed before storing the new version.
        """
        # 1. Update general fields
        report.nd_identifier = data.get('nd_identifier', report.nd_identifier)
        report.date_msv = data.get('date_msv', report.date_msv)
        report.tv_additional_qty = data.get('tv_additional_qty', report.tv_additional_qty)
        report.comments = data.get('comments', report.comments)
        
        # Request number change validation
        new_req_num = data.get('request_number')
        old_req_num = report.request_number
        if new_req_num and new_req_num != old_req_num:
            if ServiceRequestReport.objects.exclude(pk=report.pk).filter(request_number=new_req_num).exists():
                raise ValidationError("A service report with this request number already exists.")
            report.request_number = new_req_num
            # Keep stock movements reference consistent
            StockMovement.objects.filter(reference=old_req_num).update(reference=new_req_num)
            
        report.save()
        
        # 2. Update services
        services_data = data.get('services', [])
        current_services = {item.service_id: item for item in report.services.all()}
        new_service_ids = {entry.get('service_id') for entry in services_data if entry.get('service_id')}
        
        for sid in set(current_services.keys()) - new_service_ids:
            current_services[sid].delete()
            
        for sid in new_service_ids - set(current_services.keys()):
            try:
                service = ServiceCatalog.objects.get(id=sid, is_active=True)
            except ServiceCatalog.DoesNotExist:
                raise ValidationError(f"Service with ID {sid} does not exist or is inactive.")
            ServiceReportItem.objects.create(report=report, service=service)
            
        # 3. Revert and update materials
        current_materials = list(report.materials.all())
        for mat in current_materials:
            if mat.stock_movement:
                InventoryReversalService.reverse_consumption_movement(
                    stock_movement=mat.stock_movement,
                    supervisor=user,
                    reason="Technician update cleanup"
                )
            mat.delete()
            
        # Consume the new materials
        warehouse = _resolve_warehouse(report)
        materials_data = data.get('materials', [])
        
        for mat_entry in materials_data:
            product_id = mat_entry.get('product_id')
            qty = mat_entry.get('quantity', 1)
            serial_number = mat_entry.get('serial_number')
            
            if not product_id:
                raise ValidationError("Each material entry must have a product_id.")
                
            try:
                product = Product.objects.get(id=product_id, is_active=True)
            except Product.DoesNotExist:
                raise ValidationError(f"Product with ID {product_id} does not exist or is inactive.")
                
            if product.tracking_type == Product.TRACKING_SERIAL:
                if qty != 1:
                    raise ValidationError(f"Product {product.sku} is SERIAL tracked and quantity must be 1.")
                if not serial_number:
                    raise ValidationError(f"serial_number is required for SERIAL product {product.sku}.")
            else:
                if qty <= 0:
                    raise ValidationError("Quantity must be greater than zero.")
                    
            allocations, movements = InventoryService.consume_stock(
                warehouse=warehouse,
                product=product,
                quantity=qty,
                serial_number=serial_number,
                reference=report.request_number,
                user=user,
                return_movements=True
            )
            
            for mov in movements:
                ServiceReportMaterial.objects.create(
                    report=report,
                    product=product,
                    serial_number=mov.inventory_lot.serial_number if (mov.inventory_lot and product.tracking_type == Product.TRACKING_SERIAL) else serial_number,
                    quantity=mov.quantity,
                    stock_movement=mov
                )
                
        ServiceReportChangeLog.objects.create(
            report=report,
            changed_by=user,
            field_name="report",
            old_value="Previous version",
            new_value="Technician correction",
            change_type=ServiceReportChangeLog.CHANGE_TYPE_GENERAL,
            reason="Technician edited the report"
        )
        return report


def _resolve_warehouse(report):
    user = report.technician
    user_squad_profile = UserSquad.objects.filter(user=user).first()
    squad = user_squad_profile.squad if user_squad_profile else None
    
    warehouse = Warehouse.objects.filter(user=user, warehouse_type=Warehouse.TYPE_TECHNICIAN, is_active=True).first()
    if not warehouse and squad:
        warehouse = Warehouse.objects.filter(squad=squad, is_active=True).first()
    if not warehouse:
        raise ValidationError("No active inventory warehouse is assigned to the technician or their squad.")
    return warehouse


class ServiceRequestReviewService:
    @staticmethod
    def list_reports_for_supervisor(filters):
        """
        Lists reports with filter support.
        """
        qs = ServiceRequestReport.objects.select_related('technician', 'squad')
        
        technician = filters.get('technician')
        squad = filters.get('squad')
        date_msv = filters.get('date_msv')
        status = filters.get('status')
        request_number = filters.get('request_number')
        nd_identifier = filters.get('nd_identifier')
        
        if technician:
            qs = qs.filter(technician_id=technician)
        if squad:
            qs = qs.filter(squad_id=squad)
        if date_msv:
            qs = qs.filter(date_msv=date_msv)
        if status:
            qs = qs.filter(status=status)
        if request_number:
            qs = qs.filter(request_number__icontains=request_number)
        if nd_identifier:
            qs = qs.filter(nd_identifier__icontains=nd_identifier)
            
        return qs

    @staticmethod
    def get_report_detail(report_id):
        try:
            return ServiceRequestReport.objects.select_related(
                'technician', 'squad', 'reviewed_by', 'approved_by', 'rejected_by'
            ).prefetch_related(
                'services__service', 'materials__product', 'materials__stock_movement', 'change_logs__changed_by'
            ).get(id=report_id)
        except ServiceRequestReport.DoesNotExist:
            raise ValidationError(f"Report with ID {report_id} does not exist.")

    @staticmethod
    @transaction.atomic
    def update_report_general_fields(report_id, data, supervisor, reason):
        if not reason or reason.strip() == "":
            raise ValidationError("A reason is required to modify general fields.")
            
        report = ServiceRequestReport.objects.select_for_update().get(id=report_id)
        if report.status == ServiceRequestReport.STATUS_AUTHORIZED:
            raise ValidationError("Cannot modify an AUTHORIZED report.")
            
        fields = ['request_number', 'nd_identifier', 'date_msv', 'tv_additional_qty', 'comments']
        changes = []
        
        for field in fields:
            if field in data:
                old_val = getattr(report, field)
                new_val = data[field]
                
                old_str = str(old_val) if old_val is not None else ""
                new_str = str(new_val) if new_val is not None else ""
                
                if old_str != new_str:
                    setattr(report, field, new_val)
                    changes.append((field, old_str, new_str))
                    
                    if field == 'request_number':
                        # Keep references consistent in StockMovements generated for this report
                        StockMovement.objects.filter(reference=old_str).update(reference=new_str)
                        
        if changes:
            report.save()
            for field, old, new in changes:
                ServiceReportChangeLog.objects.create(
                    report=report,
                    changed_by=supervisor,
                    field_name=field,
                    old_value=old,
                    new_value=new,
                    change_type=ServiceReportChangeLog.CHANGE_TYPE_GENERAL,
                    reason=reason
                )
        return report

    @staticmethod
    @transaction.atomic
    def update_report_services(report_id, services_data, supervisor, reason):
        if not reason or reason.strip() == "":
            raise ValidationError("A reason is required to update services.")
            
        report = ServiceRequestReport.objects.select_for_update().get(id=report_id)
        if report.status == ServiceRequestReport.STATUS_AUTHORIZED:
            raise ValidationError("Cannot modify an AUTHORIZED report.")
            
        current_services = {item.service_id: item for item in report.services.all()}
        new_service_ids = set()
        
        for entry in services_data:
            sid = entry.get('service_id')
            if not sid:
                raise ValidationError("Each service entry must have a service_id.")
            new_service_ids.add(sid)
            
        added_ids = new_service_ids - set(current_services.keys())
        removed_ids = set(current_services.keys()) - new_service_ids
        
        for sid in removed_ids:
            item = current_services[sid]
            service_name = item.service.name
            item.delete()
            ServiceReportChangeLog.objects.create(
                report=report,
                changed_by=supervisor,
                field_name="service",
                old_value=service_name,
                new_value="",
                change_type=ServiceReportChangeLog.CHANGE_TYPE_SVC_DEL,
                reason=reason
            )
            
        for sid in added_ids:
            try:
                service = ServiceCatalog.objects.get(id=sid, is_active=True)
            except ServiceCatalog.DoesNotExist:
                raise ValidationError(f"Service with ID {sid} does not exist or is inactive.")
                
            ServiceReportItem.objects.create(report=report, service=service)
            ServiceReportChangeLog.objects.create(
                report=report,
                changed_by=supervisor,
                field_name="service",
                old_value="",
                new_value=service.name,
                change_type=ServiceReportChangeLog.CHANGE_TYPE_SVC_ADD,
                reason=reason
            )
        return report

    @staticmethod
    @transaction.atomic
    def add_report_material(report_id, material_data, supervisor, reason):
        if not reason or reason.strip() == "":
            raise ValidationError("A reason is required to add materials.")
            
        report = ServiceRequestReport.objects.select_for_update().get(id=report_id)
        if report.status == ServiceRequestReport.STATUS_AUTHORIZED:
            raise ValidationError("Cannot modify an AUTHORIZED report.")
            
        warehouse = _resolve_warehouse(report)
        product_id = material_data.get('product_id')
        qty = material_data.get('quantity', 1)
        serial_number = material_data.get('serial_number')
        
        if not product_id:
            raise ValidationError("product_id is required.")
            
        try:
            product = Product.objects.get(id=product_id, is_active=True)
        except Product.DoesNotExist:
            raise ValidationError(f"Product with ID {product_id} does not exist or is inactive.")
            
        if product.tracking_type == Product.TRACKING_SERIAL:
            if qty != 1:
                raise ValidationError(f"Product {product.sku} is SERIAL tracked and quantity must be 1.")
            if not serial_number:
                raise ValidationError(f"serial_number is required for SERIAL product {product.sku}.")
        else:
            if qty <= 0:
                raise ValidationError("Quantity must be greater than zero.")
                
        allocations, movements = InventoryService.consume_stock(
            warehouse=warehouse,
            product=product,
            quantity=qty,
            serial_number=serial_number,
            reference=report.request_number,
            user=supervisor,
            return_movements=True
        )
        
        for mov in movements:
            ServiceReportMaterial.objects.create(
                report=report,
                product=product,
                serial_number=mov.inventory_lot.serial_number if (mov.inventory_lot and product.tracking_type == Product.TRACKING_SERIAL) else serial_number,
                quantity=mov.quantity,
                stock_movement=mov
            )
            
        ServiceReportChangeLog.objects.create(
            report=report,
            changed_by=supervisor,
            field_name="material",
            old_value="",
            new_value=f"{product.sku} (Qty: {qty}, SN: {serial_number or ''})",
            change_type=ServiceReportChangeLog.CHANGE_TYPE_MAT_ADD,
            reason=reason
        )
        return report

    @staticmethod
    @transaction.atomic
    def update_report_material(report_material_id, new_data, supervisor, reason):
        if not reason or reason.strip() == "":
            raise ValidationError("A reason is required to update material.")
            
        material = ServiceReportMaterial.objects.select_for_update().select_related('report', 'product', 'stock_movement').get(id=report_material_id)
        report = material.report
        
        if report.status == ServiceRequestReport.STATUS_AUTHORIZED:
            raise ValidationError("Cannot modify an AUTHORIZED report.")
            
        warehouse = _resolve_warehouse(report)
        old_product = material.product
        old_qty = material.quantity
        old_serial = material.serial_number
        
        new_product_id = new_data.get('product_id', old_product.id)
        new_qty = new_data.get('quantity', old_qty)
        new_serial = new_data.get('serial_number', old_serial)
        
        try:
            new_product = Product.objects.get(id=new_product_id, is_active=True)
        except Product.DoesNotExist:
            raise ValidationError(f"Product with ID {new_product_id} does not exist or is inactive.")
            
        if old_product != new_product:
            # Caso A: Cambiar producto
            if material.stock_movement:
                InventoryReversalService.reverse_consumption_movement(
                    stock_movement=material.stock_movement,
                    supervisor=supervisor,
                    reason=reason
                )
                
            if new_product.tracking_type == Product.TRACKING_SERIAL:
                if new_qty != 1:
                    raise ValidationError(f"Product {new_product.sku} is SERIAL tracked and quantity must be 1.")
                if not new_serial:
                    raise ValidationError(f"serial_number is required for SERIAL product {new_product.sku}.")
            else:
                if new_qty <= 0:
                    raise ValidationError("Quantity must be greater than zero.")
                    
            allocations, movements = InventoryService.consume_stock(
                warehouse=warehouse,
                product=new_product,
                quantity=new_qty,
                serial_number=new_serial,
                reference=report.request_number,
                user=supervisor,
                return_movements=True
            )
            
            primary_mov = movements[0]
            material.product = new_product
            material.quantity = primary_mov.quantity
            material.serial_number = primary_mov.inventory_lot.serial_number if (primary_mov.inventory_lot and new_product.tracking_type == Product.TRACKING_SERIAL) else new_serial
            material.stock_movement = primary_mov
            material.save()
            
            for extra_mov in movements[1:]:
                ServiceReportMaterial.objects.create(
                    report=report,
                    product=new_product,
                    serial_number=extra_mov.inventory_lot.serial_number if (extra_mov.inventory_lot and new_product.tracking_type == Product.TRACKING_SERIAL) else new_serial,
                    quantity=extra_mov.quantity,
                    stock_movement=extra_mov
                )
                
            ServiceReportChangeLog.objects.create(
                report=report,
                changed_by=supervisor,
                field_name="material",
                old_value=f"{old_product.sku} (Qty: {old_qty}, SN: {old_serial or ''})",
                new_value=f"{new_product.sku} (Qty: {new_qty}, SN: {new_serial or ''})",
                change_type=ServiceReportChangeLog.CHANGE_TYPE_MAT_REPLACE,
                reason=reason
            )
            
        elif new_qty != old_qty:
            # Caso B: Cambiar cantidad
            if old_product.tracking_type == Product.TRACKING_SERIAL:
                raise ValidationError("Cannot change quantity of a SERIAL product to a value other than 1.")
                
            diff = new_qty - old_qty
            if diff > 0:
                allocations, movements = InventoryService.consume_stock(
                    warehouse=warehouse,
                    product=new_product,
                    quantity=diff,
                    serial_number=new_serial,
                    reference=report.request_number,
                    user=supervisor,
                    return_movements=True
                )
                for mov in movements:
                    ServiceReportMaterial.objects.create(
                        report=report,
                        product=new_product,
                        serial_number=new_serial,
                        quantity=mov.quantity,
                        stock_movement=mov
                    )
            else:
                abs_diff = abs(diff)
                if old_qty < abs_diff:
                    raise ValidationError("Cannot decrease quantity below zero.")
                    
                if material.stock_movement:
                    balance = InventoryService._increase_balance_and_lot(
                        warehouse=warehouse,
                        product=new_product,
                        inventory_lot=material.stock_movement.inventory_lot,
                        quantity=abs_diff,
                        increment_lot=True
                    )
                    StockMovement.objects.create(
                        product=new_product,
                        inventory_lot=material.stock_movement.inventory_lot,
                        source_warehouse=None,
                        destination_warehouse=warehouse,
                        movement_type=StockMovement.MOVEMENT_REVERSAL,
                        quantity=abs_diff,
                        reference=report.request_number,
                        notes=f"Reversal of {abs_diff} units from movement #{material.stock_movement.id}.",
                        user=supervisor,
                        technician=material.stock_movement.technician,
                        squad=material.stock_movement.squad,
                        balance_after_destination=balance.quantity_available,
                        reversed_movement=material.stock_movement,
                        reference_type='SERVICE_REPORT_MATERIAL',
                        reason=reason,
                        created_by=supervisor
                    )
                material.quantity = new_qty
                material.save()
                
            ServiceReportChangeLog.objects.create(
                report=report,
                changed_by=supervisor,
                field_name="material_quantity",
                old_value=str(old_qty),
                new_value=str(new_qty),
                change_type=ServiceReportChangeLog.CHANGE_TYPE_MAT_QTY,
                reason=reason
            )
            
        elif new_serial != old_serial:
            # Caso C: Cambiar serie/MAC
            if old_product.tracking_type != Product.TRACKING_SERIAL:
                material.serial_number = new_serial
                material.save()
            else:
                if material.stock_movement:
                    InventoryReversalService.reverse_consumption_movement(
                        stock_movement=material.stock_movement,
                        supervisor=supervisor,
                        reason=reason
                    )
                allocations, movements = InventoryService.consume_stock(
                    warehouse=warehouse,
                    product=new_product,
                    quantity=1,
                    serial_number=new_serial,
                    reference=report.request_number,
                    user=supervisor,
                    return_movements=True
                )
                new_mov = movements[0]
                material.serial_number = new_mov.inventory_lot.serial_number
                material.stock_movement = new_mov
                material.save()
                
            ServiceReportChangeLog.objects.create(
                report=report,
                changed_by=supervisor,
                field_name="material_serial",
                old_value=old_serial or "",
                new_value=new_serial or "",
                change_type=ServiceReportChangeLog.CHANGE_TYPE_MAT_SERIAL,
                reason=reason
            )
            
        return material

    @staticmethod
    @transaction.atomic
    def remove_report_material(report_material_id, supervisor, reason):
        if not reason or reason.strip() == "":
            raise ValidationError("A reason is required to remove material.")
            
        material = ServiceReportMaterial.objects.select_for_update().select_related('report', 'product', 'stock_movement').get(id=report_material_id)
        report = material.report
        
        if report.status == ServiceRequestReport.STATUS_AUTHORIZED:
            raise ValidationError("Cannot modify an AUTHORIZED report.")
            
        if material.stock_movement:
            InventoryReversalService.reverse_consumption_movement(
                stock_movement=material.stock_movement,
                supervisor=supervisor,
                reason=reason
            )
            
        product_sku = material.product.sku
        qty = material.quantity
        serial = material.serial_number
        material.delete()
        
        ServiceReportChangeLog.objects.create(
            report=report,
            changed_by=supervisor,
            field_name="material",
            old_value=f"{product_sku} (Qty: {qty}, SN: {serial or ''})",
            new_value="",
            change_type=ServiceReportChangeLog.CHANGE_TYPE_MAT_DEL,
            reason=reason
        )
        return report

    @staticmethod
    @transaction.atomic
    def authorize_report(report_id, supervisor, comments=None):
        report = ServiceRequestReport.objects.select_for_update().get(id=report_id)
        if report.status != ServiceRequestReport.STATUS_COMPLETED:
            raise ValidationError("Only COMPLETED requests can be authorized.")
        if not report.services.exists():
            raise ValidationError("Cannot authorize a request with no services.")
            
        old_status = report.status
        report.status = ServiceRequestReport.STATUS_AUTHORIZED
        report.approved_by = supervisor
        report.approved_at = timezone.now()
        report.reviewed_by = supervisor
        report.reviewed_at = timezone.now()
        if comments:
            report.supervisor_comments = comments
        report.save()
        
        ServiceReportChangeLog.objects.create(
            report=report,
            changed_by=supervisor,
            field_name="status",
            old_value=old_status,
            new_value=ServiceRequestReport.STATUS_AUTHORIZED,
            change_type=ServiceReportChangeLog.CHANGE_TYPE_STATUS,
            reason="Request authorized by supervisor"
        )
        return report

    @staticmethod
    @transaction.atomic
    def approve_report(report_id, supervisor, comments=None):
        return ServiceRequestReviewService.authorize_report(report_id, supervisor, comments)

    @staticmethod
    @transaction.atomic
    def reject_report(report_id, supervisor, reason):
        if not reason or reason.strip() == "":
            raise ValidationError("A reason is required to reject a report.")
            
        report = ServiceRequestReport.objects.select_for_update().get(id=report_id)
        old_status = report.status
        report.status = ServiceRequestReport.STATUS_REJECTED
        report.rejected_by = supervisor
        report.rejected_at = timezone.now()
        report.supervisor_comments = reason
        report.save()
        
        ServiceReportChangeLog.objects.create(
            report=report,
            changed_by=supervisor,
            field_name="status",
            old_value=old_status,
            new_value=ServiceRequestReport.STATUS_REJECTED,
            change_type=ServiceReportChangeLog.CHANGE_TYPE_STATUS,
            reason=reason
        )
        return report

    @staticmethod
    @transaction.atomic
    def return_for_correction(report_id, supervisor, reason):
        if not reason or reason.strip() == "":
            raise ValidationError("A reason is required to return a report for correction.")
            
        report = ServiceRequestReport.objects.select_for_update().get(id=report_id)
        old_status = report.status
        report.status = ServiceRequestReport.STATUS_RETURNED_FOR_CORRECTION
        report.correction_reason = reason
        report.save()
        
        ServiceReportChangeLog.objects.create(
            report=report,
            changed_by=supervisor,
            field_name="status",
            old_value=old_status,
            new_value=ServiceRequestReport.STATUS_RETURNED_FOR_CORRECTION,
            change_type=ServiceReportChangeLog.CHANGE_TYPE_STATUS,
            reason=reason
        )
        return report
