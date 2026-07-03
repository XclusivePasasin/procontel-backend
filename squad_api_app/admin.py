from django.contrib import admin
from squad_api_app.models import Squad, UserSquad


@admin.register(Squad)
class SquadAdmin(admin.ModelAdmin):
    """Admin configuration for Squad model"""
    list_display = ('name', 'status', 'created_at', 'updated_at')
    list_filter = ('status', 'created_at')
    search_fields = ('name', 'description')
    readonly_fields = ('created_at', 'updated_at')
    fieldsets = (
        ('Basic Information', {
            'fields': ('name', 'description')
        }),
        ('Status', {
            'fields': ('status',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )


@admin.register(UserSquad)
class UserSquadAdmin(admin.ModelAdmin):
    list_display = ('user', 'role', 'squad', 'created_at', 'updated_at')
    list_filter = ('role', 'squad', 'created_at')
    search_fields = ('user__username', 'user__email', 'squad__name')

