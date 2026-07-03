from rest_framework.permissions import BasePermission
from squad_api_app.models import UserSquad
from .models import InventoryOutputInvoice

class InventoryOutputInvoicePermission(BasePermission):
    message = 'You do not have permission to perform this action.'

    def _role(self, user):
        if user.is_superuser:
            return UserSquad.ROLE_ADMIN
        profile = getattr(user, 'squad_profile', None)
        if not profile:
            if user.is_staff:
                return UserSquad.ROLE_ADMIN
            return None
        return profile.role

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False

        role = self._role(request.user)
        if not role:
            return False
            
        action = getattr(view, 'action', '')

        if role == UserSquad.ROLE_TECHNICIAN:
            return action in ['list', 'retrieve', 'pdf']

        return role in [UserSquad.ROLE_SUPERVISOR, UserSquad.ROLE_ADMIN]

    def has_object_permission(self, request, view, obj):
        role = self._role(request.user)
        if not role:
            return False
            
        if role == UserSquad.ROLE_TECHNICIAN:
            if obj.technician == request.user:
                return True
            profile = getattr(request.user, 'squad_profile', None)
            if profile and profile.squad == obj.squad:
                return True
            return False
            
        return role in [UserSquad.ROLE_SUPERVISOR, UserSquad.ROLE_ADMIN]


class InventoryReturnPermission(BasePermission):
    message = 'You do not have permission to perform this action.'

    def _role(self, user):
        if user.is_superuser:
            return UserSquad.ROLE_ADMIN
        profile = getattr(user, 'squad_profile', None)
        if not profile:
            if user.is_staff:
                return UserSquad.ROLE_ADMIN
            return None
        return profile.role

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False

        role = self._role(request.user)
        if not role:
            return False
            
        action = getattr(view, 'action', '')

        if role == UserSquad.ROLE_TECHNICIAN:
            return action in ['list', 'retrieve', 'create', 'pdf', 'submit', 'cancel', 'returnable_items']

        return role in [UserSquad.ROLE_SUPERVISOR, UserSquad.ROLE_ADMIN]

    def has_object_permission(self, request, view, obj):
        role = self._role(request.user)
        if not role:
            return False
            
        if role == UserSquad.ROLE_TECHNICIAN:
            if obj.technician == request.user:
                return True
            profile = getattr(request.user, 'squad_profile', None)
            if profile and profile.squad == obj.squad:
                return True
            return False
            
        return role in [UserSquad.ROLE_SUPERVISOR, UserSquad.ROLE_ADMIN]


class InventoryTransferPermission(BasePermission):
    message = 'You do not have permission to perform this action.'

    def _role(self, user):
        if user.is_superuser:
            return UserSquad.ROLE_ADMIN
        profile = getattr(user, 'squad_profile', None)
        if not profile:
            if user.is_staff:
                return UserSquad.ROLE_ADMIN
            return None
        return profile.role

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False

        role = self._role(request.user)
        if not role:
            return False
            
        action = getattr(view, 'action', '')

        if role == UserSquad.ROLE_TECHNICIAN:
            return action in ['list', 'retrieve', 'create', 'pdf', 'submit', 'confirm_received', 'cancel']

        return role in [UserSquad.ROLE_SUPERVISOR, UserSquad.ROLE_ADMIN]

    def has_object_permission(self, request, view, obj):
        role = self._role(request.user)
        if not role:
            return False
            
        if role == UserSquad.ROLE_TECHNICIAN:
            # Can access if they are the requester, or source/dest tech/squad member
            if obj.requested_by == request.user or obj.source_technician == request.user or obj.destination_technician == request.user:
                return True
            profile = getattr(request.user, 'squad_profile', None)
            if profile and profile.squad in [obj.source_squad, obj.destination_squad]:
                return True
            return False
            
        return role in [UserSquad.ROLE_SUPERVISOR, UserSquad.ROLE_ADMIN]
