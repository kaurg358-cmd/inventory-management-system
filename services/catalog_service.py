"""Product, Category, and Supplier domain services (Modules 2, 3, and 4)."""

from __future__ import annotations

import secrets
from datetime import datetime, timezone
from typing import Any

from database.db import UniqueConstraintError, db
from models.entities import (
    VALID_SUPPLIER_STATUSES,
    ValidationError,
    optional_str,
    parse_non_negative_float,
    parse_non_negative_int,
    require_non_empty,
    validate_email,
)
from services.alert_service import evaluate_product_alert

def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

def _today_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")

def _gen_ref(prefix: str) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    return f"{prefix}-{stamp}-{secrets.token_hex(3).upper()}"

def list_categories(search: str | None = None) -> list[dict[str, Any]]:
    params: list[Any] = []
    where = ""
    if search and search.strip():
        like = f"%{search.strip().lower()}%"
        where = "WHERE lower(c.name) LIKE ? OR lower(c.description) LIKE ?"
        params.extend([like, like])

    return db.fetchall(
        f"""
        SELECT c.*,
               COUNT(p.id) AS product_count,
               COALESCE(SUM(i.current_quantity), 0) AS total_units,
               COALESCE(ROUND(SUM(i.current_quantity * p.purchase_cost), 2), 0) AS total_valuation
        FROM categories c
        LEFT JOIN products p ON p.category_id = c.id AND p.is_active = 1
        LEFT JOIN inventory i ON i.product_id = p.id
        {where}
        GROUP BY c.id
        ORDER BY c.name ASC
        """,
        params,
    )

def get_category_detail(category_id: int) -> dict[str, Any] | None:
    cat = db.fetchone("SELECT * FROM categories WHERE id = ?", (category_id,))
    if not cat:
        return None
    products = db.fetchall(
        """
        SELECT p.*, s.name AS supplier_name,
               COALESCE(i.current_quantity, 0) AS current_quantity,
               COALESCE(i.available_quantity, 0) AS available_quantity
        FROM products p
        JOIN suppliers s ON s.id = p.supplier_id
        LEFT JOIN inventory i ON i.product_id = p.id
        WHERE p.category_id = ?
        ORDER BY p.name ASC
        """,
        (category_id,),
    )
    cat["products"] = products
    return cat

def create_category(data: dict[str, Any]) -> dict[str, Any]:
    name = require_non_empty(data.get("name"), "Category name", 100)
    description = optional_str(data.get("description"), 500)
    now = _utc_now()
    try:
        cat_id = db.insert(
            "INSERT INTO categories (name, description, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (name, description, now, now),
        )
    except UniqueConstraintError as exc:
        raise ValidationError(f"Category '{name}' already exists.") from exc
    return db.fetchone("SELECT * FROM categories WHERE id = ?", (cat_id,))

def update_category(category_id: int, data: dict[str, Any]) -> dict[str, Any]:
    existing = db.fetchone("SELECT * FROM categories WHERE id = ?", (category_id,))
    if not existing:
        raise ValidationError("Category not found.")
    name = require_non_empty(data.get("name"), "Category name", 100)
    description = optional_str(data.get("description"), 500)
    now = _utc_now()
    try:
        db.execute(
            "UPDATE categories SET name = ?, description = ?, updated_at = ? WHERE id = ?",
            (name, description, now, category_id),
        )
    except UniqueConstraintError as exc:
        raise ValidationError(f"Category '{name}' already exists.") from exc
    return db.fetchone("SELECT * FROM categories WHERE id = ?", (category_id,))

def delete_category(category_id: int, reassign_to_id: int | None = None) -> dict[str, Any]:
    existing = db.fetchone("SELECT * FROM categories WHERE id = ?", (category_id,))
    if not existing:
        raise ValidationError("Category not found.")

    linked = db.fetchone("SELECT COUNT(*) AS cnt FROM products WHERE category_id = ?", (category_id,))
    linked_count = int(linked["cnt"]) if linked else 0

    if linked_count > 0:
        if not reassign_to_id:
            raise ValidationError(
                f"Cannot delete category '{existing['name']}' because {linked_count} product(s) "
                "depend on it. Reassign those products to another category first."
            )
        if int(reassign_to_id) == int(category_id):
            raise ValidationError("Reassignment target category must be different.")
        target = db.fetchone("SELECT id, name FROM categories WHERE id = ?", (reassign_to_id,))
        if not target:
            raise ValidationError("Target reassignment category not found.")

        with db.transaction() as tx:
            tx.execute(
                "UPDATE products SET category_id = ?, updated_at = ? WHERE category_id = ?",
                (reassign_to_id, _utc_now(), category_id),
            )
            tx.execute("DELETE FROM categories WHERE id = ?", (category_id,))
        return {"deleted_id": category_id, "reassigned_count": linked_count, "reassigned_to": target["name"]}

    db.execute("DELETE FROM categories WHERE id = ?", (category_id,))
    return {"deleted_id": category_id, "reassigned_count": 0}

def list_suppliers(search: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
    clauses = ["1=1"]
    params: list[Any] = []
    if status and status in VALID_SUPPLIER_STATUSES:
        clauses.append("s.status = ?")
        params.append(status)
    if search and search.strip():
        like = f"%{search.strip().lower()}%"
        clauses.append(
            "(lower(s.name) LIKE ? OR lower(s.contact_person) LIKE ? OR lower(s.email) LIKE ?)"
        )
        params.extend([like, like, like])

    where_sql = " AND ".join(clauses)
    return db.fetchall(
        f"""
        SELECT s.*,
               COUNT(DISTINCT p.id) AS products_supplied,
               COUNT(DISTINCT po.id) AS total_orders,
               COALESCE(ROUND(SUM(CASE WHEN po.status != 'Cancelled' THEN po.total_amount ELSE 0 END), 2), 0) AS total_spend
        FROM suppliers s
        LEFT JOIN products p ON p.supplier_id = s.id AND p.is_active = 1
        LEFT JOIN purchase_orders po ON po.supplier_id = s.id
        WHERE {where_sql}
        GROUP BY s.id
        ORDER BY s.name ASC
        """,
        params,
    )

def get_supplier_detail(supplier_id: int) -> dict[str, Any] | None:
    supplier = db.fetchone("SELECT * FROM suppliers WHERE id = ?", (supplier_id,))
    if not supplier:
        return None
    supplier["products"] = db.fetchall(
        """
        SELECT p.id, p.sku, p.name, p.purchase_cost, p.lead_time_days,
               c.name AS category_name, COALESCE(i.available_quantity, 0) AS available_quantity
        FROM products p
        JOIN categories c ON c.id = p.category_id
        LEFT JOIN inventory i ON i.product_id = p.id
        WHERE p.supplier_id = ?
        ORDER BY p.name ASC
        """,
        (supplier_id,),
    )
    supplier["purchase_orders"] = db.fetchall(
        """
        SELECT po.id, po.po_number, po.status, po.order_date, po.expected_delivery_date, po.total_amount
        FROM purchase_orders po
        WHERE po.supplier_id = ?
        ORDER BY po.order_date DESC, po.id DESC
        """,
        (supplier_id,),
    )
    return supplier

def create_supplier(data: dict[str, Any]) -> dict[str, Any]:
    name = require_non_empty(data.get("name"), "Supplier name", 140)
    contact_person = optional_str(data.get("contact_person"), 120)
    email = validate_email(data.get("email"), required=False)
    phone = optional_str(data.get("phone"), 50)
    address = optional_str(data.get("address"), 300)
    lead_time_days = parse_non_negative_int(data.get("lead_time_days"), "Supplier lead time", default=3)
    status = str(data.get("status") or "active").strip().lower()
    if status not in VALID_SUPPLIER_STATUSES:
        raise ValidationError("Supplier status must be 'active' or 'inactive'.")

    now = _utc_now()
    try:
        sup_id = db.insert(
            """
            INSERT INTO suppliers (
                name, contact_person, email, phone, address, lead_time_days, status, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (name, contact_person, email, phone, address, lead_time_days, status, now, now),
        )
    except UniqueConstraintError as exc:
        raise ValidationError(f"Supplier '{name}' already exists.") from exc
    return db.fetchone("SELECT * FROM suppliers WHERE id = ?", (sup_id,))

def update_supplier(supplier_id: int, data: dict[str, Any]) -> dict[str, Any]:
    existing = db.fetchone("SELECT * FROM suppliers WHERE id = ?", (supplier_id,))
    if not existing:
        raise ValidationError("Supplier not found.")
    name = require_non_empty(data.get("name"), "Supplier name", 140)
    contact_person = optional_str(data.get("contact_person"), 120)
    email = validate_email(data.get("email"), required=False)
    phone = optional_str(data.get("phone"), 50)
    address = optional_str(data.get("address"), 300)
    lead_time_days = parse_non_negative_int(data.get("lead_time_days"), "Supplier lead time", default=3)
    status = str(data.get("status") or "active").strip().lower()
    if status not in VALID_SUPPLIER_STATUSES:
        raise ValidationError("Supplier status must be 'active' or 'inactive'.")

    now = _utc_now()
    try:
        db.execute(
            """
            UPDATE suppliers
            SET name = ?, contact_person = ?, email = ?, phone = ?, address = ?,
                lead_time_days = ?, status = ?, updated_at = ?
            WHERE id = ?
            """,
            (name, contact_person, email, phone, address, lead_time_days, status, now, supplier_id),
        )
    except UniqueConstraintError as exc:
        raise ValidationError(f"Supplier '{name}' already exists.") from exc
    return db.fetchone("SELECT * FROM suppliers WHERE id = ?", (supplier_id,))

def _stock_status_label(avail: int, min_level: int, rop: int) -> str:
    if avail <= 0:
        return "Out of Stock"
    if avail <= min_level:
        return "Low Stock"
    if avail <= rop:
        return "Reorder Required"
    return "Healthy"

def list_products(
    search: str | None = None,
    category_id: int | None = None,
    supplier_id: int | None = None,
    stock_status: str | None = None,
    include_inactive: bool = False,
) -> list[dict[str, Any]]:
    clauses = ["1=1"]
    params: list[Any] = []

    if not include_inactive:
        clauses.append("p.is_active = 1")
    if category_id:
        clauses.append("p.category_id = ?")
        params.append(category_id)
    if supplier_id:
        clauses.append("p.supplier_id = ?")
        params.append(supplier_id)
    if search and search.strip():
        like = f"%{search.strip().lower()}%"
        clauses.append(
            "(lower(p.sku) LIKE ? OR lower(p.name) LIKE ? OR lower(c.name) LIKE ? OR lower(s.name) LIKE ?)"
        )
        params.extend([like, like, like, like])

    where_sql = " AND ".join(clauses)
    rows = db.fetchall(
        f"""
        SELECT p.*,
               c.name AS category_name,
               s.name AS supplier_name,
               s.lead_time_days AS supplier_default_lead_time,
               COALESCE(i.current_quantity, 0) AS current_quantity,
               COALESCE(i.reserved_quantity, 0) AS reserved_quantity,
               COALESCE(i.available_quantity, 0) AS available_quantity
        FROM products p
        JOIN categories c ON c.id = p.category_id
        JOIN suppliers s ON s.id = p.supplier_id
        LEFT JOIN inventory i ON i.product_id = p.id
        WHERE {where_sql}
        ORDER BY p.name ASC
        """,
        params,
    )

    result: list[dict[str, Any]] = []
    for r in rows:
        avail = int(r["available_quantity"])
        min_lvl = int(r["minimum_stock_level"])
        rop = int(r["reorder_point"])
        status = _stock_status_label(avail, min_lvl, rop)
        r["stock_status"] = status
        r["stock_valuation"] = round(int(r["current_quantity"]) * float(r["purchase_cost"]), 2)
        if stock_status and stock_status.lower() != status.lower():
            continue
        result.append(r)
    return result

def get_product_detail(product_id: int) -> dict[str, Any] | None:
    row = db.fetchone(
        """
        SELECT p.*,
               c.name AS category_name,
               s.name AS supplier_name,
               s.email AS supplier_email,
               s.phone AS supplier_phone,
               COALESCE(i.current_quantity, 0) AS current_quantity,
               COALESCE(i.reserved_quantity, 0) AS reserved_quantity,
               COALESCE(i.available_quantity, 0) AS available_quantity,
               i.last_counted_at
        FROM products p
        JOIN categories c ON c.id = p.category_id
        JOIN suppliers s ON s.id = p.supplier_id
        LEFT JOIN inventory i ON i.product_id = p.id
        WHERE p.id = ?
        """,
        (product_id,),
    )
    if not row:
        return None
    row["stock_status"] = _stock_status_label(
        int(row["available_quantity"]), int(row["minimum_stock_level"]), int(row["reorder_point"])
    )
    row["stock_valuation"] = round(int(row["current_quantity"]) * float(row["purchase_cost"]), 2)
    row["recent_transactions"] = db.fetchall(
        """
        SELECT * FROM stock_transactions
        WHERE product_id = ?
        ORDER BY transaction_date DESC, id DESC
        LIMIT 15
        """,
        (product_id,),
    )
    row["alert_history"] = db.fetchall(
        """
        SELECT * FROM alerts
        WHERE product_id = ?
        ORDER BY triggered_at DESC, id DESC
        LIMIT 15
        """,
        (product_id,),
    )
    return row

def create_product(data: dict[str, Any], actor: dict[str, Any] | None = None) -> dict[str, Any]:
    sku = require_non_empty(data.get("sku"), "Product SKU", 64).upper()
    name = require_non_empty(data.get("name"), "Product name", 160)
    description = optional_str(data.get("description"), 600)
    category_id = parse_non_negative_int(data.get("category_id"), "Category")
    supplier_id = parse_non_negative_int(data.get("supplier_id"), "Supplier")
    if category_id <= 0 or supplier_id <= 0:
        raise ValidationError("Valid category and supplier are required.")

    unit_of_measure = optional_str(data.get("unit_of_measure") or "units", 32) or "units"
    purchase_cost = parse_non_negative_float(data.get("purchase_cost"), "Purchase cost")
    selling_price = parse_non_negative_float(data.get("selling_price"), "Selling price")
    current_quantity = parse_non_negative_int(data.get("current_quantity"), "Opening stock", default=0)
    minimum_stock_level = parse_non_negative_int(data.get("minimum_stock_level"), "Minimum stock level", default=5)
    safety_stock = parse_non_negative_int(data.get("safety_stock"), "Safety stock", default=5)
    average_daily_demand = parse_non_negative_float(
        data.get("average_daily_demand"), "Average daily demand", default=1.0
    )

    cat = db.fetchone("SELECT id FROM categories WHERE id = ?", (category_id,))
    if not cat:
        raise ValidationError("Selected category does not exist.")
    sup = db.fetchone("SELECT id, lead_time_days FROM suppliers WHERE id = ?", (supplier_id,))
    if not sup:
        raise ValidationError("Selected supplier does not exist.")

    lead_time_days = parse_non_negative_int(
        data.get("lead_time_days"), "Supplier lead time", default=int(sup["lead_time_days"])
    )
    computed_rop = round((average_daily_demand * lead_time_days) + safety_stock)
    rop_raw = data.get("reorder_point")
    reorder_point = (
        computed_rop
        if rop_raw is None or str(rop_raw).strip() == ""
        else parse_non_negative_int(rop_raw, "Reorder point")
    )
    target_stock_level = parse_non_negative_int(
        data.get("target_stock_level"), "Target stock level", default=max(reorder_point * 2, 20)
    )

    now = _utc_now()
    actor_id = actor["id"] if actor else None
    actor_name = actor["full_name"] if actor else "System"

    try:
        with db.transaction() as tx:
            product_id = tx.insert(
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
                    sku,
                    name,
                    description,
                    category_id,
                    supplier_id,
                    unit_of_measure,
                    purchase_cost,
                    selling_price,
                    minimum_stock_level,
                    safety_stock,
                    reorder_point,
                    target_stock_level,
                    average_daily_demand,
                    lead_time_days,
                    now,
                    now,
                ),
            )
            tx.insert(
                """
                INSERT INTO inventory (product_id, current_quantity, reserved_quantity, available_quantity, updated_at)
                VALUES (?, ?, 0, ?, ?)
                """,
                (product_id, current_quantity, current_quantity, now),
            )
            if current_quantity > 0:
                tx.insert(
                    """
                    INSERT INTO stock_transactions (
                        reference_no, product_id, transaction_type, quantity_change,
                        previous_quantity, updated_quantity, reason, reference_doc,
                        supplier_id, actor_id, actor_name, transaction_date, notes, created_at
                    )
                    VALUES (?, ?, 'STOCK_IN', ?, 0, ?, 'Opening Stock', 'OPENING-BALANCE', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        _gen_ref("OPEN"),
                        product_id,
                        current_quantity,
                        current_quantity,
                        supplier_id,
                        actor_id,
                        actor_name,
                        _today_str(),
                        f"Opening inventory recorded on product creation ({sku}).",
                        now,
                    ),
                )
            evaluate_product_alert(tx, product_id)
    except UniqueConstraintError as exc:
        raise ValidationError(f"A product with SKU '{sku}' already exists.") from exc

    return get_product_detail(product_id)

def update_product(product_id: int, data: dict[str, Any]) -> dict[str, Any]:
    existing = db.fetchone("SELECT * FROM products WHERE id = ?", (product_id,))
    if not existing:
        raise ValidationError("Product not found.")

    sku = require_non_empty(data.get("sku") or existing["sku"], "Product SKU", 64).upper()
    name = require_non_empty(data.get("name") or existing["name"], "Product name", 160)
    description = optional_str(
        data.get("description") if "description" in data else existing["description"], 600
    )
    category_id = parse_non_negative_int(
        data.get("category_id") if "category_id" in data else existing["category_id"], "Category"
    )
    supplier_id = parse_non_negative_int(
        data.get("supplier_id") if "supplier_id" in data else existing["supplier_id"], "Supplier"
    )
    if not db.fetchone("SELECT id FROM categories WHERE id = ?", (category_id,)):
        raise ValidationError("Selected category does not exist.")
    if not db.fetchone("SELECT id FROM suppliers WHERE id = ?", (supplier_id,)):
        raise ValidationError("Selected supplier does not exist.")

    unit_of_measure = optional_str(data.get("unit_of_measure") or existing["unit_of_measure"], 32) or "units"
    purchase_cost = parse_non_negative_float(
        data.get("purchase_cost") if "purchase_cost" in data else existing["purchase_cost"], "Purchase cost"
    )
    selling_price = parse_non_negative_float(
        data.get("selling_price") if "selling_price" in data else existing["selling_price"], "Selling price"
    )
    minimum_stock_level = parse_non_negative_int(
        data.get("minimum_stock_level") if "minimum_stock_level" in data else existing["minimum_stock_level"],
        "Minimum stock level",
    )
    safety_stock = parse_non_negative_int(
        data.get("safety_stock") if "safety_stock" in data else existing["safety_stock"], "Safety stock"
    )
    average_daily_demand = parse_non_negative_float(
        data.get("average_daily_demand") if "average_daily_demand" in data else existing["average_daily_demand"],
        "Average daily demand",
    )
    lead_time_days = parse_non_negative_int(
        data.get("lead_time_days") if "lead_time_days" in data else existing["lead_time_days"],
        "Supplier lead time",
    )
    rop_raw = data.get("reorder_point") if "reorder_point" in data else existing["reorder_point"]
    if rop_raw is None or str(rop_raw).strip() == "":
        reorder_point = round((average_daily_demand * lead_time_days) + safety_stock)
    else:
        reorder_point = parse_non_negative_int(rop_raw, "Reorder point")

    target_stock_level = parse_non_negative_int(
        data.get("target_stock_level") if "target_stock_level" in data else existing["target_stock_level"],
        "Target stock level",
    )
    is_active = 1 if bool(data.get("is_active", existing["is_active"])) else 0

    now = _utc_now()
    try:
        with db.transaction() as tx:
            tx.execute(
                """
                UPDATE products
                SET sku = ?, name = ?, description = ?, category_id = ?, supplier_id = ?,
                    unit_of_measure = ?, purchase_cost = ?, selling_price = ?,
                    minimum_stock_level = ?, safety_stock = ?, reorder_point = ?,
                    target_stock_level = ?, average_daily_demand = ?, lead_time_days = ?,
                    is_active = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    sku,
                    name,
                    description,
                    category_id,
                    supplier_id,
                    unit_of_measure,
                    purchase_cost,
                    selling_price,
                    minimum_stock_level,
                    safety_stock,
                    reorder_point,
                    target_stock_level,
                    average_daily_demand,
                    lead_time_days,
                    is_active,
                    now,
                    product_id,
                ),
            )
            evaluate_product_alert(tx, product_id)
    except UniqueConstraintError as exc:
        raise ValidationError(f"A product with SKU '{sku}' already exists.") from exc

    return get_product_detail(product_id)

def delete_product(product_id: int) -> dict[str, Any]:
    existing = db.fetchone("SELECT id, sku, name FROM products WHERE id = ?", (product_id,))
    if not existing:
        raise ValidationError("Product not found.")

    tx_cnt = db.fetchone("SELECT COUNT(*) AS cnt FROM stock_transactions WHERE product_id = ?", (product_id,))
    po_cnt = db.fetchone("SELECT COUNT(*) AS cnt FROM purchase_order_items WHERE product_id = ?", (product_id,))
    has_tx = int(tx_cnt["cnt"]) if tx_cnt else 0
    has_po = int(po_cnt["cnt"]) if po_cnt else 0

    if has_tx > 0 or has_po > 0:
        raise ValidationError(
            f"Cannot delete '{existing['name']}' ({existing['sku']}) because it has {has_tx} stock "
            f"transaction(s) and {has_po} purchase order item(s) in audit history. Deactivate it instead."
        )

    with db.transaction() as tx:
        tx.execute("DELETE FROM alerts WHERE product_id = ?", (product_id,))
        tx.execute("DELETE FROM replenishment_records WHERE product_id = ?", (product_id,))
        tx.execute("DELETE FROM inventory WHERE product_id = ?", (product_id,))
        tx.execute("DELETE FROM products WHERE id = ?", (product_id,))
    return {"deleted_id": product_id, "sku": existing["sku"]}
