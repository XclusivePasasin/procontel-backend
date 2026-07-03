from django.contrib.auth.models import User
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.filters import SearchFilter, OrderingFilter
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.permissions import IsAuthenticated
from drf_spectacular.utils import extend_schema, OpenApiParameter
from drf_spectacular.types import OpenApiTypes
from rest_framework_simplejwt.authentication import JWTAuthentication

from django.db import transaction
from squad_api_app.models import Squad, UserSquad
from squad_api_app.serializers import (
    SquadSerializer,
    UserSerializer,
    UserCreateSerializer,
    SquadAllQueryParamsSerializer,
    SquadAllResponseSerializer,
)
from squad_api_app.services import SquadService


class SquadViewSet(viewsets.ModelViewSet):
    """
    ViewSet for Squad management.
    Provides CRUD operations with filtering and soft delete functionality.
    """
    queryset = Squad.objects.all()
    serializer_class = SquadSerializer
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = ['status', 'name']
    search_fields = ['name', 'description']
    ordering_fields = ['created_at', 'updated_at', 'name']
    ordering = ['-created_at']

    @extend_schema(
        summary="Create a new squad",
        request=SquadSerializer,
        responses={201: SquadSerializer},
    )
    def create(self, request, *args, **kwargs):
        """Create a new squad."""
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        """Save the squad"""
        serializer.save()

    @extend_schema(
        summary="List all squads",
        parameters=[
            OpenApiParameter(
                name="status",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Filter by status (ACTIVE or INACTIVE)",
            ),
            OpenApiParameter(
                name="name",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Filter by squad name",
            ),
            OpenApiParameter(
                name="search",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Search in name and description",
            ),
        ],
        responses={200: SquadSerializer(many=True)},
    )
    def list(self, request, *args, **kwargs):
        """List all squads with optional filters"""
        return super().list(request, *args, **kwargs)

    @extend_schema(
        summary="Get squad details",
        responses={200: SquadSerializer},
    )
    def retrieve(self, request, *args, **kwargs):
        """Retrieve a specific squad by ID"""
        return super().retrieve(request, *args, **kwargs)

    @extend_schema(
        summary="Update squad (full update)",
        request=SquadSerializer,
        responses={200: SquadSerializer},
    )
    def update(self, request, *args, **kwargs):
        """Update a squad completely"""
        return super().update(request, *args, **kwargs)

    @extend_schema(
        summary="Partially update squad",
        request=SquadSerializer,
        responses={200: SquadSerializer},
    )
    def partial_update(self, request, *args, **kwargs):
        """Partially update a squad"""
        return super().partial_update(request, *args, **kwargs)

    @extend_schema(
        summary="Deactivate a squad",
        responses={200: SquadSerializer},
    )
    @action(detail=True, methods=['patch'], url_path='deactivate')
    def deactivate(self, request, pk=None):
        """
        Deactivate a squad by changing its status to INACTIVE.
        This is a soft delete operation.
        """
        squad = self.get_object()

        if squad.status == Squad.STATUS_INACTIVE:
            return Response(
                {
                    "error": False,
                    "message": "Squad is already inactive",
                    "squad": SquadSerializer(squad).data,
                },
                status=status.HTTP_200_OK,
            )

        SquadService.deactivate_squad(squad)

        return Response(
            {
                "error": False,
                "message": "Squad deactivated successfully",
                "squad": SquadSerializer(squad).data,
            },
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        summary="Delete squad (soft delete)",
        responses={200: dict},
    )
    def destroy(self, request, *args, **kwargs):
        """
        Delete endpoint mapped to soft delete.
        Changes status to INACTIVE instead of removing from database.
        """
        squad = self.get_object()
        SquadService.deactivate_squad(squad)

        return Response(
            {
                "error": False,
                "message": "Squad was not deleted, it was deactivated successfully",
            },
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        summary="List only active squads",
        responses={200: SquadSerializer(many=True)},
    )
    @action(detail=False, methods=['get'], url_path='active')
    def active(self, request):
        """Return only active squads"""
        squads = Squad.objects.filter(status=Squad.STATUS_ACTIVE)
        serializer = SquadSerializer(squads, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)


class SquadSecurity(viewsets.ViewSet):
    """
    Viewset for security-related squad endpoints. Contains the original `squad_all` action.
    """
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        summary="List all squads (squad_all)",
        parameters=[
            OpenApiParameter(
                name="search",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Filter squads by name (case-insensitive substring)",
            ),
            OpenApiParameter(
                name="limit",
                type=OpenApiTypes.INT,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Limit number of returned squads",
            ),
        ],
        responses={200: SquadAllResponseSerializer},
    )
    @action(detail=False, methods=['get'], url_path='squad-all', permission_classes=[IsAuthenticated])
    def squad_all(self, request):
        """Return all squads. Supports optional `search` and `limit` query params."""
        search = request.query_params.get('search')
        limit = request.query_params.get('limit')
        qs = Squad.objects.all()
        if search:
            qs = qs.filter(name__icontains=search)
        if limit:
            try:
                limit_val = int(limit)
                qs = qs[:limit_val]
            except (ValueError, TypeError):
                pass

        serializer = SquadSerializer(qs, many=True)
        return Response({'squads': serializer.data}, status=status.HTTP_200_OK)


class UserViewSet(viewsets.ModelViewSet):
    queryset = User.objects.select_related('squad_profile__squad').all()
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    def get_serializer_class(self):
        if self.action == 'create':
            return UserCreateSerializer
        return UserSerializer

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        
        # Serialize response with UserSerializer
        response_serializer = UserSerializer(user)
        return Response(response_serializer.data, status=status.HTTP_201_CREATED)

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        user = self.get_object()
        data = request.data.copy()
        
        role = data.get('role')
        squad_id = data.get('squad')
        
        if role is not None or squad_id is not None:
            profile, _ = UserSquad.objects.get_or_create(user=user)
            new_role = role if role is not None else profile.role
            
            new_squad = None
            if squad_id is not None and squad_id != "" and squad_id != "null":
                try:
                    new_squad = Squad.objects.get(id=squad_id)
                except Squad.DoesNotExist:
                    return Response({"squad": "Squad does not exist"}, status=status.HTTP_400_BAD_REQUEST)
            elif squad_id is None and role is None:
                new_squad = profile.squad
                
            if new_role == UserSquad.ROLE_TECHNICIAN and new_squad is None:
                return Response({"squad": "A squad is required when role is TECHNICIAN."}, status=status.HTTP_400_BAD_REQUEST)
            if new_role != UserSquad.ROLE_TECHNICIAN and new_squad is not None:
                return Response({"squad": "Only TECHNICIAN users can be assigned to a squad."}, status=status.HTTP_400_BAD_REQUEST)
            
            profile.role = new_role
            if new_role != UserSquad.ROLE_TECHNICIAN:
                profile.squad = None
            else:
                profile.squad = new_squad
            profile.save()

        password = data.get('password')
        if password:
            user.set_password(password)
            user.save()
            
        return super().update(request, *args, **kwargs)

    @action(detail=False, methods=['get'], url_path='me')
    def me(self, request):
        serializer = self.get_serializer(request.user)
        return Response(serializer.data)
