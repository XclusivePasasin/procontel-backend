from rest_framework import viewsets, permissions, status
from rest_framework.decorators import action
from rest_framework.response import Response
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError as DRFValidationError
from django_filters.rest_framework import DjangoFilterBackend

from squad_api_app.models import UserSquad
from inventory_api_app.models import Warehouse
from inventory_api_app.services import InventoryService
from .models import ServiceCatalog, ServiceRequestReport, ServiceReportMaterial
from .serializers import (
    ServiceCatalogSerializer,
    ServiceRequestReportCreateSerializer,
    ServiceRequestReportDetailSerializer,
    ReportGeneralFieldsUpdateSerializer,
    ReportServicesUpdateSerializer,
    ReportMaterialAddSerializer,
    ReportMaterialUpdateSerializer,
    ReportApproveSerializer,
    ReportRejectOrCorrectionSerializer
)
from .services import ServiceRequestService, ServiceRequestReviewService
from .permissions import IsTechnician, IsSupervisor, IsAdmin, IsSupervisorOrAdmin, IsTechnicianOrAdmin


class ServiceCatalogViewSet(viewsets.ModelViewSet):
    """
    ViewSet for managing and looking up job services.
    """
    queryset = ServiceCatalog.objects.all()
    serializer_class = ServiceCatalogSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        # By default, non-staff users see only active services
        qs = super().get_queryset()
        if not self.request.user.is_staff:
            qs = qs.filter(is_active=True)
        return qs


class ServiceRequestReportViewSet(viewsets.ModelViewSet):
    """
    ViewSet for technical reports of requests (Bulk & Migrations).
    Provides access control based on user roles (Technician vs. Supervisor/Admin).
    """
    queryset = ServiceRequestReport.objects.all()
    serializer_class = ServiceRequestReportDetailSerializer
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [DjangoFilterBackend]
    filterset_fields = {
        'technician': ['exact'],
        'squad': ['exact'],
        'date_msv': ['exact'],
        'status': ['exact'],
        'request_number': ['exact', 'icontains'],
        'nd_identifier': ['exact', 'icontains']
    }

    def get_queryset(self):
        # Technicians can only list/retrieve their own reports.
        # Supervisors and Admins can see all reports.
        profile = getattr(self.request.user, 'squad_profile', None)
        if profile and profile.role == UserSquad.ROLE_TECHNICIAN:
            return self.queryset.filter(technician=self.request.user)
        return self.queryset

    def get_permissions(self):
        # Restrict creation to Technicians or Admins
        if self.action == 'create':
            return [permissions.IsAuthenticated(), IsTechnicianOrAdmin()]
        # Supervisor-only actions
        supervisor_actions = [
            'approve', 'authorize', 'reject', 'return_for_correction',
            'update_general_fields', 'update_services', 'add_material'
        ]
        if self.action in supervisor_actions:
            return [permissions.IsAuthenticated(), IsSupervisorOrAdmin()]
        if self.action == 'complete':
            return [permissions.IsAuthenticated(), IsTechnicianOrAdmin()]
        return super().get_permissions()

    def create(self, request, *args, **kwargs):
        """
        Registers a new request report and consumes the associated materials.
        """
        serializer = ServiceRequestReportCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        
        try:
            report = ServiceRequestService.create_report(
                user=request.user,
                data=serializer.validated_data
            )
            response_serializer = ServiceRequestReportDetailSerializer(report)
            return Response(response_serializer.data, status=status.HTTP_201_CREATED)
        except DjangoValidationError as e:
            raise DRFValidationError(detail=e.messages)

    def update(self, request, *args, **kwargs):
        """
        Supports technicians updating their own reports under PENDING_REVIEW or RETURNED_FOR_CORRECTION.
        Supervisors/admins are guided to use fine-grained edit actions.
        """
        instance = self.get_object()
        profile = getattr(request.user, 'squad_profile', None)
        is_tech = profile is not None and profile.role == UserSquad.ROLE_TECHNICIAN
        
        if is_tech:
            if instance.technician != request.user:
                return Response(
                    {"detail": "You do not have permission to edit this report."},
                    status=status.HTTP_403_FORBIDDEN
                )
            if instance.status not in [ServiceRequestReport.STATUS_DRAFT, ServiceRequestReport.STATUS_RETURNED_FOR_CORRECTION]:
                return Response(
                    {"detail": "You can only edit draft reports or reports returned for correction."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            serializer = ServiceRequestReportCreateSerializer(instance=instance, data=request.data)
            serializer.is_valid(raise_exception=True)
            
            try:
                report = ServiceRequestService.update_technician_report(
                    report=instance,
                    data=serializer.validated_data,
                    user=request.user
                )
                response_serializer = ServiceRequestReportDetailSerializer(report)
                return Response(response_serializer.data, status=status.HTTP_200_OK)
            except DjangoValidationError as e:
                raise DRFValidationError(detail=e.messages)
        else:
            return Response(
                {"detail": "Supervisors and admins must use the fine-grained correction endpoints."},
                status=status.HTTP_400_BAD_REQUEST
            )

    @action(detail=False, methods=['get'], url_path='my-inventory')
    def my_inventory(self, request):
        """
        Retrieves the inventory assigned to the technician's warehouse or squad warehouse.
        """
        # Resolve squad
        user_squad_profile = UserSquad.objects.filter(user=request.user).first()
        squad = user_squad_profile.squad if user_squad_profile else None

        # Resolve warehouse
        warehouse = Warehouse.objects.filter(
            user=request.user,
            warehouse_type=Warehouse.TYPE_TECHNICIAN,
            is_active=True
        ).first()
        
        if not warehouse and squad:
            warehouse = Warehouse.objects.filter(squad=squad, is_active=True).first()

        if not warehouse:
            return Response(
                {"detail": "No active warehouse found for the technician or squad."},
                status=status.HTTP_400_BAD_REQUEST
            )

        stock = InventoryService.get_stock_for_warehouse(warehouse)
        return Response(stock, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'], url_path='complete')
    def complete(self, request, pk=None):
        report = self.get_object()
        payload = {}
        if request.data:
            serializer = ServiceRequestReportCreateSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            payload = serializer.validated_data

        try:
            completed_report = ServiceRequestService.complete_report(
                report=report,
                data=payload,
                user=request.user
            )
            return Response(ServiceRequestReportDetailSerializer(completed_report).data, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            raise DRFValidationError(detail=e.messages)

    # Supervisor Review Actions
    @action(detail=True, methods=['post'], url_path='authorize')
    def authorize(self, request, pk=None):
        report = self.get_object()
        serializer = ReportApproveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        
        try:
            authorized_report = ServiceRequestReviewService.authorize_report(
                report_id=report.id,
                supervisor=request.user,
                comments=serializer.validated_data.get('comments')
            )
            return Response(ServiceRequestReportDetailSerializer(authorized_report).data, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            raise DRFValidationError(detail=e.messages)

    @action(detail=True, methods=['post'], url_path='approve')
    def approve(self, request, pk=None):
        report = self.get_object()
        serializer = ReportApproveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        
        try:
            approved_report = ServiceRequestReviewService.approve_report(
                report_id=report.id,
                supervisor=request.user,
                comments=serializer.validated_data.get('comments')
            )
            return Response(ServiceRequestReportDetailSerializer(approved_report).data, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            raise DRFValidationError(detail=e.messages)

    @action(detail=True, methods=['post'], url_path='reject')
    def reject(self, request, pk=None):
        report = self.get_object()
        serializer = ReportRejectOrCorrectionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        
        try:
            rejected_report = ServiceRequestReviewService.reject_report(
                report_id=report.id,
                supervisor=request.user,
                reason=serializer.validated_data.get('reason')
            )
            return Response(ServiceRequestReportDetailSerializer(rejected_report).data, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            raise DRFValidationError(detail=e.messages)

    @action(detail=True, methods=['post'], url_path='return-for-correction')
    def return_for_correction(self, request, pk=None):
        report = self.get_object()
        serializer = ReportRejectOrCorrectionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        
        try:
            returned_report = ServiceRequestReviewService.return_for_correction(
                report_id=report.id,
                supervisor=request.user,
                reason=serializer.validated_data.get('reason')
            )
            return Response(ServiceRequestReportDetailSerializer(returned_report).data, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            raise DRFValidationError(detail=e.messages)

    @action(detail=True, methods=['patch'], url_path='update-general-fields')
    def update_general_fields(self, request, pk=None):
        report = self.get_object()
        serializer = ReportGeneralFieldsUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        
        try:
            updated_report = ServiceRequestReviewService.update_report_general_fields(
                report_id=report.id,
                data=serializer.validated_data,
                supervisor=request.user,
                reason=serializer.validated_data.get('reason')
            )
            return Response(ServiceRequestReportDetailSerializer(updated_report).data, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            raise DRFValidationError(detail=e.messages)

    @action(detail=True, methods=['put', 'patch'], url_path='update-services')
    def update_services(self, request, pk=None):
        report = self.get_object()
        serializer = ReportServicesUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        
        try:
            updated_report = ServiceRequestReviewService.update_report_services(
                report_id=report.id,
                services_data=serializer.validated_data.get('services'),
                supervisor=request.user,
                reason=serializer.validated_data.get('reason')
            )
            return Response(ServiceRequestReportDetailSerializer(updated_report).data, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            raise DRFValidationError(detail=e.messages)

    @action(detail=True, methods=['post'], url_path='add-material')
    def add_material(self, request, pk=None):
        report = self.get_object()
        serializer = ReportMaterialAddSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        
        try:
            updated_report = ServiceRequestReviewService.add_report_material(
                report_id=report.id,
                material_data=serializer.validated_data,
                supervisor=request.user,
                reason=serializer.validated_data.get('reason')
            )
            return Response(ServiceRequestReportDetailSerializer(updated_report).data, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            raise DRFValidationError(detail=e.messages)


class ServiceReportMaterialViewSet(viewsets.GenericViewSet):
    """
    ViewSet dedicated to supervisor modification/deletion of single material lines.
    """
    queryset = ServiceReportMaterial.objects.all()
    permission_classes = [permissions.IsAuthenticated, IsSupervisorOrAdmin]

    def update(self, request, pk=None):
        material = self.get_object()
        serializer = ReportMaterialUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        
        try:
            updated_material = ServiceRequestReviewService.update_report_material(
                report_material_id=material.id,
                new_data=serializer.validated_data,
                supervisor=request.user,
                reason=serializer.validated_data.get('reason')
            )
            # Return the updated detailed request report
            report_detail = ServiceRequestReviewService.get_report_detail(updated_material.report_id)
            return Response(ServiceRequestReportDetailSerializer(report_detail).data, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            raise DRFValidationError(detail=e.messages)

    def destroy(self, request, pk=None):
        material = self.get_object()
        reason = request.data.get('reason') or request.query_params.get('reason')
        if not reason:
            return Response(
                {"detail": "A reason is required to remove materials."},
                status=status.HTTP_400_BAD_REQUEST
            )
            
        try:
            report = ServiceRequestReviewService.remove_report_material(
                report_material_id=material.id,
                supervisor=request.user,
                reason=reason
            )
            report_detail = ServiceRequestReviewService.get_report_detail(report.id)
            return Response(ServiceRequestReportDetailSerializer(report_detail).data, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            raise DRFValidationError(detail=e.messages)
