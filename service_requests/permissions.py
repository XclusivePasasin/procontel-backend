from rest_framework import permissions
from squad_api_app.models import UserSquad

class IsTechnician(permissions.BasePermission):
    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        profile = getattr(request.user, 'squad_profile', None)
        return profile is not None and profile.role == UserSquad.ROLE_TECHNICIAN


class IsSupervisor(permissions.BasePermission):
    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        profile = getattr(request.user, 'squad_profile', None)
        return profile is not None and profile.role == UserSquad.ROLE_SUPERVISOR


class IsAdmin(permissions.BasePermission):
    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        if request.user.is_staff or request.user.is_superuser:
            return True
        profile = getattr(request.user, 'squad_profile', None)
        return profile is not None and profile.role == UserSquad.ROLE_ADMIN


class IsSupervisorOrAdmin(permissions.BasePermission):
    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        if request.user.is_staff or request.user.is_superuser:
            return True
        profile = getattr(request.user, 'squad_profile', None)
        return profile is not None and profile.role in [UserSquad.ROLE_SUPERVISOR, UserSquad.ROLE_ADMIN]


class IsTechnicianOrAdmin(permissions.BasePermission):
    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        if request.user.is_staff or request.user.is_superuser:
            return True
        profile = getattr(request.user, 'squad_profile', None)
        return profile is not None and profile.role in [UserSquad.ROLE_TECHNICIAN, UserSquad.ROLE_ADMIN]
