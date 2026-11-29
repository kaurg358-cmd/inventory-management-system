"""Idempotent operational sample dataset for the Inventory Management System."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from database.db import db
from services.alert_service import evaluate_product_alert
from services.auth_service import hash_password

def _days_ago(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")

def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

def seed_if_empty(force: bool = False) -> bool:
    """Populate realistic sample records if the database has no categories/users yet."""
    existing_users = db.fetchone("SELECT COUNT(*) AS cnt FROM users")
    existing_cats = db.fetchone("SELECT COUNT(*) AS cnt FROM categories")
    if not force and existing_users and int(existing_users["cnt"]) > 0 and existing_cats and int(existing_cats["cnt"]) > 0:
        return False

    now = _utc_now()

    with db.transaction() as tx:
        if not existing_users or int(existing_users["cnt"]) == 0:
            users = [
                ("admin", "admin@ims-ops.local", "Alex Morgan (Operations Admin)", "AdminOps@352!", "admin"),
                ("manager", "manager@ims-ops.local", "Priya Patel (Inventory Manager)", "ManagerOps@352!", "manager"),
                ("staff", "staff@ims-ops.local", "Liam Chen (Warehouse Controller)", "StaffOps@352!", "staff"),
            ]
            for uname, email, full_name, pwd, role in users:
                tx.insert(
                    """
                    INSERT INTO users (username, email, full_name, password_hash, role, is_active, created_at)
                    VALUES (?, ?, ?, ?, ?, 1, ?)
                    """,
                    (uname, email, full_name, hash_password(pwd), role, now),
                )

        if existing_cats and int(existing_cats["cnt"]) > 0:
            return True

        categories = [
            ("Electronics & Peripherals", "Workstation hardware, barcode scanners, monitors, and accessories."),
            ("Packaging & Shipping", "Corrugated cartons, thermal labels, void fill, and pallet wrap."),
            ("Safety & PPE", "Warehouse gloves, high-visibility vests, goggles, and first-aid kits."),
            ("Office & Consumables", "Printer toners, paper reams, stationary, and thermal receipt rolls."),
            ("Warehouse Equipment", "Pallet jacks, shelving brackets, storage bins, and spare parts."),
        ]
        cat_ids: dict[str, int] = {}
        for name, desc in categories:
            cat_ids[name] = tx.insert(
                "INSERT INTO categories (name, description, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (name, desc, now, now),
            )

        suppliers = [
            ("Apex Tech Distribution", "Hannah Brooks", "orders@apextech.example.com", "+44 20 7946 0112", "14 Silicon Way, Reading", 4, "active"),
            ("PackRight Logistics Ltd", "David Okafor", "supply@packright.example.com", "+44 121 496 0421", "88 Freight Park, Birmingham", 3, "active"),
            ("SafeGuard Industrial", "Claire Evans", "sales@safeguard.example.com", "+44 161 496 0833", "22 Millgate Rd, Manchester", 5, "active"),
            ("Metro Office Supply", "Samir Khan", "desk@metrooffice.example.com", "+44 113 496 0945", "5 Station St, Leeds", 2, "active"),
        ]
        sup_ids: dict[str, int] = {}
        for name, contact, email, phone, addr, lt, status in suppliers:
            sup_ids[name] = tx.insert(
                """
                INSERT INTO suppliers (name, contact_person, email, phone, address, lead_time_days, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (name, contact, email, phone, addr, lt, status, now, now),
            )

        products_spec = [
            ("ELEC-1001", "Wireless Barcode Scanner Pro", "2D handheld USB/Bluetooth warehouse scanner", "Electronics & Peripherals", "Apex Tech Distribution", "units", 58.00, 95.00, 8, 6, 40, 2.5, 4, 28, 2),
            ("ELEC-1002", "24-Inch IPS Workstation Monitor", "Full HD anti-glare display for dispatch desks", "Electronics & Peripherals", "Apex Tech Distribution", "units", 125.00, 189.00, 4, 4, 20, 1.0, 4, 6, 0),
            ("PACK-2001", "Heavy-Duty Shipping Boxes (40x30x25cm)", "Double-wall corrugated ecommerce cartons", "Packaging & Shipping", "PackRight Logistics Ltd", "packs", 14.50, 24.00, 25, 20, 150, 12.0, 3, 42, 4),
            ("PACK-2002", "Thermal Shipping Labels (Roll of 1000)", "4x6 direct thermal adhesive dispatch labels", "Packaging & Shipping", "PackRight Logistics Ltd", "rolls", 9.00, 16.50, 15, 10, 80, 6.0, 3, 12, 0),
            ("PACK-2003", "Industrial Pallet Stretch Wrap", "400mm x 300m clear pallet wrapping film", "Packaging & Shipping", "PackRight Logistics Ltd", "rolls", 11.20, 19.00, 10, 8, 60, 3.0, 3, 0, 0),
            ("PPE-3001", "Cut-Resistant Warehouse Gloves (L)", "EN388 Level 5 grip safety gloves", "Safety & PPE", "SafeGuard Industrial", "pairs", 4.80, 9.50, 20, 15, 100, 4.0, 5, 55, 5),
            ("PPE-3002", "High-Visibility Safety Vest", "ANSI/EN ISO 20471 reflective vest", "Safety & PPE", "SafeGuard Industrial", "units", 6.50, 13.00, 10, 8, 50, 1.5, 5, 18, 0),
            ("OFF-4001", "A4 Copy Paper 80gsm (Box of 5 Reams)", "FSC-certified office and picking-slip paper", "Office & Consumables", "Metro Office Supply", "boxes", 18.00, 29.00, 8, 6, 45, 2.0, 2, 30, 0),
            ("OFF-4002", "Laser Printer Toner Cartridge (Black)", "High-yield 6,000-page toner cartridge", "Office & Consumables", "Metro Office Supply", "units", 42.00, 68.00, 4, 3, 18, 0.8, 2, 3, 0),
            ("WH-5001", "Stackable Heavy-Duty Storage Bins (30L)", "Reinforced picking bins with label slots", "Warehouse Equipment", "SafeGuard Industrial", "units", 12.00, 22.00, 12, 10, 70, 2.0, 5, 44, 0),
        ]

        prod_ids: dict[str, int] = {}
        for (
            sku, name, desc, cat_name, sup_name, uom, cost, price,
            min_lvl, safety, target, avg_daily, lt, qty, reserved
        ) in products_spec:
            rop = round((avg_daily * lt) + safety)
            pid = tx.insert(
                """
                INSERT INTO products (
                    sku, name, description, category_id, supplier_id, unit_of_measure,
                    purchase_cost, selling_price, minimum_stock_level, safety_stock,
                    reorder_point, target_stock_level, average_daily_demand, lead_time_days,
                    is_active, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    sku, name, desc, cat_ids[cat_name], sup_ids[sup_name], uom,
                    cost, price, min_lvl, safety, rop, target, avg_daily, lt, now, now
                ),
            )
            prod_ids[sku] = pid
            avail = max(0, qty - reserved)
            tx.insert(
                """
                INSERT INTO inventory (product_id, current_quantity, reserved_quantity, available_quantity, last_counted_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (pid, qty, reserved, avail, now, now),
            )

        seed_txs = [
            ("SEED-IN-001", "ELEC-1001", "STOCK_IN", 35, 0, 35, "Initial Warehouse Intake", "GRN-INIT-01", "Apex Tech Distribution", 12),
            ("SEED-OUT-001", "ELEC-1001", "STOCK_OUT", -7, 35, 28, "Sale", "ORD-8812", None, 4),
            ("SEED-IN-002", "PACK-2001", "STOCK_IN", 90, 0, 90, "Initial Bulk Intake", "GRN-INIT-02", "PackRight Logistics Ltd", 11),
            ("SEED-OUT-002", "PACK-2001", "STOCK_OUT", -28, 90, 62, "Customer Order", "BATCH-104", None, 6),
            ("SEED-OUT-003", "PACK-2001", "STOCK_OUT", -20, 62, 42, "Customer Order", "BATCH-109", None, 2),
            ("SEED-IN-003", "PACK-2002", "STOCK_IN", 40, 0, 40, "Initial Label Intake", "GRN-INIT-03", "PackRight Logistics Ltd", 10),
            ("SEED-OUT-004", "PACK-2002", "STOCK_OUT", -18, 40, 22, "Internal Usage", "DISP-220", None, 5),
            ("SEED-OUT-005", "PACK-2002", "STOCK_OUT", -10, 22, 12, "Internal Usage", "DISP-228", None, 1),
            ("SEED-IN-004", "PACK-2003", "STOCK_IN", 15, 0, 15, "Initial Film Intake", "GRN-INIT-04", "PackRight Logistics Ltd", 9),
            ("SEED-OUT-006", "PACK-2003", "STOCK_OUT", -15, 15, 0, "Internal Usage", "PAL-091", None, 1),
            ("SEED-IN-005", "PPE-3001", "STOCK_IN", 70, 0, 70, "PPE Stock Intake", "GRN-INIT-05", "SafeGuard Industrial", 8),
            ("SEED-OUT-007", "PPE-3001", "STOCK_OUT", -13, 70, 57, "Internal Usage", "SHIFT-A", None, 3),
            ("SEED-ADJ-001", "PPE-3001", "ADJUSTMENT", -2, 57, 55, "Damaged pair removed during audit", "AUDIT-01", None, 2),
            ("SEED-IN-006", "OFF-4001", "STOCK_IN", 36, 0, 36, "Office Intake", "GRN-INIT-06", "Metro Office Supply", 7),
            ("SEED-OUT-008", "OFF-4001", "STOCK_OUT", -6, 36, 30, "Internal Usage", "OPS-44", None, 2),
            ("SEED-IN-007", "OFF-4002", "STOCK_IN", 6, 0, 6, "Toner Intake", "GRN-INIT-07", "Metro Office Supply", 6),
            ("SEED-OUT-009", "OFF-4002", "STOCK_OUT", -3, 6, 3, "Internal Usage", "PRINT-09", None, 1),
        ]

        for ref, sku, tx_type, delta, prev_q, upd_q, reason, ref_doc, sup_name, days_back in seed_txs:
            tx.insert(
                """
                INSERT INTO stock_transactions (
                    reference_no, product_id, transaction_type, quantity_change,
                    previous_quantity, updated_quantity, reason, reference_doc,
                    supplier_id, actor_id, actor_name, transaction_date, notes, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'Alex Morgan (Operations Admin)', ?, ?, ?)
                """,
                (
                    ref, prod_ids[sku], tx_type, delta, prev_q, upd_q, reason, ref_doc,
                    sup_ids[sup_name] if sup_name else None, _days_ago(days_back),
                    "Seeded operational baseline record", now
                ),
            )

        po1_id = tx.insert(
            """
            INSERT INTO purchase_orders (
                po_number, supplier_id, status, order_date, expected_delivery_date,
                total_amount, notes, created_by, approved_by, created_at, updated_at
            )
            VALUES (?, ?, 'Completed', ?, ?, ?, ?, 1, 2, ?, ?)
            """,
            (
                "PO-20261120-A101", sup_ids["Metro Office Supply"], _days_ago(10), _days_ago(7),
                648.00, "Initial office paper replenishment", now, now
            ),
        )
        tx.insert(
            """
            INSERT INTO purchase_order_items (
                purchase_order_id, product_id, ordered_quantity, received_quantity, unit_cost, line_total
            )
            VALUES (?, ?, 36, 36, 18.00, 648.00)
            """,
            (po1_id, prod_ids["OFF-4001"]),
        )
        tx.insert(
            """
            INSERT INTO purchase_receipts (
                receipt_reference, purchase_order_id, received_by, received_by_name,
                received_at, total_units_received, notes, created_at
            )
            VALUES ('GRN-PO-20261120-A101', ?, 2, 'Priya Patel (Inventory Manager)', ?, 36, 'Full delivery verified', ?)
            """,
            (po1_id, now, now),
        )

        po2_id = tx.insert(
            """
            INSERT INTO purchase_orders (
                po_number, supplier_id, status, order_date, expected_delivery_date,
                total_amount, notes, created_by, approved_by, created_at, updated_at
            )
            VALUES (?, ?, 'Approved', ?, ?, ?, ?, 2, 1, ?, ?)
            """,
            (
                "PO-20261128-B204", sup_ids["PackRight Logistics Ltd"], _days_ago(2), _days_ago(-1),
                336.00, "Urgent pallet stretch wrap restock", now, now
            ),
        )
        tx.insert(
            """
            INSERT INTO purchase_order_items (
                purchase_order_id, product_id, ordered_quantity, received_quantity, unit_cost, line_total
            )
            VALUES (?, ?, 30, 0, 11.20, 336.00)
            """,
            (po2_id, prod_ids["PACK-2003"]),
        )

        po3_id = tx.insert(
            """
            INSERT INTO purchase_orders (
                po_number, supplier_id, status, order_date, expected_delivery_date,
                total_amount, notes, created_by, created_at, updated_at
            )
            VALUES (?, ?, 'Pending', ?, ?, ?, ?, 3, ?, ?)
            """,
            (
                "PO-20261129-C309", sup_ids["Apex Tech Distribution"], _days_ago(1), _days_ago(-3),
                1250.00, "Pending approval for dispatch workstation monitors", now, now
            ),
        )
        tx.insert(
            """
            INSERT INTO purchase_order_items (
                purchase_order_id, product_id, ordered_quantity, received_quantity, unit_cost, line_total
            )
            VALUES (?, ?, 10, 0, 125.00, 1250.00)
            """,
            (po3_id, prod_ids["ELEC-1002"]),
        )

        for pid in prod_ids.values():
            evaluate_product_alert(tx, pid)

    return True
