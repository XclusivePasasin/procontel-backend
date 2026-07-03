from django.core.exceptions import ValidationError
from django.db.models import Q
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.authentication import JWTAuthentication

from inventory_api_app.models import StockMovement
from inventory_api_app.serializers import StockMovementSerializer
from squad_api_app.models import UserSquad

from .filters import InventoryDocumentFilter
from .models import InventoryDocument
from .permissions import InventoryDocumentPermission
from .serializers import (
    AssignmentDocumentCreateSerializer,
    CancelDocumentSerializer,
    EntryDocumentCreateSerializer,
    InventoryDocumentLineSerializer,
    InventoryDocumentSerializer,
    RejectDocumentSerializer,
    ReturnDocumentCreateSerializer,
)
from .services import InventoryDocumentService


class InventoryDocumentViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = InventoryDocument.objects.select_related(
        'origin_warehouse',
        'destination_warehouse',
        'technician',
        'squad',
        'requested_by',
        'approved_by',
        'rejected_by',
    ).prefetch_related('lines__product', 'lines__inventory_lot').order_by('-created_at')
    serializer_class = InventoryDocumentSerializer
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, InventoryDocumentPermission]
    filter_backends = [DjangoFilterBackend]
    filterset_class = InventoryDocumentFilter

    def _role(self, user):
        if user.is_superuser:
            return UserSquad.ROLE_ADMIN
        profile = getattr(user, 'squad_profile', None)
        if profile is None:
            return UserSquad.ROLE_ADMIN
        return profile.role

    def get_queryset(self):
        queryset = super().get_queryset()
        if self._role(self.request.user) == UserSquad.ROLE_TECHNICIAN:
            queryset = queryset.filter(
                Q(technician=self.request.user) | Q(requested_by=self.request.user)
            )
        return queryset

    @action(detail=False, methods=['post'], url_path='entries')
    def create_entry(self, request):
        serializer = EntryDocumentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            document = InventoryDocumentService.create_entry_document(
                requested_by=request.user,
                payload=serializer.validated_data,
            )
        except ValidationError as exc:
            return Response({'detail': exc.messages}, status=status.HTTP_400_BAD_REQUEST)
        return Response(InventoryDocumentSerializer(document).data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['post'], url_path='assignments')
    def create_assignment(self, request):
        serializer = AssignmentDocumentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            document = InventoryDocumentService.create_assignment_document(
                requested_by=request.user,
                payload=serializer.validated_data,
            )
        except ValidationError as exc:
            return Response({'detail': exc.messages}, status=status.HTTP_400_BAD_REQUEST)
        return Response(InventoryDocumentSerializer(document).data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['post'], url_path='returns')
    def create_return(self, request):
        serializer = ReturnDocumentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            document = InventoryDocumentService.create_return_document(
                requested_by=request.user,
                payload=serializer.validated_data,
            )
        except ValidationError as exc:
            return Response({'detail': exc.messages}, status=status.HTTP_400_BAD_REQUEST)
        return Response(InventoryDocumentSerializer(document).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['patch'], url_path='approve')
    def approve(self, request, pk=None):
        document = self.get_object()
        try:
            movement_count = InventoryDocumentService.approve_document(
                document=document,
                approved_by=request.user,
            )
        except ValidationError as exc:
            return Response({'detail': exc.messages}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {
                'message': 'Documento aprobado correctamente',
                'document_id': document.id,
                'document_number': document.document_number,
                'status': document.status,
                'movements_created': movement_count,
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=['patch'], url_path='reject')
    def reject(self, request, pk=None):
        serializer = RejectDocumentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        document = self.get_object()
        try:
            InventoryDocumentService.reject_document(
                document=document,
                rejected_by=request.user,
                reason=serializer.validated_data['reason'],
            )
        except ValidationError as exc:
            return Response({'detail': exc.messages}, status=status.HTTP_400_BAD_REQUEST)
        return Response({'message': 'Documento rechazado correctamente'}, status=status.HTTP_200_OK)

    @action(detail=True, methods=['patch'], url_path='cancel')
    def cancel(self, request, pk=None):
        serializer = CancelDocumentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        document = self.get_object()
        try:
            InventoryDocumentService.cancel_document(
                document=document,
                cancelled_by=request.user,
                reason=serializer.validated_data.get('reason', ''),
            )
        except ValidationError as exc:
            return Response({'detail': exc.messages}, status=status.HTTP_400_BAD_REQUEST)
        return Response({'message': 'Documento cancelado correctamente'}, status=status.HTTP_200_OK)

    @action(detail=True, methods=['get'], url_path='lines')
    def lines(self, request, pk=None):
        document = self.get_object()
        serializer = InventoryDocumentLineSerializer(document.lines.all(), many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @action(detail=True, methods=['get'], url_path='movements')
    def movements(self, request, pk=None):
        document = self.get_object()
        movements = StockMovement.objects.select_related('product', 'inventory_lot', 'source_warehouse', 'destination_warehouse').filter(
            reference=document.document_number,
        ).order_by('created_at', 'id')
        serializer = StockMovementSerializer(movements, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)
