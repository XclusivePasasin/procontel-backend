from rest_framework import serializers
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError as DjangoValidationError
from squad_api_app.models import Squad, UserSquad
from squad_api_app.services import SquadService


class SquadSerializer(serializers.ModelSerializer):
    members_count = serializers.IntegerField(source='members.count', read_only=True)

    class Meta:
        model = Squad
        fields = ['id', 'name', 'description', 'status', 'members_count', 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at', 'members_count']


class UserSerializer(serializers.ModelSerializer):
    role = serializers.CharField(source='squad_profile.role', read_only=True)
    squad = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = User
        fields = ['id', 'username', 'first_name', 'last_name', 'email', 'role', 'squad']

    def get_squad(self, obj):
        profile = getattr(obj, 'squad_profile', None)
        if not profile or not profile.squad:
            return None
        return {
            'id': profile.squad.id,
            'name': profile.squad.name,
            'status': profile.squad.status,
        }


class UserCreateSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8)
    role = serializers.ChoiceField(choices=UserSquad.ROLE_CHOICES)
    squad = serializers.PrimaryKeyRelatedField(
        queryset=Squad.objects.filter(status=Squad.STATUS_ACTIVE),
        required=False,
        allow_null=True,
    )

    class Meta:
        model = User
        fields = [
            'id',
            'username',
            'first_name',
            'last_name',
            'email',
            'password',
            'role',
            'squad',
        ]
        read_only_fields = ['id']

    def validate(self, attrs):
        role = attrs.get('role')
        squad = attrs.get('squad')
        if role == UserSquad.ROLE_TECHNICIAN and squad is None:
            raise serializers.ValidationError(
                {'squad': 'A squad is required when role is TECHNICIAN.'}
            )
        if role != UserSquad.ROLE_TECHNICIAN and squad is not None:
            raise serializers.ValidationError(
                {'squad': 'Only TECHNICIAN users can be assigned to a squad.'}
            )
        return attrs

    def create(self, validated_data):
        try:
            return SquadService.create_user_with_squad(
                username=validated_data['username'],
                password=validated_data['password'],
                email=validated_data.get('email', ''),
                first_name=validated_data.get('first_name', ''),
                last_name=validated_data.get('last_name', ''),
                role=validated_data['role'],
                squad=validated_data.get('squad', None)
            )
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict if hasattr(exc, 'message_dict') else str(exc))


class SquadAllQueryParamsSerializer(serializers.Serializer):
    """Query parameters for the squad_all endpoint used by schema generation."""
    search = serializers.CharField(required=False, allow_blank=True)
    limit = serializers.IntegerField(required=False, min_value=1)


class SquadAllResponseSerializer(serializers.Serializer):
    """Wrapper response serializer for schema: returns a list of squads."""
    squads = SquadSerializer(many=True)
