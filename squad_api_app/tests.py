from django.test import TestCase
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError as DRFValidationError
from squad_api_app.models import Squad, UserSquad
from squad_api_app.serializers import SquadSerializer, UserCreateSerializer


class SquadTestCase(TestCase):
    """
    Test suite for the Squad module, covering models, serializadores, and services.
    """

    def setUp(self):
        # Clear out any setup state if necessary
        pass

    def test_status_constants(self):
        """Test Squad status constants definition"""
        self.assertEqual(Squad.STATUS_ACTIVE, "ACTIVE")
        self.assertEqual(Squad.STATUS_INACTIVE, "INACTIVE")
        self.assertEqual(len(Squad.STATUS_CHOICES), 2)

    def test_squad_model_and_soft_delete(self):
        """Test Squad model creation, validation, and soft delete functionality"""
        # Create a test user
        user = User.objects.create_user(username='tecnico1', email='tecnico1@procontel.com', password='test123')
        
        # Create an active squad
        squad1 = Squad.objects.create(
            name="SQ-001",
            description="Squad asignada al técnico de campo zona central",
            status=Squad.STATUS_ACTIVE
        )
        UserSquad.objects.create(user=user, role=UserSquad.ROLE_TECHNICIAN, squad=squad1)
        
        self.assertEqual(squad1.name, "SQ-001")
        self.assertEqual(squad1.description, "Squad asignada al técnico de campo zona central")
        self.assertEqual(squad1.status, Squad.STATUS_ACTIVE)
        self.assertIsNotNone(squad1.created_at)
        self.assertIsNotNone(squad1.updated_at)
        
        # Test soft delete (change status to INACTIVE)
        squad1.status = Squad.STATUS_INACTIVE
        squad1.save()
        squad1.refresh_from_db()
        self.assertEqual(squad1.status, Squad.STATUS_INACTIVE)

        # Create another user and active squad
        user2 = User.objects.create_user(username='tecnico2', email='tecnico2@procontel.com', password='test123')
        squad2 = Squad.objects.create(
            name="SQ-002",
            description="Squad zona occidental",
            status=Squad.STATUS_ACTIVE
        )
        UserSquad.objects.create(user=user2, role=UserSquad.ROLE_TECHNICIAN, squad=squad2)

        # Verify squad ordering (newest first)
        all_squads = Squad.objects.all()
        self.assertEqual(all_squads.count(), 2)
        self.assertEqual(all_squads[0], squad2)

    def test_serializers_and_validations(self):
        """Test serializers validation rules, particularly user-squad limits"""
        user = User.objects.create_user(username='tecnico3', email='tecnico3@procontel.com', password='test123')
        squad = Squad.objects.create(name="SQ-003", status=Squad.STATUS_ACTIVE)
        
        # 1. Create a technician user assigned to an active squad
        data = {
            'username': 'tecnico_new',
            'email': 'tecnico_new@procontel.com',
            'password': 'testpassword123',
            'role': UserSquad.ROLE_TECHNICIAN,
            'squad': squad.id
        }
        serializer = UserCreateSerializer(data=data)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        created_user = serializer.save()
        
        self.assertEqual(created_user.username, 'tecnico_new')
        self.assertEqual(created_user.squad_profile.role, UserSquad.ROLE_TECHNICIAN)
        self.assertEqual(created_user.squad_profile.squad, squad)

        # 2. Try to assign another TECHNICIAN role with no squad (should fail validation)
        data_no_squad = {
            'username': 'tecnico_no_squad',
            'email': 'tech_ns@procontel.com',
            'password': 'testpassword123',
            'role': UserSquad.ROLE_TECHNICIAN,
            'squad': None
        }
        serializer_no_squad = UserCreateSerializer(data=data_no_squad)
        self.assertFalse(serializer_no_squad.is_valid())
        self.assertIn('squad', serializer_no_squad.errors)

        # 3. Try to assign a non-technician to a squad (should fail validation)
        data_non_tech = {
            'username': 'supervisor_with_squad',
            'email': 'super@procontel.com',
            'password': 'testpassword123',
            'role': UserSquad.ROLE_SUPERVISOR,
            'squad': squad.id
        }
        serializer_non_tech = UserCreateSerializer(data=data_non_tech)
        self.assertFalse(serializer_non_tech.is_valid())
        self.assertIn('squad', serializer_non_tech.errors)

        # 4. Verify nested squad retrieval in UserSerializer
        from squad_api_app.serializers import UserSerializer
        user_serializer = UserSerializer(created_user)
        self.assertIn('squad', user_serializer.data)
        self.assertEqual(user_serializer.data['squad']['id'], squad.id)
        self.assertEqual(user_serializer.data['squad']['name'], squad.name)
