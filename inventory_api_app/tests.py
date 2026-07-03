import os
import json
import datetime
from django.test import TransactionTestCase
from rest_framework.test import APITransactionTestCase
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.utils import timezone
from squad_api_app.models import Squad, UserSquad
from .models import (
    Product,
    Warehouse,
    InventoryLot,
    StockBalance,
    StockMovement,
    ProductCategory,
    UnitOfMeasure,
    InventoryImportBatch,
    InventoryImportError,
    InventoryOutputInvoice,
    InventoryOutputInvoiceItem,
    InventoryOutputInvoiceLog,
    InventoryReturnRequest,
    InventoryReturnItem,
    InventoryTransferRequest,
    InventoryTransferItem,
)
from .services import InventoryService, InventoryImportService, InventoryOutputInvoiceService, InventoryReturnService, InventoryTransferService


class InventoryTestCase(TransactionTestCase):
    def setUp(self):
        # Create standard system entities
        self.user = User.objects.create_user(username='admin', email='admin@procontel.com', password='testpassword')
        self.central_wh = InventoryService.ensure_central_warehouse()
        
        # Create UOM
        self.uom_unit, _ = UnitOfMeasure.objects.get_or_create(
            code='UNIT',
            defaults={'name': 'Unidad', 'abbreviation': 'Und'}
        )
        
        # Create Category
        self.category, _ = ProductCategory.objects.get_or_create(
            code='EQUIPO',
            defaults={'name': 'Equipos de Red'}
        )

        # Create Products
        self.serial_product = Product.objects.create(
            sku='ONT-HUAWEI-01',
            name='ONT Huawei EG8145V5',
            product_type=Product.TYPE_EQUIPMENT,
            tracking_type=Product.TRACKING_SERIAL,
            category=self.category,
            unit_of_measure=self.uom_unit,
            requires_expiration_date=False
        )

        self.lot_product = Product.objects.create(
            sku='FIBRA-DROP-1A',
            name='Cable Drop Fibra Optica 1 Hilo',
            product_type=Product.TYPE_MATERIAL,
            tracking_type=Product.TRACKING_LOT,
            category=self.category,
            unit_of_measure=self.uom_unit
        )

    def test_default_uom_seeding(self):
        """Verifica la existencia de la unidad de medida por defecto"""
        self.assertEqual(self.uom_unit.code, 'UNIT')
        self.assertEqual(self.uom_unit.abbreviation, 'Und')

    def test_excel_csv_parser_classification(self):
        """Prueba la clasificación automática basada en columnas mapeadas"""
        # Formato MB52: contiene Material, Cantidad, Almacen y no contiene series
        mb52_cols = {'sku': 0, 'quantity': 1, 'warehouse_code': 2}
        self.assertEqual(InventoryImportService.classify_sheet(mb52_cols), 'MB52')

        # Formato IQ09: contiene Series y Materiales
        iq09_cols = {'sku': 0, 'serial_number': 1, 'warehouse_code': 2}
        self.assertEqual(InventoryImportService.classify_sheet(iq09_cols), 'IQ09')

        # Formato MB51: contiene Tipo de movimiento o fecha
        mb51_cols = {'sku': 0, 'movement_type': 1, 'quantity': 2}
        self.assertEqual(InventoryImportService.classify_sheet(mb51_cols), 'MB51')

        # Formato Generico
        generic_cols = {'sku': 0, 'product_name': 1}
        self.assertEqual(InventoryImportService.classify_sheet(generic_cols), 'GENERIC')

    def test_fifo_serial_products(self):
        """Prueba que la asignación/salida de series se realice bajo PEPS/FIFO"""
        # Crear 3 series con fechas de ingreso escalonadas
        date_1 = datetime.date(2026, 6, 1)
        date_2 = datetime.date(2026, 6, 2)
        date_3 = datetime.date(2026, 6, 3)

        lot_1 = InventoryService.create_inventory_entry(
            warehouse=self.central_wh, product=self.serial_product, quantity=1,
            supply_date=date_1, serial_number='SN-001', user=self.user
        )
        lot_2 = InventoryService.create_inventory_entry(
            warehouse=self.central_wh, product=self.serial_product, quantity=1,
            supply_date=date_2, serial_number='SN-002', user=self.user
        )
        lot_3 = InventoryService.create_inventory_entry(
            warehouse=self.central_wh, product=self.serial_product, quantity=1,
            supply_date=date_3, serial_number='SN-003', user=self.user
        )

        # Crear técnico y su almacén
        squad = Squad.objects.create(name='SQ-TEST', status=Squad.STATUS_ACTIVE)
        tech_user = User.objects.create_user(username='tecnico_test', password='testpassword')
        UserSquad.objects.create(user=tech_user, role=UserSquad.ROLE_TECHNICIAN, squad=squad)
        tech_wh = InventoryService.ensure_technician_warehouse(tech_user, squad)

        # Asignar 2 unidades sin especificar número de serie (debe gatillar FIFO)
        allocations_1 = InventoryService.assign_products_to_technician(
            source_warehouse=self.central_wh,
            destination_warehouse=tech_wh,
            product=self.serial_product,
            quantity=1,
            serial_number=None,
            user=self.user
        )
        # La primera asignación debe tomar SN-001 (el más antiguo)
        self.assertEqual(allocations_1[0]['serial_number'], 'SN-001')

        # Segunda asignación
        allocations_2 = InventoryService.assign_products_to_technician(
            source_warehouse=self.central_wh,
            destination_warehouse=tech_wh,
            product=self.serial_product,
            quantity=1,
            serial_number=None,
            user=self.user
        )
        # Debe tomar SN-002
        self.assertEqual(allocations_2[0]['serial_number'], 'SN-002')

        # Verificar que SN-003 sigue en el almacén central
        self.assertTrue(
            StockBalance.objects.filter(
                warehouse=self.central_wh, product=self.serial_product,
                inventory_lot=lot_3, quantity_available=1
            ).exists()
        )

    def test_fifo_lot_products(self):
        """Prueba que los materiales controlados por lote apliquen FIFO"""
        date_1 = datetime.date(2026, 6, 1)
        date_2 = datetime.date(2026, 6, 2)

        lot_a = InventoryService.create_inventory_entry(
            warehouse=self.central_wh, product=self.lot_product, quantity=10,
            supply_date=date_1, lot_code='LOTE-A', user=self.user
        )
        lot_b = InventoryService.create_inventory_entry(
            warehouse=self.central_wh, product=self.lot_product, quantity=15,
            supply_date=date_2, lot_code='LOTE-B', user=self.user
        )

        squad = Squad.objects.create(name='SQ-TEST-LOT', status=Squad.STATUS_ACTIVE)
        tech_user = User.objects.create_user(username='tecnico_test_lot', password='testpassword')
        UserSquad.objects.create(user=tech_user, role=UserSquad.ROLE_TECHNICIAN, squad=squad)
        tech_wh = InventoryService.ensure_technician_warehouse(tech_user, squad)

        # Consumir/Transferir 12 unidades (debe vaciar LOTE-A de 10 unidades, y tomar 2 unidades del LOTE-B)
        allocations = InventoryService.transfer_stock(
            source_warehouse=self.central_wh,
            destination_warehouse=tech_wh,
            product=self.lot_product,
            quantity=12,
            user=self.user
        )

        self.assertEqual(len(allocations), 2)
        # Primer lote asignado (LOTE-A)
        self.assertEqual(allocations[0]['lot_code'], 'LOTE-A')
        self.assertEqual(allocations[0]['quantity'], 10)
        # Segundo lote asignado (LOTE-B)
        self.assertEqual(allocations[1]['lot_code'], 'LOTE-B')
        self.assertEqual(allocations[1]['quantity'], 2)

        # Verificar saldos
        self.assertEqual(
            StockBalance.objects.get(warehouse=self.central_wh, product=self.lot_product, inventory_lot=lot_a).quantity_available,
            0
        )
        self.assertEqual(
            StockBalance.objects.get(warehouse=self.central_wh, product=self.lot_product, inventory_lot=lot_b).quantity_available,
            13
        )

    def test_import_validation_and_confirmation_simulated(self):
        """Simula la validación y confirmación de un lote de importación"""
        batch = InventoryImportBatch.objects.create(
            import_number='IMP-TEST-001',
            import_type='CSV',
            file_name='test_inventario.csv',
            status=InventoryImportBatch.STATUS_DRAFT,
            user=self.user
        )

        # Crear archivo temporal CSV simulado en el workspace
        csv_content = (
            "sku,product_name,serial_number,lot_code,quantity,warehouse_code,received_date,category\n"
            "ONT-HUAWEI-01,EG8145V5,SN-IMP-001,,1,CENTRAL,2026-06-05,ACCESORIOS\n"
            "FIBRA-DROP-1A,Drop Cable,,LOTE-IMP-99,50,CENTRAL,2026-06-05,MATERIALES\n"
        )
        
        # Ensure uploads folder exists
        os.makedirs('uploads', exist_ok=True)
        file_path = 'uploads/test_inventario.csv'
        with open(file_path, 'w', encoding='utf-8') as f:
            f.write(csv_content)

        # 1. Analizar
        sheets = InventoryImportService.analyze_file(batch, file_path)
        self.assertEqual(sheets[0]['type'], 'IQ09') # Contiene serial_number

        # 2. Validar
        InventoryImportService.validate_batch(batch, file_path)
        batch.refresh_from_db()
        self.assertEqual(batch.status, InventoryImportBatch.STATUS_VALIDATED)
        self.assertEqual(batch.total_rows, 2)
        self.assertEqual(batch.error_rows, 0)

        # 3. Confirmar
        InventoryImportService.confirm_batch(batch, file_path, self.user)
        batch.refresh_from_db()
        self.assertEqual(batch.status, InventoryImportBatch.STATUS_COMPLETED)

        # Validar que los productos y lotes se hayan insertado y cargado
        self.assertTrue(Product.objects.filter(sku='ONT-HUAWEI-01').exists())
        self.assertTrue(InventoryLot.objects.filter(serial_number='SN-IMP-001').exists())
        self.assertTrue(InventoryLot.objects.filter(lot_code='LOTE-IMP-99').exists())

        # Validar saldos
        self.assertEqual(
            StockBalance.objects.get(warehouse=self.central_wh, product__sku='ONT-HUAWEI-01', inventory_lot__serial_number='SN-IMP-001').quantity_available,
            1
        )
        self.assertEqual(
            StockBalance.objects.get(warehouse=self.central_wh, product__sku='FIBRA-DROP-1A', inventory_lot__lot_code='LOTE-IMP-99').quantity_available,
            50
        )

        # Clean up
        if os.path.exists(file_path):
            os.remove(file_path)

    def test_mb51_report_and_excel(self):
        """Genera movimientos y valida el reporte MB51 en JSON y Excel"""
        # Entrada
        lot = InventoryService.create_inventory_entry(
            warehouse=self.central_wh, product=self.lot_product, quantity=100,
            supply_date=datetime.date(2026, 6, 1), lot_code='LOTE-MB51', user=self.user
        )

        # Movimiento de salida/consumo
        InventoryService.consume_stock(
            warehouse=self.central_wh, product=self.lot_product, quantity=10,
            reference='CONSUMO-01', user=self.user
        )

        # Consultar reporte
        report = InventoryService.get_mb51_report_items(filters={'sku': 'FIBRA-DROP-1A'})
        self.assertEqual(len(report), 2)
        
        # La primera (la de consumo, más reciente)
        self.assertEqual(report[0]['movement_type'], StockMovement.MOVEMENT_CONSUMPTION)
        self.assertEqual(report[0]['quantity_signed'], -10)
        self.assertEqual(report[0]['quantity_out'], 10)
        self.assertEqual(report[0]['balance_after'], 90)

        # La segunda (la entrada)
        self.assertEqual(report[1]['movement_type'], StockMovement.MOVEMENT_ENTRY)
        self.assertEqual(report[1]['quantity_signed'], 100)
        self.assertEqual(report[1]['quantity_in'], 100)
        self.assertEqual(report[1]['balance_after'], 100)

        # Validar exportación a Excel
        excel_output = InventoryService.export_mb51_to_excel(report)
        self.assertIsNotNone(excel_output.read())

    def test_prevent_negative_stock(self):
        """Prueba que el sistema evite stock negativo a nivel de validación y base de datos"""
        with self.assertRaises(ValidationError):
            InventoryService.consume_stock(
                warehouse=self.central_wh,
                product=self.lot_product,
                quantity=999999,
                user=self.user
            )

    def test_lot_less_product_movements(self):
        """Prueba que la lógica funcione sin problemas cuando inventory_lot es None para productos sin lote (TRACKING_NONE)"""
        product_none = Product.objects.create(
            sku='NONE-TRACK-99',
            name='Material sin lote',
            product_type=Product.TYPE_MATERIAL,
            tracking_type=Product.TRACKING_NONE,
            category=self.category,
            unit_of_measure=self.uom_unit
        )
        
        # Entrada sin lote
        InventoryService.create_inventory_entry(
            warehouse=self.central_wh,
            product=product_none,
            quantity=100,
            supply_date=datetime.date(2026, 6, 1),
            lot_code=None,
            user=self.user
        )
        
        # Validar StockBalance
        bal = StockBalance.objects.get(
            warehouse=self.central_wh,
            product=product_none,
            inventory_lot=None
        )
        self.assertEqual(bal.quantity_available, 100)
        
        # Consumir sin lote
        InventoryService.consume_stock(
            warehouse=self.central_wh,
            product=product_none,
            quantity=40,
            user=self.user
        )
        
        bal.refresh_from_db()
        self.assertEqual(bal.quantity_available, 60)
        
        # Verificar movimientos
        movements = StockMovement.objects.filter(product=product_none)
        self.assertEqual(movements.count(), 2)
        self.assertTrue(all(move.inventory_lot is None for move in movements))

    def test_tracking_rules_serialized_quantity(self):
        """Prueba que los productos seriados exijan cantidad 1 y tengan validación de número de serie"""
        # Serializado con cantidad != 1 debe fallar
        with self.assertRaises(ValidationError):
            InventoryService.create_inventory_entry(
                warehouse=self.central_wh,
                product=self.serial_product,
                quantity=10,
                supply_date=datetime.date(2026, 6, 1),
                serial_number='SN-ERR-10',
                user=self.user
            )
        
        # Serializado sin número de serie debe fallar
        with self.assertRaises(ValidationError):
            InventoryService.create_inventory_entry(
                warehouse=self.central_wh,
                product=self.serial_product,
                quantity=1,
                supply_date=datetime.date(2026, 6, 1),
                serial_number=None,
                user=self.user
            )

    def test_tracking_rules_lot_required(self):
        """Prueba que los productos con trazabilidad LOT exijan código de lote"""
        with self.assertRaises(ValidationError):
            InventoryService.create_inventory_entry(
                warehouse=self.central_wh,
                product=self.lot_product,
                quantity=50,
                supply_date=datetime.date(2026, 6, 1),
                lot_code=None,
                user=self.user
            )

    def test_increment_lot_false_does_not_double(self):
        """Prueba que increment_lot=False no duplique la cantidad en InventoryLot"""
        lot = InventoryLot.objects.create(
            product=self.lot_product,
            warehouse=self.central_wh,
            lot_code='LOTE-INC-FALSE',
            supply_date=datetime.date(2026, 6, 1),
            quantity=50
        )
        # Incrementar saldo en el almacén pero con increment_lot=False
        InventoryService._increase_balance_and_lot(
            warehouse=self.central_wh,
            product=self.lot_product,
            inventory_lot=lot,
            quantity=50,
            increment_lot=False
        )
        lot.refresh_from_db()
        self.assertEqual(lot.quantity, 50)
        bal = StockBalance.objects.get(warehouse=self.central_wh, product=self.lot_product, inventory_lot=lot)
        self.assertEqual(bal.quantity_available, 50)

    def test_concurrent_consumptions(self):
        """Prueba que dos consumos concurrentes que exceden el stock disponible no causen stock negativo"""
        import threading
        from django.db import connection

        product = Product.objects.create(
            sku='CONC-TEST-01',
            name='Cable Conc Test',
            product_type=Product.TYPE_MATERIAL,
            tracking_type=Product.TRACKING_NONE,
            category=self.category,
            unit_of_measure=self.uom_unit
        )
        
        # Ingresar 10 unidades
        InventoryService.create_inventory_entry(
            warehouse=self.central_wh, product=product, quantity=10,
            supply_date=datetime.date(2026, 6, 1), user=self.user
        )
        
        errors = []
        successes = []

        def worker():
            connection.close()
            try:
                InventoryService.consume_stock(
                    warehouse=self.central_wh, product=product, quantity=7, user=self.user
                )
                successes.append(True)
            except ValidationError as e:
                errors.append(e)
            finally:
                connection.close()

        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        self.assertEqual(len(successes), 1)
        self.assertEqual(len(errors), 1)
        
        bal = StockBalance.objects.get(warehouse=self.central_wh, product=product)
        self.assertEqual(bal.quantity_available, 3)


class InventoryOutputInvoiceTestCase(TransactionTestCase):
    def setUp(self):
        self.admin_user = User.objects.create_superuser(username='admin_user', email='admin@procontel.com', password='testpassword')
        self.tech_user = User.objects.create_user(username='tech_user', email='tech@procontel.com', password='testpassword')
        
        self.squad = Squad.objects.create(name='Squad 1', status=Squad.STATUS_ACTIVE)
        UserSquad.objects.create(user=self.tech_user, role=UserSquad.ROLE_TECHNICIAN, squad=self.squad)
        
        # Ensure central and technician warehouses
        self.central_wh = InventoryService.ensure_central_warehouse()
        self.tech_wh = InventoryService.ensure_technician_warehouse(self.tech_user, self.squad)
        
        # Setup products
        self.uom_unit, _ = UnitOfMeasure.objects.get_or_create(code='UNIT', defaults={'name': 'Unidad', 'abbreviation': 'Und'})
        self.category, _ = ProductCategory.objects.get_or_create(code='EQUIPO', defaults={'name': 'Equipos'})
        
        self.serial_product = Product.objects.create(
            sku='ONT-HW-99', name='ONT EG8145V5', product_type=Product.TYPE_EQUIPMENT,
            tracking_type=Product.TRACKING_SERIAL, category=self.category, unit_of_measure=self.uom_unit
        )
        self.lot_product = Product.objects.create(
            sku='DROP-99', name='Cable Drop', product_type=Product.TYPE_MATERIAL,
            tracking_type=Product.TRACKING_LOT, category=self.category, unit_of_measure=self.uom_unit
        )
        
        # Seed initial stock in central warehouse
        self.entry_date = datetime.date(2026, 6, 1)
        InventoryService.create_inventory_entry(
            warehouse=self.central_wh, product=self.serial_product, quantity=1,
            supply_date=self.entry_date, serial_number='SN-HW-999', user=self.admin_user
        )
        InventoryService.create_inventory_entry(
            warehouse=self.central_wh, product=self.lot_product, quantity=100,
            supply_date=self.entry_date, lot_code='LOTE-DR-999', user=self.admin_user
        )

    def test_invoice_creation_draft(self):
        data = {
            'source_warehouse_id': self.central_wh.id,
            'destination_type': 'TECHNICIAN',
            'technician_id': self.tech_user.id,
            'comments': 'Draft delivery',
            'status': 'DRAFT',
            'items': [
                {
                    'product_id': self.serial_product.id,
                    'quantity': 1,
                    'serial_number': 'SN-HW-999',
                    'comment': 'Item comment'
                }
            ]
        }
        
        invoice = InventoryOutputInvoiceService.create_invoice(data, self.admin_user)
        self.assertEqual(invoice.status, 'DRAFT')
        self.assertTrue(invoice.invoice_number.startswith('OUT-'))
        self.assertEqual(invoice.items.count(), 1)
        
        source_bal = StockBalance.objects.get(warehouse=self.central_wh, product=self.serial_product)
        self.assertEqual(source_bal.quantity_available, 1)
        self.assertTrue(InventoryOutputInvoiceLog.objects.filter(invoice=invoice, action='CREATED').exists())

    def test_invoice_lifecycle_transfer_and_confirm(self):
        invoice = InventoryOutputInvoiceService.create_invoice({
            'source_warehouse_id': self.central_wh.id,
            'destination_type': 'TECHNICIAN',
            'technician_id': self.tech_user.id,
            'status': 'DRAFT'
        }, self.admin_user)
        
        InventoryOutputInvoiceService.add_invoice_item(invoice.id, {
            'product_id': self.serial_product.id,
            'quantity': 1,
            'serial_number': 'SN-HW-999',
        }, self.admin_user)
        
        InventoryOutputInvoiceService.add_invoice_item(invoice.id, {
            'product_id': self.lot_product.id,
            'quantity': 20,
        }, self.admin_user)
        
        invoice = InventoryOutputInvoiceService.submit_invoice(invoice.id, self.admin_user)
        self.assertEqual(invoice.status, 'PENDING_CONFIRMATION')
        
        source_serial_bal = StockBalance.objects.get(warehouse=self.central_wh, product=self.serial_product)
        self.assertEqual(source_serial_bal.quantity_available, 0)
        
        dest_serial_bal = StockBalance.objects.get(warehouse=self.tech_wh, product=self.serial_product)
        self.assertEqual(dest_serial_bal.quantity_available, 1)
        
        source_lot_bal = StockBalance.objects.get(warehouse=self.central_wh, product=self.lot_product)
        self.assertEqual(source_lot_bal.quantity_available, 80)
        
        dest_lot_bal = StockBalance.objects.get(warehouse=self.tech_wh, product=self.lot_product)
        self.assertEqual(dest_lot_bal.quantity_available, 20)
        
        invoice = InventoryOutputInvoiceService.confirm_invoice(invoice.id, self.admin_user)
        self.assertEqual(invoice.status, 'CONFIRMED')
        self.assertEqual(invoice.authorized_by, self.admin_user)
        self.assertIsNotNone(invoice.authorized_at)

    def test_invoice_reversion(self):
        invoice = InventoryOutputInvoiceService.create_invoice({
            'source_warehouse_id': self.central_wh.id,
            'destination_type': 'TECHNICIAN',
            'technician_id': self.tech_user.id,
            'status': 'PENDING_CONFIRMATION',
            'items': [
                {
                    'product_id': self.lot_product.id,
                    'quantity': 30,
                }
            ]
        }, self.admin_user)
        
        source_lot_bal = StockBalance.objects.get(warehouse=self.central_wh, product=self.lot_product)
        self.assertEqual(source_lot_bal.quantity_available, 70)
        
        invoice = InventoryOutputInvoiceService.reverse_invoice(invoice.id, self.admin_user, "Error in invoice")
        self.assertEqual(invoice.status, 'REVERSED')
        
        source_lot_bal.refresh_from_db()
        self.assertEqual(source_lot_bal.quantity_available, 100)
        
        rev_log = InventoryOutputInvoiceLog.objects.filter(invoice=invoice, action='REVERSED').first()
        self.assertIsNotNone(rev_log)
        self.assertEqual(rev_log.reason, "Error in invoice")

    def test_pdf_generation(self):
        invoice = InventoryOutputInvoiceService.create_invoice({
            'source_warehouse_id': self.central_wh.id,
            'destination_type': 'TECHNICIAN',
            'technician_id': self.tech_user.id,
            'status': 'PENDING_CONFIRMATION',
            'items': [
                {
                    'product_id': self.lot_product.id,
                    'quantity': 5,
                }
            ]
        }, self.admin_user)
        
        pdf_content = InventoryOutputInvoiceService.generate_invoice_pdf(invoice.id, self.admin_user)
        self.assertTrue(pdf_content.startswith(b'%PDF'))

    def test_api_create_and_lifecycle(self):
        self.client.force_login(self.admin_user)
        
        create_payload = {
            'source_warehouse': self.central_wh.id,
            'destination_type': 'TECHNICIAN',
            'technician': self.tech_user.id,
            'comments': 'API created',
            'status': 'DRAFT',
            'output_date': str(timezone.now().date())
        }
        response = self.client.post(
            '/api/inventory/output-invoices/',
            data=json.dumps(create_payload),
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 201)
        invoice_id = response.data['id']
        
        item_payload = {
            'product': self.lot_product.id,
            'quantity': 15,
            'comment': 'API item comment'
        }
        response = self.client.post(
            f'/api/inventory/output-invoices/{invoice_id}/items/',
            data=json.dumps(item_payload),
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 201)
        
        response = self.client.post(f'/api/inventory/output-invoices/{invoice_id}/submit/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['status'], 'PENDING_CONFIRMATION')
        
        dest_lot_bal = StockBalance.objects.get(warehouse=self.tech_wh, product=self.lot_product)
        self.assertEqual(dest_lot_bal.quantity_available, 15)
        
        response = self.client.post(f'/api/inventory/output-invoices/{invoice_id}/confirm/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['status'], 'CONFIRMED')
        
        reverse_payload = {'reason': 'Incorrect assignment'}
        response = self.client.post(
            f'/api/inventory/output-invoices/{invoice_id}/reverse/',
            data=json.dumps(reverse_payload),
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['status'], 'REVERSED')
        
        dest_lot_bal.refresh_from_db()
        self.assertEqual(dest_lot_bal.quantity_available, 0)
        
        response = self.client.get(f'/api/inventory/output-invoices/{invoice_id}/pdf/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['content-type'], 'application/pdf')


class InventoryReturnAndTransferTestCase(APITransactionTestCase):
    def setUp(self):
        # Create users
        self.supervisor = User.objects.create_superuser(username='supervisor_user', email='super@procontel.com', password='testpassword')
        self.tech_src = User.objects.create_user(username='tech_src', email='src@procontel.com', password='testpassword')
        self.tech_dest = User.objects.create_user(username='tech_dest', email='dest@procontel.com', password='testpassword')
        
        # Setup squad profiles
        self.squad = Squad.objects.create(name='Squad A', status=Squad.STATUS_ACTIVE)
        UserSquad.objects.create(user=self.tech_src, role=UserSquad.ROLE_TECHNICIAN, squad=self.squad)
        UserSquad.objects.create(user=self.tech_dest, role=UserSquad.ROLE_TECHNICIAN, squad=self.squad)
        UserSquad.objects.create(user=self.supervisor, role=UserSquad.ROLE_SUPERVISOR)
        
        # Warehouses
        self.central_wh = InventoryService.ensure_central_warehouse()
        self.tech_src_wh = InventoryService.ensure_technician_warehouse(self.tech_src, self.squad)
        self.tech_dest_wh = InventoryService.ensure_technician_warehouse(self.tech_dest, self.squad)
        
        # UOM and category
        self.uom_unit, _ = UnitOfMeasure.objects.get_or_create(code='UNIT', defaults={'name': 'Unidad', 'abbreviation': 'Und'})
        self.category, _ = ProductCategory.objects.get_or_create(code='EQUIPO', defaults={'name': 'Equipos'})
        
        # Products
        self.serial_prod = Product.objects.create(
            sku='ONT-Huawei-T1', name='ONT EG8145V5', product_type=Product.TYPE_EQUIPMENT,
            tracking_type=Product.TRACKING_SERIAL, category=self.category, unit_of_measure=self.uom_unit
        )
        self.lot_prod = Product.objects.create(
            sku='Cable-T1', name='Cable Drop', product_type=Product.TYPE_MATERIAL,
            tracking_type=Product.TRACKING_LOT, category=self.category, unit_of_measure=self.uom_unit
        )
        
        # Seed initial stock in central warehouse
        self.entry_date = datetime.date(2026, 6, 1)
        InventoryService.create_inventory_entry(
            warehouse=self.central_wh, product=self.serial_prod, quantity=1,
            supply_date=self.entry_date, serial_number='SN-999-XYZ', user=self.supervisor
        )
        InventoryService.create_inventory_entry(
            warehouse=self.central_wh, product=self.lot_prod, quantity=100,
            supply_date=self.entry_date, lot_code='LOTE-999-XYZ', user=self.supervisor
        )
        
        # Deliver products to tech_src using an invoice
        self.invoice = InventoryOutputInvoiceService.create_invoice({
            'source_warehouse_id': self.central_wh.id,
            'destination_type': 'TECHNICIAN',
            'technician_id': self.tech_src.id,
            'status': 'DRAFT'
        }, self.supervisor)
        
        InventoryOutputInvoiceService.add_invoice_item(self.invoice.id, {
            'product_id': self.serial_prod.id,
            'quantity': 1,
            'serial_number': 'SN-999-XYZ',
        }, self.supervisor)
        
        InventoryOutputInvoiceService.add_invoice_item(self.invoice.id, {
            'product_id': self.lot_prod.id,
            'quantity': 50,
        }, self.supervisor)
        
        self.invoice = InventoryOutputInvoiceService.submit_invoice(self.invoice.id, self.supervisor)
        self.invoice = InventoryOutputInvoiceService.confirm_invoice(self.invoice.id, self.supervisor)

    def test_return_lifecycle(self):
        # 1. Check returnable items
        items = InventoryReturnService.get_returnable_items_from_invoice(self.invoice.id, self.tech_src)
        self.assertEqual(len(items), 2)
        
        # 2. Create return request
        ret_req = InventoryReturnService.create_return_from_invoice(self.invoice.id, self.tech_src, {'reason': 'Incorrect request'})
        self.assertEqual(ret_req.status, InventoryReturnRequest.STATUS_DRAFT)
        
        # Add return items
        item_serial = [i for i in items if i['serial_number'] == 'SN-999-XYZ'][0]
        item_lot = [i for i in items if i['serial_number'] is None][0]
        
        db_item_serial = InventoryReturnService.add_return_item(
            return_request=ret_req,
            product=self.serial_prod,
            output_invoice_item=InventoryOutputInvoiceItem.objects.get(pk=item_serial['output_invoice_item_id']),
            quantity=1,
            serial_number='SN-999-XYZ'
        )
        
        db_item_lot = InventoryReturnService.add_return_item(
            return_request=ret_req,
            product=self.lot_prod,
            output_invoice_item=InventoryOutputInvoiceItem.objects.get(pk=item_lot['output_invoice_item_id']),
            quantity=20
        )
        
        self.assertEqual(ret_req.items.count(), 2)
        
        # 3. Submit return request
        InventoryReturnService.submit_return(ret_req.id, self.tech_src)
        ret_req.refresh_from_db()
        self.assertEqual(ret_req.status, InventoryReturnRequest.STATUS_PENDING_REVIEW)
        
        # 4. Physical reception by Bodega (simulated by supervisor here)
        items_conditions = [
            {'item_id': db_item_serial.id, 'condition': InventoryReturnItem.COND_GOOD, 'comment': 'Perfect state'},
            {'item_id': db_item_lot.id, 'condition': InventoryReturnItem.COND_DEFECTIVE, 'comment': 'Damaged in transit'}
        ]
        InventoryReturnService.receive_return_physically(ret_req.id, self.supervisor, items_conditions)
        ret_req.refresh_from_db()
        self.assertEqual(ret_req.status, InventoryReturnRequest.STATUS_RECEIVED)
        
        # 5. Approve return request
        InventoryReturnService.approve_return(ret_req.id, self.supervisor)
        ret_req.refresh_from_db()
        self.assertEqual(ret_req.status, InventoryReturnRequest.STATUS_APPROVED)
        
        # Verify inventory updates:
        # Serial item was Good -> back to Central warehouse
        bal_serial_central = StockBalance.objects.get(warehouse=self.central_wh, product=self.serial_prod, inventory_lot__serial_number='SN-999-XYZ')
        self.assertEqual(bal_serial_central.quantity_available, 1)
        
        # Lot item was Defective -> goes to Defective warehouse
        defective_wh = Warehouse.objects.get(warehouse_type=Warehouse.TYPE_DEFECTIVE)
        bal_lot_defective = StockBalance.objects.get(warehouse=defective_wh, product=self.lot_prod)
        self.assertEqual(bal_lot_defective.quantity_available, 20)
        
        # Technician stock decreased:
        # Serial -> 0
        bal_serial_tech = StockBalance.objects.get(warehouse=self.tech_src_wh, product=self.serial_prod)
        self.assertEqual(bal_serial_tech.quantity_available, 0)
        # Lot -> 50 - 20 = 30
        bal_lot_tech = StockBalance.objects.get(warehouse=self.tech_src_wh, product=self.lot_prod, inventory_lot__lot_code='LOTE-999-XYZ')
        self.assertEqual(bal_lot_tech.quantity_available, 30)

        # 6. Reversal
        InventoryReturnService.reverse_return(ret_req.id, self.supervisor, 'Wrong approval')
        ret_req.refresh_from_db()
        self.assertEqual(ret_req.status, InventoryReturnRequest.STATUS_REVERSED)
        
        # Stock back to tech
        bal_serial_tech.refresh_from_db()
        self.assertEqual(bal_serial_tech.quantity_available, 1)
        bal_lot_tech.refresh_from_db()
        self.assertEqual(bal_lot_tech.quantity_available, 50)
        
        # Stock deducted from Central/Defective
        bal_serial_central.refresh_from_db()
        self.assertEqual(bal_serial_central.quantity_available, 0)
        bal_lot_defective.refresh_from_db()
        self.assertEqual(bal_lot_defective.quantity_available, 0)

    def test_transfer_lifecycle(self):
        # 1. Create transfer request (DRAFT)
        transfer_data = {
            'source_type': 'TECHNICIAN',
            'source_technician_id': self.tech_src.id,
            'destination_type': 'TECHNICIAN',
            'destination_technician_id': self.tech_dest.id,
            'reason': 'Need materials in field',
            'comments': 'Field transfer'
        }
        transfer = InventoryTransferService.create_transfer(transfer_data, self.tech_src)
        self.assertEqual(transfer.status, InventoryTransferRequest.STATUS_DRAFT)
        
        # Add items
        item_serial = InventoryTransferService.add_transfer_item(
            transfer_request=transfer,
            product=self.serial_prod,
            quantity=1,
            serial_number='SN-999-XYZ'
        )
        
        item_lot = InventoryTransferService.add_transfer_item(
            transfer_request=transfer,
            product=self.lot_prod,
            quantity=10
        )
        
        # 3. Submit transfer
        InventoryTransferService.submit_transfer(transfer.id, self.tech_src)
        transfer.refresh_from_db()
        self.assertEqual(transfer.status, InventoryTransferRequest.STATUS_PENDING_RECEIPT)
        
        # 2. Check reservation: other consumes/transfers for the same stock must fail
        from django.db import transaction
        with self.assertRaises(ValidationError):
            with transaction.atomic():
                InventoryService.select_fifo_stock(self.tech_src_wh, self.serial_prod, 1, serial_number='SN-999-XYZ')
            
        with self.assertRaises(ValidationError):
            with transaction.atomic():
                InventoryService.select_fifo_stock(self.tech_src_wh, self.lot_prod, 45)
            
        # 40 should succeed
        with transaction.atomic():
            balances = InventoryService.select_fifo_stock(self.tech_src_wh, self.lot_prod, 40)
        self.assertEqual(sum(b.quantity_available for b in balances), 40)
        
        # 4. Confirm receipt by receiver technician
        InventoryTransferService.confirm_transfer_received(transfer.id, self.tech_dest)
        transfer.refresh_from_db()
        self.assertEqual(transfer.status, InventoryTransferRequest.STATUS_PENDING_APPROVAL)
        
        # 5. Approve transfer by supervisor
        InventoryTransferService.approve_transfer(transfer.id, self.supervisor)
        transfer.refresh_from_db()
        self.assertEqual(transfer.status, InventoryTransferRequest.STATUS_APPROVED)
        
        # Verify stocks
        # Serial moved to tech_dest
        bal_serial_src = StockBalance.objects.get(warehouse=self.tech_src_wh, product=self.serial_prod)
        self.assertEqual(bal_serial_src.quantity_available, 0)
        bal_serial_dest = StockBalance.objects.get(warehouse=self.tech_dest_wh, product=self.serial_prod)
        self.assertEqual(bal_serial_dest.quantity_available, 1)
        
        # Lot moved (10 units)
        bal_lot_src = StockBalance.objects.get(warehouse=self.tech_src_wh, product=self.lot_prod)
        self.assertEqual(bal_lot_src.quantity_available, 40)
        bal_lot_dest = StockBalance.objects.get(warehouse=self.tech_dest_wh, product=self.lot_prod)
        self.assertEqual(bal_lot_dest.quantity_available, 10)
        
        # Check PDF generation
        pdf_bytes = InventoryTransferService.generate_transfer_pdf(transfer, self.supervisor)
        self.assertTrue(pdf_bytes.startswith(b'%PDF'))

    def test_transfer_reversal(self):
        # Setup transfer
        transfer_data = {
            'source_type': 'TECHNICIAN',
            'source_technician_id': self.tech_src.id,
            'destination_type': 'TECHNICIAN',
            'destination_technician_id': self.tech_dest.id,
        }
        transfer = InventoryTransferService.create_transfer(transfer_data, self.tech_src)
        InventoryTransferService.add_transfer_item(transfer, self.serial_prod, 1, 'SN-999-XYZ')
        InventoryTransferService.submit_transfer(transfer.id, self.tech_src)
        InventoryTransferService.confirm_transfer_received(transfer.id, self.tech_dest)
        InventoryTransferService.approve_transfer(transfer.id, self.supervisor)
        
        # Reverse
        InventoryTransferService.reverse_transfer(transfer.id, self.supervisor, 'Mistake')
        transfer.refresh_from_db()
        self.assertEqual(transfer.status, InventoryTransferRequest.STATUS_REVERSED)
        
        # Stock back to src
        bal_serial_src = StockBalance.objects.get(warehouse=self.tech_src_wh, product=self.serial_prod)
        self.assertEqual(bal_serial_src.quantity_available, 1)
        bal_serial_dest = StockBalance.objects.get(warehouse=self.tech_dest_wh, product=self.serial_prod)
        self.assertEqual(bal_serial_dest.quantity_available, 0)

    def test_api_endpoints_return_and_transfer(self):
        self.client.force_authenticate(user=self.tech_src)
        
        # Test Return API Create
        return_payload = {
            'output_invoice': self.invoice.id,
            'comments': 'API Return',
            'items': [
                {
                    'product': self.lot_prod.id,
                    'quantity': 5,
                    'output_invoice_item': self.invoice.items.filter(product=self.lot_prod).first().id
                }
            ]
        }
        response = self.client.post(
            '/api/inventory/returns/',
            data=json.dumps(return_payload),
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 201)
        ret_id = response.data['id']
        
        # Submit return via API
        response = self.client.post(f'/api/inventory/returns/{ret_id}/submit/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['status'], 'PENDING_REVIEW')

