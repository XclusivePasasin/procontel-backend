from rest_framework.permissions import BasePermission

from squad_api_app.models import UserSquad


class InventoryDocumentPermission(BasePermission):
    message = 'You do not have permission to perform this action.'

    def _role(self, user):
        if user.is_superuser:
            return UserSquad.ROLE_ADMIN
        profile = getattr(user, 'squad_profile', None)
        if not profile:
            return UserSquad.ROLE_ADMIN
        return profile.role

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False

        role = self._role(request.user)
        action = getattr(view, 'action', '')

        if action in ['list', 'retrieve', 'lines', 'movements']:
            return True
        if action in ['create_return', 'return_documents']:
            return role in [UserSquad.ROLE_TECHNICIAN, UserSquad.ROLE_SUPERVISOR, UserSquad.ROLE_ADMIN]
        if action in ['create_entry', 'create_assignment']:
            return role in [UserSquad.ROLE_SUPERVISOR, UserSquad.ROLE_ADMIN]
        if action in ['approve', 'reject', 'cancel']:
            return role in [UserSquad.ROLE_SUPERVISOR, UserSquad.ROLE_ADMIN]
        return role in [UserSquad.ROLE_SUPERVISOR, UserSquad.ROLE_ADMIN]
