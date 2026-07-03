import os
from django.conf import settings
from django.http import HttpResponse
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError, ObjectDoesNotExist
from django.db import models
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.authentication import SessionAuthentication
from rest_framework_simplejwt.authentication import JWTAuthentication

from squad_api_app.models import UserSquad
from .models import (
    InventoryLot,
    Product,
    StockBalance,
    StockMovement,
    Warehouse,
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
from .serializers import (
    AssignStockSerializer,
    ConsumeStockSerializer,
    InventoryEntrySerializer,
    ProductSerializer,
    ReturnStockSerializer,
    RotationAlertSerializer,
    SerializedUnitSerializer,
    StockBalanceSerializer,
    StockMovementSerializer,
    TransferStockSerializer,
    WarehouseSerializer,
    InventoryImportBatchSerializer,
    InventoryImportErrorSerializer,
    InventoryOutputInvoiceSerializer,
    InventoryOutputInvoiceCreateSerializer,
    InventoryOutputInvoiceItemSerializer,
    InventoryOutputInvoiceLogSerializer,
    InventoryReturnRequestSerializer,
    InventoryReturnRequestCreateSerializer,
    InventoryReturnItemSerializer,
    InventoryTransferRequestSerializer,
    InventoryTransferRequestCreateSerializer,
    InventoryTransferItemSerializer,
)
from .services import InventoryService, InventoryImportService, InventoryOutputInvoiceService, InventoryReturnService, InventoryTransferService
from .permissions import InventoryOutputInvoicePermission, InventoryReturnPermission, InventoryTransferPermission


class ProductViewSet(viewsets.ModelViewSet):
    queryset = Product.objects.select_related('category', 'unit_of_measure').all().order_by('sku')
    serializer_class = ProductSerializer
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]


class WarehouseViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Warehouse.objects.select_related('user', 'squad').all().order_by('code')
    serializer_class = WarehouseSerializer
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]
    filterset_fields = ['warehouse_type', 'is_active', 'squad', 'user']
    search_fields = ['code', 'name', 'user__username', 'squad__name']
    ordering_fields = ['code', 'name', 'warehouse_type', 'created_at']
    ordering = ['code']


class StockViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = StockBalanceSerializer
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]
    filterset_fields = ['warehouse', 'product', 'product__category', 'product__product_type', 'product__tracking_type']
    search_fields = [
        'warehouse__code',
        'warehouse__name',
        'product__sku',
        'product__name',
        'inventory_lot__lot_code',
        'inventory_lot__serial_number',
    ]
    ordering_fields = ['quantity_available', 'updated_at', 'product__sku', 'warehouse__code']
    ordering = ['warehouse__code', 'product__sku']

    def get_queryset(self):
        return StockBalance.objects.select_related(
            'warehouse',
            'product',
            'inventory_lot',
        ).filter(quantity_available__gt=0)

    @action(detail=False, methods=['get'], url_path='low-stock')
    def low_stock(self, request):
        balances = self.get_queryset().filter(
            product__min_stock__gt=0,
            quantity_available__lte=models.F('product__min_stock'),
        )
        serializer = self.get_serializer(balances, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)


class SerializedUnitViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = SerializedUnitSerializer
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]
    filterset_fields = ['warehouse', 'product', 'condition_status']
    search_fields = ['serial_number', 'mac_1', 'mac_2', 'product__sku', 'product__name', 'warehouse__code']
    ordering_fields = ['serial_number', 'supply_date', 'created_at', 'updated_at']
    ordering = ['serial_number']

    def get_queryset(self):
        return InventoryLot.objects.select_related('product', 'warehouse').filter(
            product__tracking_type=Product.TRACKING_SERIAL,
            serial_number__isnull=False,
        )


class StockMovementViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = StockMovementSerializer
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]
    filterset_fields = ['movement_type', 'product', 'source_warehouse', 'destination_warehouse']
    search_fields = [
        'reference',
        'notes',
        'product__sku',
        'product__name',
        'inventory_lot__lot_code',
        'inventory_lot__serial_number',
    ]
    ordering_fields = ['created_at', 'movement_type', 'quantity', 'product__sku']
    ordering = ['-created_at']

    def get_queryset(self):
        return StockMovement.objects.select_related(
            'product',
            'inventory_lot',
            'source_warehouse',
            'destination_warehouse',
        ).all()


class InventoryViewSet(viewsets.ViewSet):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=['post'], url_path='entries/central')
    def create_central_entry(self, request):
        serializer = InventoryEntrySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        product = get_object_or_404(Product, pk=serializer.validated_data['product_id'])
        central_warehouse = InventoryService.ensure_central_warehouse()
        try:
            lot = InventoryService.create_inventory_entry(
                warehouse=central_warehouse,
                product=product,
                quantity=serializer.validated_data['quantity'],
                supply_date=serializer.validated_data['supply_date'],
                lot_code=serializer.validated_data.get('lot_code'),
                serial_number=serializer.validated_data.get('serial_number'),
                mac_1=serializer.validated_data.get('mac_1'),
                mac_2=serializer.validated_data.get('mac_2'),
                reference=serializer.validated_data.get('reference', ''),
            )
        except ValidationError as exc:
            return Response({'detail': exc.messages}, status=status.HTTP_400_BAD_REQUEST)
        return Response({'detail': 'Inventory entry created', 'inventory_lot_id': lot.id}, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['get'], url_path='stock/central')
    def stock_central(self, request):
        central_warehouse = InventoryService.ensure_central_warehouse()
        data = InventoryService.get_stock_for_warehouse(central_warehouse)
        return Response(data, status=status.HTTP_200_OK)

    @action(detail=True, methods=['get'], url_path='stock')
    def technician_stock(self, request, pk=None):
        try:
            user = User.objects.select_related('squad_profile__squad').get(pk=pk)
        except User.DoesNotExist:
            return Response({'detail': 'User not found.'}, status=status.HTTP_404_NOT_FOUND)
        warehouse = getattr(user, 'inventory_warehouse', None)
        if warehouse is None:
            return Response({'detail': 'Technician warehouse not found.'}, status=status.HTTP_404_NOT_FOUND)
        data = InventoryService.get_stock_for_warehouse(warehouse)
        return Response(data, status=status.HTTP_200_OK)

    @action(detail=False, methods=['post'], url_path='assign')
    def assign_products(self, request):
        serializer = AssignStockSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            product = get_object_or_404(Product, pk=serializer.validated_data['product_id'])
            technician = get_object_or_404(User.objects.select_related('squad_profile__squad'), pk=serializer.validated_data['technician_user_id'])
            technician_profile = technician.squad_profile
            technician_warehouse = InventoryService.ensure_technician_warehouse(
                technician,
                technician_profile.squad,
            )
        except ObjectDoesNotExist:
            return Response({'detail': 'Technician user must belong to an active squad.'}, status=status.HTTP_400_BAD_REQUEST)
        except ValidationError as exc:
            return Response({'detail': exc.messages}, status=status.HTTP_400_BAD_REQUEST)
        central_warehouse = InventoryService.ensure_central_warehouse()
        try:
            allocations = InventoryService.assign_products_to_technician(
                source_warehouse=central_warehouse,
                destination_warehouse=technician_warehouse,
                product=product,
                quantity=serializer.validated_data.get('quantity') or 1,
                serial_number=serializer.validated_data.get('serial_number') or None,
                reference=serializer.validated_data.get('reference', ''),
            )
        except ValidationError as exc:
            return Response({'detail': exc.messages}, status=status.HTTP_400_BAD_REQUEST)
        return Response({'detail': 'Products assigned', 'allocations': allocations}, status=status.HTTP_200_OK)

    @action(detail=False, methods=['post'], url_path='transfer')
    def transfer_products(self, request):
        serializer = TransferStockSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        product = get_object_or_404(Product, pk=serializer.validated_data['product_id'])
        source_warehouse = get_object_or_404(Warehouse, pk=serializer.validated_data['source_warehouse_id'])
        destination_warehouse = get_object_or_404(Warehouse, pk=serializer.validated_data['destination_warehouse_id'])
        try:
            allocations = InventoryService.transfer_stock(
                source_warehouse=source_warehouse,
                destination_warehouse=destination_warehouse,
                product=product,
                quantity=serializer.validated_data.get('quantity') or 1,
                serial_number=serializer.validated_data.get('serial_number') or None,
                reference=serializer.validated_data.get('reference', ''),
            )
        except ValidationError as exc:
            return Response({'detail': exc.messages}, status=status.HTTP_400_BAD_REQUEST)
        return Response({'detail': 'Products transferred', 'allocations': allocations}, status=status.HTTP_200_OK)

    @action(detail=False, methods=['post'], url_path='returns')
    def return_products(self, request):
        serializer = ReturnStockSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        product = get_object_or_404(Product, pk=serializer.validated_data['product_id'])
        technician = get_object_or_404(User.objects.select_related('squad_profile__squad'), pk=serializer.validated_data['technician_user_id'])
        try:
            technician_profile = technician.squad_profile
            technician_warehouse = InventoryService.ensure_technician_warehouse(
                technician,
                technician_profile.squad,
            )
        except ObjectDoesNotExist:
            return Response({'detail': 'Technician user must belong to an active squad.'}, status=status.HTTP_400_BAD_REQUEST)
        except ValidationError as exc:
            return Response({'detail': exc.messages}, status=status.HTTP_400_BAD_REQUEST)
        central_warehouse = InventoryService.ensure_central_warehouse()
        try:
            allocations = InventoryService.return_stock(
                source_warehouse=technician_warehouse,
                destination_warehouse=central_warehouse,
                product=product,
                quantity=serializer.validated_data.get('quantity') or 1,
                serial_number=serializer.validated_data.get('serial_number') or None,
                reference=serializer.validated_data.get('reference', ''),
            )
        except ValidationError as exc:
            return Response({'detail': exc.messages}, status=status.HTTP_400_BAD_REQUEST)
        return Response({'detail': 'Products returned to central warehouse', 'allocations': allocations}, status=status.HTTP_200_OK)

    @action(detail=False, methods=['post'], url_path='consume')
    def consume_products(self, request):
        serializer = ConsumeStockSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        product = get_object_or_404(Product, pk=serializer.validated_data['product_id'])
        warehouse = get_object_or_404(Warehouse, pk=serializer.validated_data['warehouse_id'])
        try:
            allocations = InventoryService.consume_stock(
                warehouse=warehouse,
                product=product,
                quantity=serializer.validated_data.get('quantity') or 1,
                serial_number=serializer.validated_data.get('serial_number') or None,
                reference=serializer.validated_data.get('reference', ''),
            )
        except ValidationError as exc:
            return Response({'detail': exc.messages}, status=status.HTTP_400_BAD_REQUEST)
        return Response({'detail': 'Products consumed', 'allocations': allocations}, status=status.HTTP_200_OK)

    @action(detail=False, methods=['get'], url_path='alerts/rotation')
    def rotation_alerts(self, request):
        lots = InventoryService.get_rotation_alerts(days_threshold=50)
        data = []
        today = timezone.now().date()
        for lot in lots:
            data.append({
                'product_id': lot.product_id,
                'product_sku': lot.product.sku,
                'product_name': lot.product.name,
                'warehouse_id': lot.warehouse_id,
                'warehouse_code': lot.warehouse.code,
                'lot_code': lot.lot_code,
                'serial_number': lot.serial_number,
                'supply_date': lot.supply_date,
                'days_in_inventory': (today - lot.supply_date).days,
                'quantity': lot.quantity,
            })
        return Response(data, status=status.HTTP_200_OK)

    @action(detail=False, methods=['get'], url_path='mb51')
    def mb51_report(self, request):
        filters = {}
        if 'sku' in request.query_params:
            filters['sku'] = request.query_params['sku']
        if 'warehouse_code' in request.query_params:
            filters['warehouse_code'] = request.query_params['warehouse_code']
        if 'movement_type' in request.query_params:
            filters['movement_type'] = request.query_params['movement_type']
        if 'start_date' in request.query_params:
            filters['start_date'] = request.query_params['start_date']
        if 'end_date' in request.query_params:
            filters['end_date'] = request.query_params['end_date']

        report_items = InventoryService.get_mb51_report_items(filters)
        return Response(report_items, status=status.HTTP_200_OK)

    @action(detail=False, methods=['get'], url_path='mb51/export')
    def mb51_export(self, request):
        filters = {}
        if 'sku' in request.query_params:
            filters['sku'] = request.query_params['sku']
        if 'warehouse_code' in request.query_params:
            filters['warehouse_code'] = request.query_params['warehouse_code']
        if 'movement_type' in request.query_params:
            filters['movement_type'] = request.query_params['movement_type']
        if 'start_date' in request.query_params:
            filters['start_date'] = request.query_params['start_date']
        if 'end_date' in request.query_params:
            filters['end_date'] = request.query_params['end_date']

        report_items = InventoryService.get_mb51_report_items(filters)
        excel_file = InventoryService.export_mb51_to_excel(report_items)
        
        response = HttpResponse(
            excel_file.read(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = 'attachment; filename="reporte_mb51.xlsx"'
        return response


class InventoryImportViewSet(viewsets.ModelViewSet):
    queryset = InventoryImportBatch.objects.all().order_by('-start_date')
    serializer_class = InventoryImportBatchSerializer
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    def create(self, request, *args, **kwargs):
        file_obj = request.FILES.get('file')
        if not file_obj:
            return Response({'error': 'No file uploaded'}, status=status.HTTP_400_BAD_REQUEST)

        upload_dir = os.path.join(settings.BASE_DIR, 'uploads')
        os.makedirs(upload_dir, exist_ok=True)

        file_path = os.path.join(upload_dir, file_obj.name)
        with open(file_path, 'wb+') as destination:
            for chunk in file_obj.chunks():
                destination.write(chunk)

        timestamp = timezone.now().strftime('%Y%m%d%H%M%S')
        import_num = f'IMP-{timestamp}'

        batch = InventoryImportBatch.objects.create(
            import_number=import_num,
            import_type='EXCEL' if file_obj.name.endswith('.xlsx') else 'CSV',
            file_name=file_obj.name,
            status=InventoryImportBatch.STATUS_DRAFT,
            user=request.user,
            observations=f'File saved at: {file_path}'
        )

        try:
            InventoryImportService.analyze_file(batch, file_path)
        except Exception as e:
            batch.status = InventoryImportBatch.STATUS_FAILED
            batch.observations = f'Analysis failed: {str(e)}'
            batch.save()
            return Response({'error': f'Analysis failed: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)

        return Response(InventoryImportBatchSerializer(batch).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='analyze')
    def analyze(self, request, pk=None):
        batch = self.get_object()
        file_path = os.path.join(settings.BASE_DIR, 'uploads', batch.file_name)
        try:
            sheets_info = InventoryImportService.analyze_file(batch, file_path)
            return Response({'detail': 'File analyzed successfully', 'sheets': sheets_info}, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'detail': f'Error analyzing file: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'], url_path='validate')
    def validate_import(self, request, pk=None):
        batch = self.get_object()
        file_path = os.path.join(settings.BASE_DIR, 'uploads', batch.file_name)
        try:
            batch = InventoryImportService.validate_batch(batch, file_path)
            return Response(InventoryImportBatchSerializer(batch).data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'detail': f'Error validating file: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'], url_path='confirm')
    def confirm_import(self, request, pk=None):
        batch = self.get_object()
        file_path = os.path.join(settings.BASE_DIR, 'uploads', batch.file_name)
        try:
            batch = InventoryImportService.confirm_batch(batch, file_path, request.user)
            return Response(InventoryImportBatchSerializer(batch).data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'detail': f'Error confirming import: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'], url_path='cancel')
    def cancel_import(self, request, pk=None):
        batch = self.get_object()
        if batch.status in (InventoryImportBatch.STATUS_COMPLETED, InventoryImportBatch.STATUS_PROCESSING):
            return Response({'detail': 'Cannot cancel a completed or processing batch.'}, status=status.HTTP_400_BAD_REQUEST)
        
        batch.status = InventoryImportBatch.STATUS_CANCELLED
        batch.save()
        return Response(InventoryImportBatchSerializer(batch).data, status=status.HTTP_200_OK)

    @action(detail=True, methods=['get'], url_path='errors')
    def get_errors(self, request, pk=None):
        batch = self.get_object()
        errors = batch.errors.all().order_by('row_number', 'id')
        return Response(InventoryImportErrorSerializer(errors, many=True).data, status=status.HTTP_200_OK)


class InventoryOutputInvoiceViewSet(viewsets.ModelViewSet):
    queryset = InventoryOutputInvoice.objects.all()
    serializer_class = InventoryOutputInvoiceSerializer
    authentication_classes = [JWTAuthentication, SessionAuthentication]
    permission_classes = [IsAuthenticated, InventoryOutputInvoicePermission]

    def get_serializer_class(self):
        if self.action == 'create':
            return InventoryOutputInvoiceCreateSerializer
        return InventoryOutputInvoiceSerializer

    def get_queryset(self):
        role = self.request.user.squad_profile.role if getattr(self.request.user, 'squad_profile', None) else None
        if self.request.user.is_superuser or self.request.user.is_staff:
            role = 'ADMIN'
            
        if role == 'TECHNICIAN':
            profile = getattr(self.request.user, 'squad_profile', None)
            squad = profile.squad if profile else None
            from django.db.models import Q
            qs = InventoryOutputInvoice.objects.filter(
                Q(technician=self.request.user) | Q(squad=squad)
            )
        else:
            qs = InventoryOutputInvoice.objects.all()
            
        status_param = self.request.query_params.get('status')
        if status_param:
            qs = qs.filter(status=status_param)
            
        tech_id = self.request.query_params.get('technician_id')
        if tech_id:
            qs = qs.filter(technician_id=tech_id)
            
        squad_id = self.request.query_params.get('squad_id')
        if squad_id:
            qs = qs.filter(squad_id=squad_id)
            
        invoice_num = self.request.query_params.get('invoice_number')
        if invoice_num:
            qs = qs.filter(invoice_number__icontains=invoice_num)
            
        start_date = self.request.query_params.get('start_date')
        if start_date:
            qs = qs.filter(output_date__gte=start_date)
            
        end_date = self.request.query_params.get('end_date')
        if end_date:
            qs = qs.filter(output_date__lte=end_date)
            
        return qs.select_related(
            'source_warehouse', 'technician', 'squad', 'delivered_by', 'authorized_by', 'created_by'
        ).prefetch_related('items__product', 'logs__changed_by')

    @action(detail=True, methods=['post'], url_path='submit')
    def submit(self, request, pk=None):
        invoice = self.get_object()
        try:
            invoice = InventoryOutputInvoiceService.submit_invoice(invoice.id, request.user)
            return Response(InventoryOutputInvoiceSerializer(invoice).data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({'detail': e.messages if hasattr(e, 'messages') else str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'], url_path='confirm')
    def confirm(self, request, pk=None):
        invoice = self.get_object()
        try:
            invoice = InventoryOutputInvoiceService.confirm_invoice(invoice.id, request.user)
            return Response(InventoryOutputInvoiceSerializer(invoice).data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({'detail': e.messages if hasattr(e, 'messages') else str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'], url_path='cancel')
    def cancel(self, request, pk=None):
        invoice = self.get_object()
        reason = request.data.get('reason')
        if not reason:
            return Response({'detail': 'Reason is required to cancel the invoice.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            invoice = InventoryOutputInvoiceService.cancel_invoice(invoice.id, request.user, reason)
            return Response(InventoryOutputInvoiceSerializer(invoice).data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({'detail': e.messages if hasattr(e, 'messages') else str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'], url_path='reverse')
    def reverse(self, request, pk=None):
        invoice = self.get_object()
        reason = request.data.get('reason')
        if not reason:
            return Response({'detail': 'Reason is required to reverse the invoice.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            invoice = InventoryOutputInvoiceService.reverse_invoice(invoice.id, request.user, reason)
            return Response(InventoryOutputInvoiceSerializer(invoice).data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({'detail': e.messages if hasattr(e, 'messages') else str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['get'], url_path='pdf')
    def pdf(self, request, pk=None):
        invoice = self.get_object()
        try:
            pdf_bytes = InventoryOutputInvoiceService.generate_invoice_pdf(invoice.id, request.user)
            response = HttpResponse(pdf_bytes, content_type='application/pdf')
            response['Content-Disposition'] = f'attachment; filename="{invoice.invoice_number}.pdf"'
            return response
        except ValidationError as e:
            return Response({'detail': e.messages if hasattr(e, 'messages') else str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'], url_path='items')
    def add_item(self, request, pk=None):
        invoice = self.get_object()
        serializer = InventoryOutputInvoiceItemSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        item_data = {
            'product_id': serializer.validated_data['product'].id,
            'quantity': serializer.validated_data.get('quantity', 1),
            'serial_number': serializer.validated_data.get('serial_number'),
            'mac_address_1': serializer.validated_data.get('mac_address_1'),
            'mac_address_2': serializer.validated_data.get('mac_address_2'),
            'comment': serializer.validated_data.get('comment', '')
        }
        try:
            item = InventoryOutputInvoiceService.add_invoice_item(invoice.id, item_data, request.user)
            return Response(InventoryOutputInvoiceItemSerializer(item).data, status=status.HTTP_201_CREATED)
        except ValidationError as e:
            return Response({'detail': e.messages if hasattr(e, 'messages') else str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['delete'], url_path='items/(?P<item_id>[0-9]+)')
    def remove_item(self, request, pk=None, item_id=None):
        invoice = self.get_object()
        reason = request.data.get('reason', '')
        try:
            InventoryOutputInvoiceService.remove_invoice_item(item_id, request.user, reason)
            return Response({'detail': 'Item removed successfully.'}, status=status.HTTP_204_NO_CONTENT)
        except ValidationError as e:
            return Response({'detail': e.messages if hasattr(e, 'messages') else str(e)}, status=status.HTTP_400_BAD_REQUEST)


class InventoryReturnViewSet(viewsets.ModelViewSet):
    queryset = InventoryReturnRequest.objects.all()
    serializer_class = InventoryReturnRequestSerializer
    authentication_classes = [JWTAuthentication, SessionAuthentication]
    permission_classes = [IsAuthenticated, InventoryReturnPermission]

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        
        # Check user role
        profile = getattr(user, 'squad_profile', None)
        role = profile.role if profile else None
        if user.is_superuser or user.is_staff:
            role = UserSquad.ROLE_ADMIN
            
        if role == UserSquad.ROLE_TECHNICIAN:
            squad = profile.squad if profile else None
            if squad:
                qs = qs.filter(Q(technician=user) | Q(squad=squad))
            else:
                qs = qs.filter(technician=user)
                
        # Optional filters
        status_filter = self.request.query_params.get('status')
        if status_filter:
            qs = qs.filter(status=status_filter)
            
        tech_filter = self.request.query_params.get('technician')
        if tech_filter:
            qs = qs.filter(technician_id=tech_filter)
            
        squad_filter = self.request.query_params.get('squad')
        if squad_filter:
            qs = qs.filter(squad_id=squad_filter)
            
        date_filter = self.request.query_params.get('date')
        if date_filter:
            qs = qs.filter(return_date=date_filter)
            
        num_filter = self.request.query_params.get('return_number')
        if num_filter:
            qs = qs.filter(return_number__icontains=num_filter)
            
        invoice_filter = self.request.query_params.get('output_invoice')
        if invoice_filter:
            qs = qs.filter(output_invoice_id=invoice_filter)
            
        return qs

    def get_serializer_class(self):
        if self.action == 'create':
            return InventoryReturnRequestCreateSerializer
        return InventoryReturnRequestSerializer

    @action(detail=False, methods=['get'], url_path='returnable-items/(?P<invoice_id>[0-9]+)')
    def returnable_items(self, request, invoice_id=None):
        try:
            items = InventoryReturnService.get_returnable_items_from_invoice(invoice_id, request.user)
            return Response(items, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({'detail': e.messages if hasattr(e, 'messages') else str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'], url_path='submit')
    def submit(self, request, pk=None):
        try:
            ret = InventoryReturnService.submit_return(pk, request.user)
            return Response(InventoryReturnRequestSerializer(ret).data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({'detail': e.messages if hasattr(e, 'messages') else str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'], url_path='receive')
    def receive(self, request, pk=None):
        items_conditions = request.data.get('items_conditions', [])
        if not items_conditions:
            return Response({'detail': 'items_conditions is required.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            ret = InventoryReturnService.receive_return_physically(pk, request.user, items_conditions)
            return Response(InventoryReturnRequestSerializer(ret).data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({'detail': e.messages if hasattr(e, 'messages') else str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'], url_path='approve')
    def approve(self, request, pk=None):
        try:
            ret = InventoryReturnService.approve_return(pk, request.user)
            return Response(InventoryReturnRequestSerializer(ret).data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({'detail': e.messages if hasattr(e, 'messages') else str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'], url_path='reject')
    def reject(self, request, pk=None):
        reason = request.data.get('reason')
        if not reason:
            return Response({'detail': 'Reason is required to reject a return.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            ret = InventoryReturnService.reject_return(pk, request.user, reason)
            return Response(InventoryReturnRequestSerializer(ret).data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({'detail': e.messages if hasattr(e, 'messages') else str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'], url_path='cancel')
    def cancel(self, request, pk=None):
        reason = request.data.get('reason')
        try:
            ret = InventoryReturnService.cancel_return(pk, request.user, reason)
            return Response(InventoryReturnRequestSerializer(ret).data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({'detail': e.messages if hasattr(e, 'messages') else str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'], url_path='reverse')
    def reverse(self, request, pk=None):
        reason = request.data.get('reason')
        if not reason:
            return Response({'detail': 'Reason is required to reverse a return.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            ret = InventoryReturnService.reverse_return(pk, request.user, reason)
            return Response(InventoryReturnRequestSerializer(ret).data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({'detail': e.messages if hasattr(e, 'messages') else str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['get'], url_path='pdf')
    def pdf(self, request, pk=None):
        return_req = self.get_object()
        try:
            pdf_bytes = InventoryReturnService.generate_return_pdf(return_req, request.user)
            response = HttpResponse(pdf_bytes, content_type='application/pdf')
            response['Content-Disposition'] = f'attachment; filename="{return_req.return_number}.pdf"'
            return response
        except ValidationError as e:
            return Response({'detail': e.messages if hasattr(e, 'messages') else str(e)}, status=status.HTTP_400_BAD_REQUEST)


class InventoryTransferViewSet(viewsets.ModelViewSet):
    queryset = InventoryTransferRequest.objects.all()
    serializer_class = InventoryTransferRequestSerializer
    authentication_classes = [JWTAuthentication, SessionAuthentication]
    permission_classes = [IsAuthenticated, InventoryTransferPermission]

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        
        # Check user role
        profile = getattr(user, 'squad_profile', None)
        role = profile.role if profile else None
        if user.is_superuser or user.is_staff:
            role = UserSquad.ROLE_ADMIN
            
        if role == UserSquad.ROLE_TECHNICIAN:
            squad = profile.squad if profile else None
            if squad:
                qs = qs.filter(
                    Q(requested_by=user) |
                    Q(source_technician=user) |
                    Q(destination_technician=user) |
                    Q(source_squad=squad) |
                    Q(destination_squad=squad)
                )
            else:
                qs = qs.filter(
                    Q(requested_by=user) |
                    Q(source_technician=user) |
                    Q(destination_technician=user)
                )
                
        # Optional filters
        status_filter = self.request.query_params.get('status')
        if status_filter:
            qs = qs.filter(status=status_filter)
            
        src_tech_filter = self.request.query_params.get('source_technician')
        if src_tech_filter:
            qs = qs.filter(source_technician_id=src_tech_filter)
            
        dest_tech_filter = self.request.query_params.get('destination_technician')
        if dest_tech_filter:
            qs = qs.filter(destination_technician_id=dest_tech_filter)
            
        src_squad_filter = self.request.query_params.get('source_squad')
        if src_squad_filter:
            qs = qs.filter(source_squad_id=src_squad_filter)
            
        dest_squad_filter = self.request.query_params.get('destination_squad')
        if dest_squad_filter:
            qs = qs.filter(destination_squad_id=dest_squad_filter)
            
        date_filter = self.request.query_params.get('date')
        if date_filter:
            qs = qs.filter(transfer_date=date_filter)
            
        num_filter = self.request.query_params.get('transfer_number')
        if num_filter:
            qs = qs.filter(transfer_number__icontains=num_filter)
            
        return qs

    def get_serializer_class(self):
        if self.action == 'create':
            return InventoryTransferRequestCreateSerializer
        return InventoryTransferRequestSerializer

    @action(detail=True, methods=['post'], url_path='submit')
    def submit(self, request, pk=None):
        try:
            transfer = InventoryTransferService.submit_transfer(pk, request.user)
            return Response(InventoryTransferRequestSerializer(transfer).data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({'detail': e.messages if hasattr(e, 'messages') else str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'], url_path='confirm-received')
    def confirm_received(self, request, pk=None):
        try:
            transfer = InventoryTransferService.confirm_transfer_received(pk, request.user)
            return Response(InventoryTransferRequestSerializer(transfer).data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({'detail': e.messages if hasattr(e, 'messages') else str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'], url_path='approve')
    def approve(self, request, pk=None):
        try:
            transfer = InventoryTransferService.approve_transfer(pk, request.user)
            return Response(InventoryTransferRequestSerializer(transfer).data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({'detail': e.messages if hasattr(e, 'messages') else str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'], url_path='reject')
    def reject(self, request, pk=None):
        reason = request.data.get('reason')
        if not reason:
            return Response({'detail': 'Reason is required to reject a transfer.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            transfer = InventoryTransferService.reject_transfer(pk, request.user, reason)
            return Response(InventoryTransferRequestSerializer(transfer).data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({'detail': e.messages if hasattr(e, 'messages') else str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'], url_path='cancel')
    def cancel(self, request, pk=None):
        reason = request.data.get('reason')
        try:
            transfer = InventoryTransferService.cancel_transfer(pk, request.user, reason)
            return Response(InventoryTransferRequestSerializer(transfer).data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({'detail': e.messages if hasattr(e, 'messages') else str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'], url_path='reverse')
    def reverse(self, request, pk=None):
        reason = request.data.get('reason')
        if not reason:
            return Response({'detail': 'Reason is required to reverse a transfer.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            transfer = InventoryTransferService.reverse_transfer(pk, request.user, reason)
            return Response(InventoryTransferRequestSerializer(transfer).data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({'detail': e.messages if hasattr(e, 'messages') else str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['get'], url_path='pdf')
    def pdf(self, request, pk=None):
        transfer_req = self.get_object()
        try:
            pdf_bytes = InventoryTransferService.generate_transfer_pdf(transfer_req, request.user)
            response = HttpResponse(pdf_bytes, content_type='application/pdf')
            response['Content-Disposition'] = f'attachment; filename="{transfer_req.transfer_number}.pdf"'
            return response
        except ValidationError as e:
            return Response({'detail': e.messages if hasattr(e, 'messages') else str(e)}, status=status.HTTP_400_BAD_REQUEST)
