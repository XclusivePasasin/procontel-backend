from datetime import date

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from inventory_api_app.models import (
    Product,
    ProductCategory,
    StockBalance,
    UnitOfMeasure,
    Warehouse,
)
from inventory_api_app.services import InventoryService
from squad_api_app.models import Squad, UserSquad


class Command(BaseCommand):
    help = "Seed demo inventory data for local development and manual testing."

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset-demo-stock",
            action="store_true",
            help="Remove demo stock balances and lots before creating demo entries again.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        self.stdout.write("Seeding inventory demo data...")

        admin_user = self._get_or_create_demo_user(
            username="inventory.admin",
            email="inventory.admin@procontel.local",
            first_name="Inventory",
            last_name="Admin",
            is_staff=True,
            is_superuser=True,
        )
        technician = self._get_or_create_demo_user(
            username="demo.technician",
            email="demo.technician@procontel.local",
            first_name="Demo",
            last_name="Technician",
        )

        squad, _ = Squad.objects.get_or_create(
            name="Demo Installation Squad",
            defaults={
                "description": "Demo squad used for inventory testing.",
                "status": Squad.STATUS_ACTIVE,
            },
        )
        UserSquad.objects.update_or_create(
            user=admin_user,
            defaults={"role": UserSquad.ROLE_ADMIN, "squad": squad},
        )
        UserSquad.objects.update_or_create(
            user=technician,
            defaults={"role": UserSquad.ROLE_TECHNICIAN, "squad": squad},
        )

        central_warehouse = InventoryService.ensure_central_warehouse()
        technician_warehouse = InventoryService.ensure_technician_warehouse(technician, squad)

        defective_warehouse, _ = Warehouse.objects.get_or_create(
            code="DEFECTIVE-DEMO",
            defaults={
                "name": "Demo Defective Warehouse",
                "warehouse_type": Warehouse.TYPE_DEFECTIVE,
                "is_active": True,
            },
        )

        categories = self._seed_categories()
        units = self._seed_units()
        products = self._seed_products(categories, units)

        if options["reset_demo_stock"]:
            self._reset_demo_stock(products)

        self._seed_stock_entries(central_warehouse, products, admin_user)
        self._seed_technician_transfer(central_warehouse, technician_warehouse, products, admin_user)

        self.stdout.write(
            self.style.SUCCESS(
                "Inventory demo data seeded successfully. "
                f"Central warehouse: {central_warehouse.code}; "
                f"technician warehouse: {technician_warehouse.code}; "
                f"defective warehouse: {defective_warehouse.code}."
            )
        )

    def _get_or_create_demo_user(self, *, username, email, first_name, last_name, is_staff=False, is_superuser=False):
        User = get_user_model()
        user, created = User.objects.get_or_create(
            username=username,
            defaults={
                "email": email,
                "first_name": first_name,
                "last_name": last_name,
                "is_staff": is_staff,
                "is_superuser": is_superuser,
            },
        )
        if created:
            user.set_password("DemoInventory123!")
            user.save(update_fields=["password"])
        return user

    def _seed_categories(self):
        category_data = [
            ("FIBER", "Fiber Optic Materials", "Fiber optic cables, connectors, and accessories."),
            ("CPE", "Customer Premises Equipment", "Routers, ONTs, and modems installed at customer sites."),
            ("TOOLS", "Technician Tools", "Reusable tools used by field technicians."),
            ("SPARES", "Spare Parts", "Replacement parts for service and maintenance work."),
        ]
        return {
            code: ProductCategory.objects.update_or_create(
                code=code,
                defaults={"name": name, "description": description},
            )[0]
            for code, name, description in category_data
        }

    def _seed_units(self):
        unit_data = [
            ("UNIT", "Unit", "u"),
            ("METER", "Meter", "m"),
            ("BOX", "Box", "box"),
            ("ROLL", "Roll", "roll"),
            ("KIT", "Kit", "kit"),
        ]
        return {
            code: UnitOfMeasure.objects.update_or_create(
                code=code,
                defaults={"name": name, "abbreviation": abbreviation},
            )[0]
            for code, name, abbreviation in unit_data
        }

    def _seed_products(self, categories, units):
        product_data = [
            {
                "sku": "DEMO-FOC-001",
                "name": "Drop Fiber Cable 1 Core",
                "description": "Single-core drop fiber cable for FTTH installations.",
                "category": categories["FIBER"],
                "unit_of_measure": units["METER"],
                "product_type": Product.TYPE_MATERIAL,
                "tracking_type": Product.TRACKING_LOT,
                "min_stock": 500,
                "max_stock": 5000,
                "reorder_point": 1000,
            },
            {
                "sku": "DEMO-CON-001",
                "name": "SC/APC Fast Connector",
                "description": "Fast connector for field fiber termination.",
                "category": categories["FIBER"],
                "unit_of_measure": units["UNIT"],
                "product_type": Product.TYPE_MATERIAL,
                "tracking_type": Product.TRACKING_NONE,
                "min_stock": 50,
                "max_stock": 1000,
                "reorder_point": 150,
            },
            {
                "sku": "DEMO-ONT-001",
                "name": "GPON ONT 1GE WiFi",
                "description": "Serialized customer ONT for GPON service.",
                "category": categories["CPE"],
                "unit_of_measure": units["UNIT"],
                "product_type": Product.TYPE_EQUIPMENT,
                "tracking_type": Product.TRACKING_SERIAL,
                "min_stock": 10,
                "max_stock": 200,
                "reorder_point": 25,
            },
            {
                "sku": "DEMO-RTR-001",
                "name": "Dual Band Router",
                "description": "Serialized router used for residential installations.",
                "category": categories["CPE"],
                "unit_of_measure": units["UNIT"],
                "product_type": Product.TYPE_EQUIPMENT,
                "tracking_type": Product.TRACKING_SERIAL,
                "min_stock": 10,
                "max_stock": 200,
                "reorder_point": 25,
            },
            {
                "sku": "DEMO-TLS-001",
                "name": "Fiber Cleaning Kit",
                "description": "Reusable fiber cleaning kit for technicians.",
                "category": categories["TOOLS"],
                "unit_of_measure": units["KIT"],
                "product_type": Product.TYPE_EQUIPMENT,
                "tracking_type": Product.TRACKING_LOT,
                "min_stock": 3,
                "max_stock": 30,
                "reorder_point": 5,
            },
            {
                "sku": "DEMO-SPL-001",
                "name": "1x8 PLC Splitter",
                "description": "Optical splitter for FTTH distribution networks.",
                "category": categories["SPARES"],
                "unit_of_measure": units["UNIT"],
                "product_type": Product.TYPE_MATERIAL,
                "tracking_type": Product.TRACKING_NONE,
                "min_stock": 20,
                "max_stock": 300,
                "reorder_point": 50,
            },
        ]

        products = {}
        for data in product_data:
            product, _ = Product.objects.update_or_create(
                sku=data["sku"],
                defaults=data,
            )
            products[product.sku] = product
        return products

    def _reset_demo_stock(self, products):
        demo_products = list(products.values())
        StockBalance.objects.filter(product__in=demo_products).delete()
        for product in demo_products:
            product.inventory_lots.all().delete()
            product.movements.all().delete()

    def _seed_stock_entries(self, warehouse, products, user):
        entries = [
            {
                "sku": "DEMO-FOC-001",
                "quantity": 1200,
                "lot_code": "DEMO-FOC-LOT-2026-01",
                "supply_date": date(2026, 1, 10),
            },
            {
                "sku": "DEMO-CON-001",
                "quantity": 250,
                "lot_code": "DEMO-CON-GENERAL",
                "supply_date": date(2026, 1, 12),
            },
            {
                "sku": "DEMO-TLS-001",
                "quantity": 8,
                "lot_code": "DEMO-TLS-LOT-2026-01",
                "supply_date": date(2026, 1, 15),
            },
            {
                "sku": "DEMO-SPL-001",
                "quantity": 80,
                "lot_code": "DEMO-SPL-GENERAL",
                "supply_date": date(2026, 1, 18),
            },
        ]

        for entry in entries:
            product = products[entry["sku"]]
            if self._has_stock_entry(warehouse, product, entry["lot_code"], None):
                continue
            InventoryService.create_inventory_entry(
                warehouse=warehouse,
                product=product,
                quantity=entry["quantity"],
                supply_date=entry["supply_date"],
                lot_code=entry["lot_code"],
                reference="DEMO-SEED",
                user=user,
            )

        serial_entries = [
            ("DEMO-ONT-001", "ONT-DEMO-0001", "00:11:22:33:44:01"),
            ("DEMO-ONT-001", "ONT-DEMO-0002", "00:11:22:33:44:02"),
            ("DEMO-ONT-001", "ONT-DEMO-0003", "00:11:22:33:44:03"),
            ("DEMO-RTR-001", "RTR-DEMO-0001", "00:AA:BB:CC:DD:01"),
            ("DEMO-RTR-001", "RTR-DEMO-0002", "00:AA:BB:CC:DD:02"),
        ]

        for sku, serial_number, mac_address in serial_entries:
            product = products[sku]
            if self._has_stock_entry(warehouse, product, None, serial_number):
                continue
            InventoryService.create_inventory_entry(
                warehouse=warehouse,
                product=product,
                quantity=1,
                supply_date=date(2026, 1, 20),
                serial_number=serial_number,
                mac_1=mac_address,
                reference="DEMO-SEED",
                user=user,
            )

    def _seed_technician_transfer(self, source_warehouse, destination_warehouse, products, user):
        transfer_plan = [
            ("DEMO-CON-001", 20, None),
            ("DEMO-SPL-001", 4, None),
            ("DEMO-ONT-001", 1, "ONT-DEMO-0001"),
        ]

        for sku, quantity, serial_number in transfer_plan:
            product = products[sku]
            if self._warehouse_has_product_stock(destination_warehouse, product, serial_number):
                continue
            InventoryService.transfer_stock(
                source_warehouse=source_warehouse,
                destination_warehouse=destination_warehouse,
                product=product,
                quantity=quantity,
                serial_number=serial_number,
                reference="DEMO-TECH-STOCK",
                user=user,
            )

    def _has_stock_entry(self, warehouse, product, lot_code, serial_number):
        return product.inventory_lots.filter(
            warehouse=warehouse,
            lot_code=lot_code,
            serial_number=serial_number,
        ).exists()

    def _warehouse_has_product_stock(self, warehouse, product, serial_number=None):
        queryset = StockBalance.objects.filter(
            warehouse=warehouse,
            product=product,
            quantity_available__gt=0,
        )
        if serial_number:
            queryset = queryset.filter(inventory_lot__serial_number=serial_number)
        return queryset.exists()
