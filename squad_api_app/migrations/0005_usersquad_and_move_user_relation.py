from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def move_squad_assignment_to_profile(apps, schema_editor):
    Squad = apps.get_model('squad_api_app', 'Squad')
    UserSquad = apps.get_model('squad_api_app', 'UserSquad')

    assignments = {}
    for squad in Squad.objects.exclude(id_user=None).order_by('-created_at'):
        user_id = squad.id_user_id
        existing = assignments.get(user_id)
        if existing is None:
            assignments[user_id] = squad
            continue

        if existing.status != 'ACTIVE' and squad.status == 'ACTIVE':
            assignments[user_id] = squad

    for user_id, squad in assignments.items():
        UserSquad.objects.update_or_create(
            user_id=user_id,
            defaults={
                'role': 'TECHNICIAN',
                'squad_id': squad.id,
            },
        )


def reverse_move_squad_assignment(apps, schema_editor):
    Squad = apps.get_model('squad_api_app', 'Squad')
    UserSquad = apps.get_model('squad_api_app', 'UserSquad')

    for profile in UserSquad.objects.exclude(squad=None):
        Squad.objects.filter(id=profile.squad_id).update(id_user_id=profile.user_id)


class Migration(migrations.Migration):

    dependencies = [
        ('squad_api_app', '0004_rename_squad_table_and_id_user_column'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='UserSquad',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('role', models.CharField(choices=[('TECHNICIAN', 'TECHNICIAN'), ('SUPERVISOR', 'SUPERVISOR'), ('ADMIN', 'ADMIN')], default='SUPERVISOR', max_length=20)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('squad', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='members', to='squad_api_app.squad')),
                ('user', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='squad_profile', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'user_squads',
            },
        ),
        migrations.RunPython(move_squad_assignment_to_profile, reverse_move_squad_assignment),
        migrations.RemoveField(
            model_name='squad',
            name='id_user',
        ),
    ]
