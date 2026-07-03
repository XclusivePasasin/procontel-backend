from django.contrib.auth.models import User
from django.db.models.signals import post_save
from django.dispatch import receiver

from squad_api_app.models import UserSquad

from .services import InventoryService


@receiver(post_save, sender=UserSquad)
def create_technician_warehouse(sender, instance, created, **kwargs):
    if instance.role != UserSquad.ROLE_TECHNICIAN or instance.squad is None:
        return
    InventoryService.ensure_technician_warehouse(instance.user, instance.squad)


@receiver(post_save, sender=User)
def create_default_central_warehouse(sender, instance, created, **kwargs):
    if not created:
        return
    InventoryService.ensure_central_warehouse()
