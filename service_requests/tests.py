import datetime
from django.test import TransactionTestCase
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError

from squad_api_app.models import Squad, UserSquad
from inventory_api_app.models import Product, Warehouse, StockBalance, StockMovement, UnitOfMeasure, InventoryLot
from inventory_api_app.services import InventoryService
from service_requests.models import ServiceCatalog, ServiceRequestReport, ServiceReportItem, ServiceReportMaterial, ServiceReportChangeLog
from service_requests.services import ServiceRequestService, ServiceRequestReviewService

class ServiceRequestsTestCase(TransactionTestCase):
    def setUp(self):
        # 1. Create standard technician, squad and association
        self.technician = User.objects.create_user(username='tech1', email='tech1@procontel.com', password='testpassword')
        self.squad = Squad.objects.create(name='SQ-MIG-01', status=Squad.STATUS_ACTIVE)
        self.user_squad = UserSquad.objects.create(
            user=self.technician,
            role=UserSquad.ROLE_TECHNICIAN,
            squad=self.squad
        )

        # 2. Create warehouses
        self.central_wh = InventoryService.ensure_central_warehouse()
        self.tech_wh = InventoryService.ensure_technician_warehouse(self.technician, self.squad)

        # 3. Create UOM
        self.uom_unit, _ = UnitOfMeasure.objects.get_or_create(
            code='UNIT',
            defaults={'name': 'Unidad', 'abbreviation': 'Und'}
        )

        # 4. Create products in catalog
        self.serial_product = Product.objects.create(
            sku='ONT-HUAWEI-02',
            name='ONT Huawei',
            product_type=Product.TYPE_EQUIPMENT,
            tracking_type=Product.TRACKING_SERIAL,
            unit_of_measure=self.uom_unit
        )
        self.lot_product = Product.objects.create(
            sku='FIBRA-DROP-2A',
            name='Cable Fibra 2 Hilos',
            product_type=Product.TYPE_MATERIAL,
            tracking_type=Product.TRACKING_LOT,
            unit_of_measure=self.uom_unit
        )
        self.none_product = Product.objects.create(
            sku='CONECTORES-RJ45',
            name='RJ-45 Conectores',
            product_type=Product.TYPE_MATERIAL,
            tracking_type=Product.TRACKING_NONE,
            unit_of_measure=self.uom_unit
        )

        # 5. Populate technician warehouse with initial stock via central warehouse
        # First, add stock to Central warehouse
        lot_serial = InventoryService.create_inventory_entry(
            warehouse=self.central_wh,
            product=self.serial_product,
            quantity=1,
            supply_date=datetime.date(2026, 6, 1),
            serial_number='SN-TECH-01',
            user=self.technician
        )
        lot_lot = InventoryService.create_inventory_entry(
            warehouse=self.central_wh,
            product=self.lot_product,
            quantity=100,
            supply_date=datetime.date(2026, 6, 1),
            lot_code='LOTE-TECH-01',
            user=self.technician
        )
        lot_none = InventoryService.create_inventory_entry(
            warehouse=self.central_wh,
            product=self.none_product,
            quantity=500,
            supply_date=datetime.date(2026, 6, 1),
            lot_code=None,
            user=self.technician
        )

        # Then, transfer/assign stock to Technician warehouse
        InventoryService.assign_products_to_technician(
            source_warehouse=self.central_wh,
            destination_warehouse=self.tech_wh,
            product=self.serial_product,
            quantity=1,
            serial_number='SN-TECH-01',
            user=self.technician
        )
        InventoryService.assign_products_to_technician(
            source_warehouse=self.central_wh,
            destination_warehouse=self.tech_wh,
            product=self.lot_product,
            quantity=50,
            user=self.technician
        )
        InventoryService.assign_products_to_technician(
            source_warehouse=self.central_wh,
            destination_warehouse=self.tech_wh,
            product=self.none_product,
            quantity=200,
            user=self.technician
        )

        # 6. Seed service catalog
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

    def test_catalog_seeded_data(self):
        """Verifica que el catálogo de servicios esté pre-poblado con los códigos esperados"""
        active_codes = set(ServiceCatalog.objects.filter(is_active=True).values_list('code', flat=True))
        expected_subset = {
            "ACOMETIDA_EXT", "ARGOLLAS_POSTE", "CABLEADO_STB_ADIC", "CAMBIO_ANTENA_CTV", 
            "ESTUDIO_GAIA", "INST_ABON_3_CTV", "INST_ABON_4_TV_2P", "INST_ABON_4_TV_3P",
            "INST_ONE_PLAY_DATOS", "INST_ONE_PLAY_TV", "INST_ONE_PLAY_VOZ", "INST_TRIPLE_PLAY",
            "INST_TWO_PLAY_INTERNET_TV", "INST_TWO_PLAY_TV_VOZ", "INST_TWO_PLAY_VOZ_INTERNET",
            "INST_MODEM_TURBONET", "INST_INTERV_LINEA", "RETIRO_CTV_SAT", "TV_ADICIONAL",
            "RETIRO_EQ_DTH", "RETIRO_EQ_HFC", "RETIRO_EQ_ADSL", "RETIRO_EQ_GPON"
        }
        self.assertTrue(expected_subset.issubset(active_codes), f"Faltan códigos en el catálogo: {expected_subset - active_codes}")

    def test_create_report_success(self):
        """Prueba la creación exitosa de un reporte, vinculación de servicios y consumo seguro de materiales (PEPS/FIFO)"""
        service_tv = ServiceCatalog.objects.get(code='TV_ADICIONAL')
        service_triple = ServiceCatalog.objects.get(code='INST_TRIPLE_PLAY')

        report_data = {
            'request_number': 'REQ-MIG-2026-001',
            'nd_identifier': 'ND-556677',
            'date_msv': '2026-06-07',
            'tv_additional_qty': 1,
            'comments': 'Instalación y configuración del equipo y cable drop de fibra.',
            'services': [
                {'service_id': service_tv.id},
                {'service_id': service_triple.id}
            ],
            'materials': [
                {'product_id': self.serial_product.id, 'quantity': 1, 'serial_number': 'SN-TECH-01'},
                {'product_id': self.lot_product.id, 'quantity': 10},
                {'product_id': self.none_product.id, 'quantity': 50}
            ]
        }

        # Crear el reporte
        report = ServiceRequestService.create_report(user=self.technician, data=report_data)

        # 1. Validar datos autocompletados e insertados en el reporte principal
        self.assertEqual(report.request_number, 'REQ-MIG-2026-001')
        self.assertEqual(report.technician, self.technician)
        self.assertEqual(report.squad, self.squad)
        self.assertEqual(report.tv_additional_qty, 1)

        # 2. Validar servicios registrados
        self.assertEqual(report.services.count(), 2)
        linked_service_ids = set(report.services.values_list('service_id', flat=True))
        self.assertIn(service_tv.id, linked_service_ids)
        self.assertIn(service_triple.id, linked_service_ids)

        # 3. Validar materiales registrados y descontados
        self.assertEqual(report.materials.count(), 3)
        
        # Validar saldos restantes en el almacén del técnico
        bal_serial = StockBalance.objects.filter(warehouse=self.tech_wh, product=self.serial_product).first()
        self.assertEqual(bal_serial.quantity_available, 0) # Consumido por completo
        
        bal_lot = StockBalance.objects.filter(warehouse=self.tech_wh, product=self.lot_product).first()
        self.assertEqual(bal_lot.quantity_available, 40) # 50 - 10 = 40
        
        bal_none = StockBalance.objects.filter(warehouse=self.tech_wh, product=self.none_product).first()
        self.assertEqual(bal_none.quantity_available, 150) # 200 - 50 = 150

        # 4. Validar movimientos de stock tipo CONSUMPTION
        consumption_moves = StockMovement.objects.filter(
            source_warehouse=self.tech_wh,
            movement_type=StockMovement.MOVEMENT_CONSUMPTION,
            reference='REQ-MIG-2026-001'
        )
        self.assertEqual(consumption_moves.count(), 3)
        self.assertTrue(all(move.user == self.technician for move in consumption_moves))

    def test_create_report_rollback_on_insufficient_material(self):
        """Prueba que si un material excede el stock, toda la operación falle (atomic rollback)"""
        service_tv = ServiceCatalog.objects.get(code='TV_ADICIONAL')

        report_data = {
            'request_number': 'REQ-MIG-2026-002',
            'nd_identifier': 'ND-556678',
            'date_msv': '2026-06-07',
            'services': [
                {'service_id': service_tv.id}
            ],
            'materials': [
                # Pedimos más de las 50 unidades de fibra disponibles
                {'product_id': self.lot_product.id, 'quantity': 60}
            ]
        }

        # Debe lanzar una ValidationError debido a stock insuficiente
        with self.assertRaises(ValidationError):
            ServiceRequestService.create_report(user=self.technician, data=report_data)

        # Verificar rollback completo: no debe haberse guardado el reporte principal
        self.assertFalse(ServiceRequestReport.objects.filter(request_number='REQ-MIG-2026-002').exists())
        self.assertFalse(ServiceReportItem.objects.filter(service=service_tv).exists())

        # El stock debe permanecer intacto en 50
        bal_lot = StockBalance.objects.filter(warehouse=self.tech_wh, product=self.lot_product).first()
        self.assertEqual(bal_lot.quantity_available, 50)

    def test_create_report_without_warehouse(self):
        """Prueba que un técnico que no tiene un almacén activo asignado sea rechazado"""
        # Crear un nuevo squad sin almacén
        squad_without_wh = Squad.objects.create(name='SQ-NO-WH-TEST', status=Squad.STATUS_ACTIVE)
        new_tech = User.objects.create_user(username='tech2', email='tech2@procontel.com', password='testpassword')
        UserSquad.objects.create(user=new_tech, role=UserSquad.ROLE_TECHNICIAN, squad=squad_without_wh)
        
        # Deactivate/delete the warehouse that was auto-created by the UserSquad post_save signal
        Warehouse.objects.filter(user=new_tech).delete()
        
        self.assertFalse(Warehouse.objects.filter(squad=squad_without_wh, is_active=True).exists())

        report_data = {
            'request_number': 'REQ-MIG-2026-003',
            'nd_identifier': 'ND-556679',
            'date_msv': '2026-06-07',
            'services': [],
            'materials': []
        }

        with self.assertRaises(ValidationError) as ctx:
            ServiceRequestService.create_report(user=new_tech, data=report_data)
        
        self.assertIn('No active inventory warehouse is assigned', str(ctx.exception))

    def test_supervisor_review_and_approval_flow(self):
        """Test approval, rejection, and return for correction flows with change logging."""
        supervisor = User.objects.create_user(username='supervisor1', password='testpassword')
        UserSquad.objects.create(user=supervisor, role=UserSquad.ROLE_SUPERVISOR)
        
        service_tv = ServiceCatalog.objects.get(code='TV_ADICIONAL')
        report_data = {
            'request_number': 'REQ-REVIEW-001',
            'nd_identifier': 'ND-999888',
            'date_msv': '2026-06-07',
            'services': [{'service_id': service_tv.id}],
            'materials': [{'product_id': self.lot_product.id, 'quantity': 5}]
        }
        
        report = ServiceRequestService.create_report(user=self.technician, data=report_data)
        
        # 1. Assert initial status is PENDING_REVIEW
        self.assertEqual(report.status, ServiceRequestReport.STATUS_PENDING_REVIEW)
        
        # 2. Return for correction
        report = ServiceRequestReviewService.return_for_correction(report.id, supervisor, "Please correct the comments.")
        self.assertEqual(report.status, ServiceRequestReport.STATUS_RETURNED_FOR_CORRECTION)
        self.assertEqual(report.correction_reason, "Please correct the comments.")
        
        # 3. Reject
        report = ServiceRequestReviewService.reject_report(report.id, supervisor, "Wrong job info.")
        self.assertEqual(report.status, ServiceRequestReport.STATUS_REJECTED)
        self.assertEqual(report.rejected_by, supervisor)
        
        # Reset to pending for approval test
        report.status = ServiceRequestReport.STATUS_PENDING_REVIEW
        report.save()
        
        # 4. Approve
        report = ServiceRequestReviewService.approve_report(report.id, supervisor, "Everything looks clean.")
        self.assertEqual(report.status, ServiceRequestReport.STATUS_APPROVED)
        self.assertEqual(report.approved_by, supervisor)
        self.assertEqual(report.supervisor_comments, "Everything looks clean.")

    def test_supervisor_correct_general_fields_and_services(self):
        """Test updating general fields and services with change log audit generation."""
        supervisor = User.objects.create_user(username='supervisor2', password='testpassword')
        UserSquad.objects.create(user=supervisor, role=UserSquad.ROLE_SUPERVISOR)
        
        service_tv = ServiceCatalog.objects.get(code='TV_ADICIONAL')
        service_triple = ServiceCatalog.objects.get(code='INST_TRIPLE_PLAY')
        
        report_data = {
            'request_number': 'REQ-CORRECT-001',
            'nd_identifier': 'ND-777888',
            'date_msv': '2026-06-07',
            'services': [{'service_id': service_tv.id}],
            'materials': []
        }
        report = ServiceRequestService.create_report(user=self.technician, data=report_data)
        
        # Update general fields
        ServiceRequestReviewService.update_report_general_fields(
            report.id,
            {'nd_identifier': 'ND-777888-MOD', 'tv_additional_qty': 3},
            supervisor,
            "Typo correction"
        )
        
        report.refresh_from_db()
        self.assertEqual(report.nd_identifier, 'ND-777888-MOD')
        self.assertEqual(report.tv_additional_qty, 3)
        
        # Update services
        ServiceRequestReviewService.update_report_services(
            report.id,
            [{'service_id': service_triple.id}],
            supervisor,
            "Swap service"
        )
        
        report.refresh_from_db()
        self.assertEqual(report.services.count(), 1)
        self.assertEqual(report.services.first().service, service_triple)
        
        # Verify change logs
        logs = ServiceReportChangeLog.objects.filter(report=report)
        # 2 logs for general (nd_identifier, tv_additional_qty), 1 log service deleted, 1 service added
        self.assertEqual(logs.count(), 4)

    def test_supervisor_correct_materials_cases(self):
        """Test supervisor material correction cases A, B, and C with stock adjustments and reversals."""
        supervisor = User.objects.create_user(username='supervisor3', password='testpassword')
        UserSquad.objects.create(user=supervisor, role=UserSquad.ROLE_SUPERVISOR)
        
        # Setup a report with 1 serialized material and 1 lot material
        report_data = {
            'request_number': 'REQ-CORRECT-MAT-01',
            'nd_identifier': 'ND-111222',
            'date_msv': '2026-06-07',
            'services': [{'service_id': ServiceCatalog.objects.first().id}],
            'materials': [
                {'product_id': self.serial_product.id, 'quantity': 1, 'serial_number': 'SN-TECH-01'},
                {'product_id': self.lot_product.id, 'quantity': 10} # 10 units consumed (available 50)
            ]
        }
        report = ServiceRequestService.create_report(user=self.technician, data=report_data)
        
        # Check initial balances
        bal_serial = StockBalance.objects.filter(warehouse=self.tech_wh, product=self.serial_product).first()
        self.assertEqual(bal_serial.quantity_available, 0)
        bal_lot = StockBalance.objects.filter(warehouse=self.tech_wh, product=self.lot_product).first()
        self.assertEqual(bal_lot.quantity_available, 40) # 50 - 10 = 40
        
        # --- CASO B: Cambiar cantidad (disminuir de 10 a 6) ---
        mat_lot = report.materials.get(product=self.lot_product)
        ServiceRequestReviewService.update_report_material(
            mat_lot.id,
            {'quantity': 6},
            supervisor,
            "Fewer drop cables used"
        )
        
        # Verify lot stock is refunded by 4
        bal_lot.refresh_from_db()
        self.assertEqual(bal_lot.quantity_available, 44) # 40 + 4 = 44
        mat_lot.refresh_from_db()
        self.assertEqual(mat_lot.quantity, 6)
        
        # Verify reversal movement was logged
        reversal_mov = StockMovement.objects.filter(movement_type=StockMovement.MOVEMENT_REVERSAL, product=self.lot_product).first()
        self.assertIsNotNone(reversal_mov)
        self.assertEqual(reversal_mov.quantity, 4)
        
        # --- CASO B: Cambiar cantidad (aumentar de 6 a 15) ---
        ServiceRequestReviewService.update_report_material(
            mat_lot.id,
            {'quantity': 15},
            supervisor,
            "Actually needed more"
        )
        
        # Verify lot stock is consumed by 9 additional units
        bal_lot.refresh_from_db()
        self.assertEqual(bal_lot.quantity_available, 35) # 44 - 9 = 35
        # Total materials list should now show the new splits
        self.assertEqual(report.materials.filter(product=self.lot_product).count(), 2)
        
        # --- CASO A: Cambiar producto ---
        # Add some none_product stock (RJ45 connectors) first to central, then to technician wh
        # Technician wh has 200 connectors, let's replace the serial ONT with RJ45 connectors (quantity 20)
        mat_serial = report.materials.get(product=self.serial_product)
        ServiceRequestReviewService.update_report_material(
            mat_serial.id,
            {'product_id': self.none_product.id, 'quantity': 20},
            supervisor,
            "ONT was not replaced, just connectors used"
        )
        
        # Verify serial ONT is returned to stock (becomes 1 again)
        bal_serial.refresh_from_db()
        self.assertEqual(bal_serial.quantity_available, 1)
        # Serial lot quantity is restored to 1
        lot_obj = InventoryLot.objects.get(serial_number='SN-TECH-01')
        self.assertEqual(lot_obj.quantity, 1)
        
        # Verify RJ45 connectors stock is consumed by 20 (originally 200, now 180)
        bal_none = StockBalance.objects.filter(warehouse=self.tech_wh, product=self.none_product).first()
        self.assertEqual(bal_none.quantity_available, 180)
        
        # --- CASO C: Cambiar serie/MAC ---
        # Add another serial product lot to tech wh first
        InventoryService.create_inventory_entry(
            warehouse=self.central_wh,
            product=self.serial_product,
            quantity=1,
            supply_date=datetime.date(2026, 6, 1),
            serial_number='SN-TECH-02',
            user=self.technician
        )
        InventoryService.assign_products_to_technician(
            source_warehouse=self.central_wh,
            destination_warehouse=self.tech_wh,
            product=self.serial_product,
            quantity=1,
            serial_number='SN-TECH-02',
            user=self.technician
        )
        
        # Report another serial ONT consumption first
        report_data_2 = {
            'request_number': 'REQ-CORRECT-MAT-02',
            'nd_identifier': 'ND-111223',
            'date_msv': '2026-06-07',
            'services': [{'service_id': ServiceCatalog.objects.first().id}],
            'materials': [{'product_id': self.serial_product.id, 'quantity': 1, 'serial_number': 'SN-TECH-02'}]
        }
        report_2 = ServiceRequestService.create_report(user=self.technician, data=report_data_2)
        
        mat_serial_2 = report_2.materials.get(product=self.serial_product)
        # Swap serial number to SN-TECH-01 (which is now back in stock)
        ServiceRequestReviewService.update_report_material(
            mat_serial_2.id,
            {'serial_number': 'SN-TECH-01'},
            supervisor,
            "Correction to serial number 01"
        )
        
        # Verify SN-TECH-02 is now available again
        self.assertTrue(StockBalance.objects.filter(warehouse=self.tech_wh, product=self.serial_product, inventory_lot__serial_number='SN-TECH-02', quantity_available=1).exists())
        # Verify SN-TECH-01 is consumed
        self.assertTrue(StockBalance.objects.filter(warehouse=self.tech_wh, product=self.serial_product, inventory_lot__serial_number='SN-TECH-01', quantity_available=0).exists())
        
        mat_serial_2.refresh_from_db()
        self.assertEqual(mat_serial_2.serial_number, 'SN-TECH-01')

    def test_api_endpoints_permissions_and_actions(self):
        """Test the API endpoints, permissions, and supervisor custom actions."""
        # Setup supervisor
        supervisor = User.objects.create_user(username='supervisor_api', password='testpassword')
        UserSquad.objects.create(user=supervisor, role=UserSquad.ROLE_SUPERVISOR)
        
        # Setup catalog and reports
        service_tv = ServiceCatalog.objects.get(code='TV_ADICIONAL')
        report_data = {
            'request_number': 'REQ-API-001',
            'nd_identifier': 'ND-999111',
            'date_msv': '2026-06-07',
            'services': [{'service_id': service_tv.id}],
            'materials': [{'product_id': self.lot_product.id, 'quantity': 2}]
        }
        report = ServiceRequestService.create_report(user=self.technician, data=report_data)
        
        # --- 1. Technician permissions test ---
        self.client.force_login(self.technician)
        
        # Technician tries to approve report -> 403 Forbidden
        response = self.client.post(f'/api/service-requests/{report.id}/approve/')
        self.assertEqual(response.status_code, 403)
        
        # Technician cannot edit a completed request directly.
        edit_payload = {
            'request_number': 'REQ-API-001',
            'nd_identifier': 'ND-999111-EDIT',
            'date_msv': '2026-06-07',
            'services': [{'service_id': service_tv.id}],
            'materials': [{'product_id': self.lot_product.id, 'quantity': 4}]
        }
        response = self.client.put(
            f'/api/service-requests/{report.id}/',
            data=edit_payload,
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 400)

        # Technician can edit their own draft.
        draft = ServiceRequestService.create_report(
            user=self.technician,
            data={
                'is_draft': True,
                'request_number': 'REQ-API-DRAFT-001',
                'comments': 'Partial draft',
                'services': [],
                'materials': []
            }
        )
        draft_edit_payload = {
            'request_number': 'REQ-API-DRAFT-001',
            'nd_identifier': 'ND-DRAFT-EDIT',
            'date_msv': '2026-06-07',
            'services': [{'service_id': service_tv.id}],
            'materials': []
        }
        response = self.client.put(
            f'/api/service-requests/{draft.id}/',
            data=draft_edit_payload,
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 200)
        draft.refresh_from_db()
        self.assertEqual(draft.nd_identifier, 'ND-DRAFT-EDIT')
        
        # --- 2. Supervisor permissions test ---
        self.client.force_login(supervisor)
        
        # Supervisor updates general fields -> 200 OK
        general_payload = {
            'nd_identifier': 'ND-999111-SUPER',
            'reason': 'Supervisor general update'
        }
        response = self.client.patch(
            f'/api/service-requests/{report.id}/update-general-fields/',
            data=general_payload,
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 200)
        report.refresh_from_db()
        self.assertEqual(report.nd_identifier, 'ND-999111-SUPER')
        
        # Supervisor updates material quantity
        mat_lot = report.materials.filter(product=self.lot_product).first()
        mat_payload = {
            'quantity': 1,
            'reason': 'Reduce quantity'
        }
        response = self.client.put(
            f'/api/service-materials/{mat_lot.id}/',
            data=mat_payload,
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 200)
        
        # Supervisor approves report -> 200 OK
        approve_payload = {'comments': 'Approved via API'}
        response = self.client.post(
            f'/api/service-requests/{report.id}/approve/',
            data=approve_payload,
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 200)
        report.refresh_from_db()
        self.assertEqual(report.status, ServiceRequestReport.STATUS_APPROVED)
        
        # --- 3. Post-approval restrictions ---
        self.client.force_login(self.technician)
        
        # Technician tries to edit approved report -> 400 Bad Request
        response = self.client.put(
            f'/api/service-requests/{report.id}/',
            data=edit_payload,
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 400)

