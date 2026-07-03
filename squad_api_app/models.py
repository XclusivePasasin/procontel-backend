from django.db import models
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError

class Squad(models.Model):
    STATUS_ACTIVE = "ACTIVE"
    STATUS_INACTIVE = "INACTIVE"

    STATUS_CHOICES = [
        (STATUS_ACTIVE, "ACTIVE"),
        (STATUS_INACTIVE, "INACTIVE"),
    ]

    name = models.CharField(max_length=100)
    description = models.TextField(blank=True, null=True)
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_ACTIVE
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        db_table = 'squads'

    def __str__(self):
        return self.name


class UserSquad(models.Model):
    ROLE_TECHNICIAN = "TECHNICIAN"
    ROLE_SUPERVISOR = "SUPERVISOR"
    ROLE_ADMIN = "ADMIN"

    ROLE_CHOICES = [
        (ROLE_TECHNICIAN, "TECHNICIAN"),
        (ROLE_SUPERVISOR, "SUPERVISOR"),
        (ROLE_ADMIN, "ADMIN"),
    ]

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="squad_profile",
    )
    role = models.CharField(
        max_length=20,
        choices=ROLE_CHOICES,
        default=ROLE_SUPERVISOR,
    )
    squad = models.ForeignKey(
        Squad,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="members",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'user_squads'

    def clean(self):
        if self.role == self.ROLE_TECHNICIAN and self.squad is None:
            raise ValidationError("TECHNICIAN users must belong to a squad")

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)