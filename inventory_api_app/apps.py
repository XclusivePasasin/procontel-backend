from django.apps import AppConfig


class InventoryApiAppConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'inventory_api_app'

    def ready(self):
        from . import signals  # noqa: F401
