from django.db import migrations

def seed_services(apps, schema_editor):
    ServiceCatalog = apps.get_model('service_requests', 'ServiceCatalog')
    services = [
        ("ACOMETIDA_EXT", "ACOMETIDA EXT. 2X18 AWG HASTA 3 TRAMOS"),
        ("ARGOLLAS_POSTE", "ARGOLLAS DE DISPER. EN POSTE INSTALACION"),
        ("CABLEADO_STB_ADIC", "CABLEADO Y CONFIGURAC. DE STB ADICIONAL"),
        ("CAMBIO_ANTENA_CTV", "CAMBIO DE ANTENA EN SERV. CTV SATELITAL"),
        ("ESTUDIO_GAIA", "ESTUDIO DE UNA SOLICITUD GAIA"),
        ("INST_ABON_3_CTV", "INST DE ABON AER O SUBT 3 CLARO TV DIG"),
        ("INST_ABON_4_TV_2P", "INST DE ABON AER O SUBT 4 TV 2P DIG"),
        ("INST_ABON_4_TV_3P", "INST DE ABON AER O SUBT 4 TV 3P DIG"),
        ("INST_ONE_PLAY_DATOS", "INSTALACIÓN ONE PLAY DATOS"),
        ("INST_ONE_PLAY_TV", "INSTALACIÓN ONE PLAY TELEVISION"),
        ("INST_ONE_PLAY_VOZ", "INSTALACIÓN ONE PLAY VOZ"),
        ("INST_TRIPLE_PLAY", "INSTALACIÓN TRIPLE PLAY TV, VOZ Y DATOS"),
        ("INST_TWO_PLAY_INTERNET_TV", "INSTALACIÓN TWO PLAY INTERNET Y TV"),
        ("INST_TWO_PLAY_TV_VOZ", "INSTALACIÓN TWO PLAY TELEVISIÓN Y VOZ"),
        ("INST_TWO_PLAY_VOZ_INTERNET", "INSTALACIÓN TWO PLAY VOZ E INTERNET"),
        ("INST_MODEM_TURBONET", "INSTALACION Y CONFIG. DE MODEM TURBONET"),
        ("INST_INTERV_LINEA", "INTERVENCION DE LINEA DE ABONADO"),
        ("RETIRO_CTV_SAT", "RETIRO DE SERVICIO CLARO TV SATELITAL"),
        ("TV_ADICIONAL", "TELEVISION ADICIONAL"),
        ("RETIRO_EQ_DTH", "RETIRO/MIGRACION EQUIPOS MULTIMEDIA DTH"),
        ("RETIRO_EQ_HFC", "RETIRO/MIGRACION EQUIPOS MULTIMEDIA HFC"),
        ("RETIRO_EQ_ADSL", "RETIRO/MIGRACION EQUIPOS MULTIMEDIA ADSL"),
        ("RETIRO_EQ_GPON", "RETIRO/MIGRACION EQUIPOS MULTIMEDIA GPON"),
    ]
    for code, name in services:
        ServiceCatalog.objects.get_or_create(
            code=code,
            defaults={'name': name, 'description': f'Servicio: {name}', 'is_active': True}
        )

def remove_services(apps, schema_editor):
    ServiceCatalog = apps.get_model('service_requests', 'ServiceCatalog')
    ServiceCatalog.objects.all().delete()

class Migration(migrations.Migration):

    dependencies = [
        ('service_requests', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(seed_services, reverse_code=remove_services),
    ]
