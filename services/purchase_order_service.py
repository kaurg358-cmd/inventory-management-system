"""Purchase Order lifecycle and atomic stock receiving service (Module 10)."""

from __future__ import annotations

import secrets
from datetime import datetime, timezone
from typing import Any

from database.db import UniqueConstraintError, db
from models.entities import (
    VALID_PO_STATUSES,
    ValidationError,
    optional_str,
    parse_non_negative_float,
    parse_positive_int,
)
from services.inventory_service import apply_stock_movement

def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

def _today_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")

def _generate_po_number() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    return f"PO-{stamp}-{secrets.token_hex(2).upper()}"

def _generate_receipt_ref(po_number: str) -> str:
    return f"GRN-{po_number}-{secrets.token_hex(3).upper()}"

def list_purchase_orders(
    status: str | None = None,
    supplier_id: int | None = None,
    search: str | None = None,
) -> list[dict[str, Any]]:
    clauses = ["1=1"]
    params: list[Any] = []

    if status and status in VALID_PO_STATUSES:
        clauses.append("po.status = ?")
        params.append(status)
    if supplier_id:
        clauses.append("po.supplier_id = ?")
        params.append(supplier_id)
    if search and search.strip():
        like = f"%{search.strip().lower()}%"
        clauses.append("(lower(po.po_number) LIKE ? OR lower(s.name) LIKE ? OR lower(po.notes) LIKE ?)")
        params.extend([like, like, like])

    where_sql = " AND ".join(clauses)
    return db.fetchall(
        f"""
        SELECT po.*,
               s.name AS supplier_name,
               s.lead_time_days AS supplier_lead_time,
               COUNT(poi.id) AS line_count,
               COALESCE(SUM(poi.ordered_quantity), 0) AS total_ordered_units,
               COALESCE(SUM(poi.received_quantity), 0) AS total_received_units
        FROM purchase_orders po
        JOIN suppliers s ON s.id = po.supplier_id
        LEFT JOIN purchase_order_items poi ON poi.purchase_order_id = po.id
        WHERE {where_sql}
        GROUP BY po.id, s.name, s.lead_time_days
        ORDER BY po.order_date DESC, po.id DESC
        """,
        params,
    )

def get_purchase_order_detail(po_id: int) -> dict[str, Any] | None:
    po = db.fetchone(
        """
        SELECT po.*, s.name AS supplier_name, s.contact_person, s.email AS supplier_email,
               s.phone AS supplier_phone, s.lead_time_days AS supplier_lead_time,
               u1.full_name AS created_by_name, u2.full_name AS approved_by_name
        FROM purchase_orders po
        JOIN suppliers s ON s.id = po.supplier_id
        LEFT JOIN users u1 ON u1.id = po.created_by
        LEFT JOIN users u2 ON u2.id = po.approved_by
        WHERE po.id = ?
        """,
        (po_id,),
    )
    if not po:
        return None
    po["items"] = db.fetchall(
        """
        SELECT poi.*, p.sku, p.name AS product_name, p.unit_of_measure,
               (poi.ordered_quantity - poi.received_quantity) AS remaining_quantity
        FROM purchase_order_items poi
        JOIN products p ON p.id = poi.product_id
        WHERE poi.purchase_order_id = ?
        ORDER BY poi.id ASC
        """,
        (po_id,),
    )
    po["receipts"] = db.fetchall(
        """
        SELECT * FROM purchase_receipts
        WHERE purchase_order_id = ?
        ORDER BY received_at DESC, id DESC
        """,
        (po_id,),
    )
    return po

def create_purchase_order(data: dict[str, Any], actor: dict[str, Any] | None = None) -> dict[str, Any]:
    supplier_id = parse_positive_int(data.get("supplier_id"), "Supplier")
    supplier = db.fetchone("SELECT id, name, status FROM suppliers WHERE id = ?", (supplier_id,))
    if not supplier:
        raise ValidationError("Selected supplier does not exist.")
    if supplier["status"] != "active":
        raise ValidationError(f"Supplier '{supplier['name']}' is inactive and cannot receive new orders.")

    raw_items = data.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        raise ValidationError("At least one purchase order line item is required.")

    order_date = optional_str(data.get("order_date"), 20) or _today_str()
    expected_date = optional_str(data.get("expected_delivery_date"), 20) or None
    notes = optional_str(data.get("notes"), 500)
    po_number = optional_str(data.get("po_number"), 64).upper() or _generate_po_number()

    validated_items: list[dict[str, Any]] = []
    seen_products: set[int] = set()
    grand_total = 0.0

    for idx, entry in enumerate(raw_items, start=1):
        if not isinstance(entry, dict):
            raise ValidationError(f"Line item {idx} is malformed.")
        pid = parse_positive_int(entry.get("product_id"), f"Line {idx} product")
        if pid in seen_products:
            raise ValidationError("Duplicate product detected in purchase order lines. Combine quantities on one line.")
        seen_products.add(pid)

        product = db.fetchone("SELECT id, sku, name, purchase_cost, is_active FROM products WHERE id = ?", (pid,))
        if not product or not product["is_active"]:
            raise ValidationError(f"Product ID {pid} is unavailable or inactive.")

        qty = parse_positive_int(entry.get("ordered_quantity"), f"Quantity for {product['name']}")
        unit_cost_raw = entry.get("unit_cost")
        unit_cost = (
            float(product["purchase_cost"])
            if unit_cost_raw is None or str(unit_cost_raw).strip() == ""
            else parse_non_negative_float(unit_cost_raw, f"Unit cost for {product['name']}")
        )
        line_total = round(qty * unit_cost, 2)
        grand_total += line_total
        validated_items.append(
            {
                "product_id": pid,
                "ordered_quantity": qty,
                "unit_cost": unit_cost,
                "line_total": line_total,
            }
        )

    now = _utc_now()
    actor_id = actor["id"] if actor else None

    try:
        with db.transaction() as tx:
            po_id = tx.insert(
                """
                INSERT INTO purchase_orders (
                    po_number, supplier_id, status, order_date, expected_delivery_date,
                    total_amount, notes, created_by, created_at, updated_at
                )
                VALUES (?, ?, 'Pending', ?, ?, ?, ?, ?, ?, ?)
                """,
                (po_number, supplier_id, order_date, expected_date, round(grand_total, 2), notes, actor_id, now, now),
            )
            for item in validated_items:
                tx.insert(
                    """
                    INSERT INTO purchase_order_items (
                        purchase_order_id, product_id, ordered_quantity, received_quantity, unit_cost, line_total
                    )
                    VALUES (?, ?, ?, 0, ?, ?)
                    """,
                    (po_id, item["product_id"], item["ordered_quantity"], item["unit_cost"], item["line_total"]),
                )
    except UniqueConstraintError as exc:
        raise ValidationError(f"Purchase order reference '{po_number}' already exists.") from exc

    return get_purchase_order_detail(po_id)

def approve_purchase_order(po_id: int, actor: dict[str, Any] | None = None) -> dict[str, Any]:
    po = db.fetchone("SELECT id, status FROM purchase_orders WHERE id = ?", (po_id,))
    if not po:
        raise ValidationError("Purchase order not found.")
    if po["status"] != "Pending":
        raise ValidationError(f"Only Pending purchase orders can be approved (current status: {po['status']}).")

    now = _utc_now()
    actor_id = actor["id"] if actor else None
    db.execute(
        "UPDATE purchase_orders SET status = 'Approved', approved_by = ?, updated_at = ? WHERE id = ?",
        (actor_id, now, po_id),
    )
    return get_purchase_order_detail(po_id)

def cancel_purchase_order(po_id: int) -> dict[str, Any]:
    po = db.fetchone("SELECT id, status FROM purchase_orders WHERE id = ?", (po_id,))
    if not po:
        raise ValidationError("Purchase order not found.")
    if po["status"] in ("Partially Received", "Completed", "Cancelled"):
        raise ValidationError(f"Purchase order with status '{po['status']}' cannot be cancelled.")
    db.execute(
        "UPDATE purchase_orders SET status = 'Cancelled', updated_at = ? WHERE id = ?",
        (_utc_now(), po_id),
    )
    return get_purchase_order_detail(po_id)

def receive_purchase_order(
    po_id: int,
    data: dict[str, Any],
    actor: dict[str, Any] | None = None,
) -> dict[str, Any]:
    raw_items = data.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        raise ValidationError("Specify at least one line item quantity to receive.")

    receipt_date = optional_str(data.get("receipt_date"), 20) or _today_str()
    notes = optional_str(data.get("notes"), 500)
    custom_ref = optional_str(data.get("receipt_reference"), 80).upper()

    with db.transaction() as tx:
        po = tx.fetchone("SELECT * FROM purchase_orders WHERE id = ?", (po_id,))
        if not po:
            raise ValidationError("Purchase order not found.")
        if po["status"] not in ("Approved", "Partially Received"):
            raise ValidationError(
                f"Purchase order {po['po_number']} cannot receive stock while in '{po['status']}' status. "
                "Approve the purchase order first."
            )

        receipt_ref = custom_ref or _generate_receipt_ref(po["po_number"])
        existing_receipt = tx.fetchone(
            "SELECT id FROM purchase_receipts WHERE receipt_reference = ?", (receipt_ref,)
        )
        if existing_receipt:
            raise ValidationError(
                f"Duplicate stock receipt blocked: reference '{receipt_ref}' has already been recorded."
            )

        po_items = tx.fetchall(
            """
            SELECT poi.*, p.sku, p.name AS product_name
            FROM purchase_order_items poi
            JOIN products p ON p.id = poi.product_id
            WHERE poi.purchase_order_id = ?
            """,
            (po_id,),
        )
        items_by_id = {int(i["id"]): i for i in po_items}

        seen_item_ids: set[int] = set()
        receive_plan: list[tuple[dict[str, Any], int]] = []
        total_units_received = 0

        for entry in raw_items:
            if not isinstance(entry, dict):
                raise ValidationError("Malformed receipt line entry.")
            item_id = parse_positive_int(entry.get("item_id"), "Purchase order line ID")
            if item_id in seen_item_ids:
                raise ValidationError("Duplicate line item in receipt submission.")
            seen_item_ids.add(item_id)

            line = items_by_id.get(item_id)
            if not line:
                raise ValidationError(f"Line item {item_id} does not belong to PO {po['po_number']}.")

            qty = int(entry.get("quantity") or 0)
            if qty <= 0:
                continue

            remaining = int(line["ordered_quantity"]) - int(line["received_quantity"])
            if qty > remaining:
                raise ValidationError(
                    f"Cannot receive {qty} units of {line['product_name']}: only {remaining} unit(s) remaining on PO."
                )
            receive_plan.append((line, qty))
            total_units_received += qty

        if not receive_plan or total_units_received <= 0:
            raise ValidationError("Enter a positive received quantity for at least one line item.")

        now = _utc_now()
        actor_id = actor["id"] if actor else None
        actor_name = actor["full_name"] if actor else "System"

        tx.insert(
            """
            INSERT INTO purchase_receipts (
                receipt_reference, purchase_order_id, received_by, received_by_name,
                received_at, total_units_received, notes, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (receipt_ref, po_id, actor_id, actor_name, now, total_units_received, notes, now),
        )

        for line, qty in receive_plan:
            new_received = int(line["received_quantity"]) + qty
            tx.execute(
                "UPDATE purchase_order_items SET received_quantity = ? WHERE id = ?",
                (new_received, line["id"]),
            )
            apply_stock_movement(
                tx,
                product_id=int(line["product_id"]),
                transaction_type="PURCHASE_RECEIPT",
                quantity_change=qty,
                reason=f"PO Receipt ({po['po_number']})",
                reference_doc=po["po_number"],
                supplier_id=int(po["supplier_id"]),
                actor=actor,
                transaction_date=receipt_date,
                notes=notes or f"Receipt {receipt_ref}",
                reference_no=f"{receipt_ref}-P{line['product_id']}",
            )

        updated_lines = tx.fetchall(
            "SELECT ordered_quantity, received_quantity FROM purchase_order_items WHERE purchase_order_id = ?",
            (po_id,),
        )
        all_complete = all(int(r["received_quantity"]) >= int(r["ordered_quantity"]) for r in updated_lines)
        new_status = "Completed" if all_complete else "Partially Received"

        tx.execute(
            "UPDATE purchase_orders SET status = ?, updated_at = ? WHERE id = ?",
            (new_status, now, po_id),
        )
        if all_complete:
            tx.execute(
                "UPDATE replenishment_records SET status = 'Resolved' WHERE linked_po_id = ?",
                (po_id,),
            )

    return {
        "receipt_reference": receipt_ref,
        "purchase_order": get_purchase_order_detail(po_id),
    }
