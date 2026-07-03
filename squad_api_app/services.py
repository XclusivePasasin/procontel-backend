from django.db import transaction
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from squad_api_app.models import Squad, UserSquad


class SquadService:
    @staticmethod
    @transaction.atomic
    def create_user_with_squad(*, username, password, email, first_name='', last_name='', role, squad=None):
        """
        Creates a new User and assigns them a UserSquad profile with the specified role and squad.
        """
        # Validate business rules
        if role == UserSquad.ROLE_TECHNICIAN and squad is None:
            raise ValidationError("A squad is required when role is TECHNICIAN.")
        if role != UserSquad.ROLE_TECHNICIAN and squad is not None:
            raise ValidationError("Only TECHNICIAN users can be assigned to a squad.")

        user = User.objects.create_user(
            username=username,
            password=password,
            email=email,
            first_name=first_name,
            last_name=last_name
        )

        UserSquad.objects.create(
            user=user,
            role=role,
            squad=squad
        )

        return user

    @staticmethod
    @transaction.atomic
    def deactivate_squad(squad: Squad) -> Squad:
        """
        Soft deletes (deactivates) a Squad by setting its status to INACTIVE.
        """
        if squad.status == Squad.STATUS_INACTIVE:
            return squad

        squad.status = Squad.STATUS_INACTIVE
        squad.save(update_fields=['status', 'updated_at'])
        return squad
