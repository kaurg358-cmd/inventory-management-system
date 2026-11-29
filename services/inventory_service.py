"""Inventory monitoring, Stock In, Stock Out, Adjustments, and Transaction History (Modules 5, 6, 7, 11)."""

from __future__ import annotations

import secrets
from datetime import datetime, timezone
from typing import Any

from database.db import db
from models.entities import (
    VALID_TRANSACTION_TYPES,
    ValidationError,
    optional_str,
    parse_non_negative_int,
    parse_positive_int,
    parse_signed_int,
    require_non_empty,
)
from services.alert_service import evaluate_product_alert

def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

def _today_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")

def _generate_tx_ref(prefix: str) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    return f"{prefix}-{stamp}-{secrets.token_hex(3).upper()}"

def apply_stock_movement(
    tx: Any,
    *,
    product_id: int,
    transaction_type: str,
    quantity_change: int,
    reason: str,
    reference_doc: str = "",
    supplier_id: int | None = None,
    actor: dict[str, Any] | None = None,
    transaction_date: str | None = None,
    notes: str = "",
    reference_no: str | None = None,
) -> dict[str, Any]:
    """Atomically mutate inventory and append an immutable stock_transactions record."""
    if transaction_type not in VALID_TRANSACTION_TYPES:
        raise ValidationError(f"Unsupported transaction type: {transaction_type}")

    product = tx.fetchone(
        """
        SELECT p.id, p.sku, p.name, p.is_active,
               i.current_quantity, i.reserved_quantity, i.available_quantity
        FROM products p
        JOIN inventory i ON i.product_id = p.id
        WHERE p.id = ?
        """,
        (product_id,),
    )
    if not product:
        raise ValidationError("Product inventory record not found.")

    prev_qty = int(product["current_quantity"])
    reserved_qty = int(product["reserved_quantity"])
    avail_qty = int(product["available_quantity"])

    if transaction_type == "STOCK_OUT" and abs(quantity_change) > avail_qty:
        raise ValidationError(
            f"Insufficient available stock for {product['name']} ({product['sku']}). "
            f"Available: {avail_qty}, requested: {abs(quantity_change)}."
        )

    new_qty = prev_qty + quantity_change
    new_avail = new_qty - reserved_qty
    if new_qty < 0 or new_avail < 0:
        raise ValidationError(
            f"Operation rejected: resulting stock cannot be negative "
            f"(current: {prev_qty}, reserved: {reserved_qty}, change: {quantity_change})."
        )

    now = _utc_now()
    tx_date = optional_str(transaction_date, 20) or _today_str()
    actor_id = actor["id"] if actor else None
    actor_name = actor["full_name"] if actor else "System"
    prefix_map = {
        "STOCK_IN": "IN",
        "STOCK_OUT": "OUT",
        "ADJUSTMENT": "ADJ",
        "PURCHASE_RECEIPT": "RCV",
    }
    ref_no = reference_no or _generate_tx_ref(prefix_map[transaction_type])

    tx.execute(
        """
        UPDATE inventory
        SET current_quantity = ?, available_quantity = ?, updated_at = ?
        WHERE product_id = ?
        """,
        (new_qty, new_avail, now, product_id),
    )

    tx_id = tx.insert(
        """
        INSERT INTO stock_transactions (
            reference_no, product_id, transaction_type, quantity_change,
            previous_quantity, updated_quantity, reason, reference_doc,
            supplier_id, actor_id, actor_name, transaction_date, notes, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            ref_no,
            product_id,
            transaction_type,
            quantity_change,
            prev_qty,
            new_qty,
            reason,
            reference_doc,
            supplier_id,
            actor_id,
            actor_name,
            tx_date,
            notes,
            now,
        ),
    )

    alert = evaluate_product_alert(tx, product_id)
    created_tx = tx.fetchone("SELECT * FROM stock_transactions WHERE id = ?", (tx_id,))
    return {
        "transaction": created_tx,
        "previous_quantity": prev_qty,
        "updated_quantity": new_qty,
        "available_quantity": new_avail,
        "alert": alert,
    }

def list_inventory(
    search: str | None = None,
    category_id: int | None = None,
    status_filter: str | None = None,
) -> list[dict[str, Any]]:
    clauses = ["p.is_active = 1"]
    params: list[Any] = []
    if category_id:
        clauses.append("p.category_id = ?")
        params.append(category_id)
    if search and search.strip():
        like = f"%{search.strip().lower()}%"
        clauses.append("(lower(p.sku) LIKE ? OR lower(p.name) LIKE ? OR lower(c.name) LIKE ?)")
        params.extend([like, like, like])

    where_sql = " AND ".join(clauses)
    rows = db.fetchall(
        f"""
        SELECT p.id AS product_id, p.sku, p.name, p.unit_of_measure,
               p.purchase_cost, p.selling_price, p.minimum_stock_level,
               p.safety_stock, p.reorder_point, p.target_stock_level,
               c.name AS category_name, s.name AS supplier_name,
               i.current_quantity, i.reserved_quantity, i.available_quantity,
               i.last_counted_at, i.updated_at
        FROM inventory i
        JOIN products p ON p.id = i.product_id
        JOIN categories c ON c.id = p.category_id
        JOIN suppliers s ON s.id = p.supplier_id
        WHERE {where_sql}
        ORDER BY p.name ASC
        """,
        params,
    )

    out: list[dict[str, Any]] = []
    for r in rows:
        avail = int(r["available_quantity"])
        curr = int(r["current_quantity"])
        min_lvl = int(r["minimum_stock_level"])
        rop = int(r["reorder_point"])
        if avail <= 0:
            st = "Out of Stock"
        elif avail <= min_lvl:
            st = "Low Stock"
        elif avail <= rop:
            st = "Reorder Required"
        else:
            st = "Healthy"

        r["stock_status"] = st
        r["cost_valuation"] = round(curr * float(r["purchase_cost"]), 2)
        r["retail_valuation"] = round(curr * float(r["selling_price"]), 2)

        if status_filter and status_filter.lower() != st.lower():
            continue
        out.append(r)
    return out

def record_stock_in(data: dict[str, Any], actor: dict[str, Any] | None = None) -> dict[str, Any]:
    product_id = parse_positive_int(data.get("product_id"), "Product")
    qty = parse_positive_int(data.get("quantity"), "Stock-in quantity")
    purchase_ref = optional_str(data.get("purchase_reference") or data.get("reference_doc"), 80)
    supplier_raw = data.get("supplier_id")
    supplier_id = parse_positive_int(supplier_raw, "Supplier") if supplier_raw else None
    receipt_date = optional_str(data.get("receipt_date") or data.get("transaction_date"), 20) or _today_str()
    notes = optional_str(data.get("notes"), 500)

    if supplier_id and not db.fetchone("SELECT id FROM suppliers WHERE id = ?", (supplier_id,)):
        raise ValidationError("Selected supplier does not exist.")

    with db.transaction() as tx:
        return apply_stock_movement(
            tx,
            product_id=product_id,
            transaction_type="STOCK_IN",
            quantity_change=qty,
            reason="Manual Stock In",
            reference_doc=purchase_ref,
            supplier_id=supplier_id,
            actor=actor,
            transaction_date=receipt_date,
            notes=notes,
        )

def record_stock_out(data: dict[str, Any], actor: dict[str, Any] | None = None) -> dict[str, Any]:
    product_id = parse_positive_int(data.get("product_id"), "Product")
    qty = parse_positive_int(data.get("quantity"), "Stock-out quantity")
    reason = require_non_empty(data.get("reason") or "Sale", "Stock-out reason", 120)
    reference_doc = optional_str(data.get("reference_doc"), 80)
    tx_date = optional_str(data.get("transaction_date"), 20) or _today_str()
    notes = optional_str(data.get("notes"), 500)

    with db.transaction() as tx:
        return apply_stock_movement(
            tx,
            product_id=product_id,
            transaction_type="STOCK_OUT",
            quantity_change=-qty,
            reason=reason,
            reference_doc=reference_doc,
            actor=actor,
            transaction_date=tx_date,
            notes=notes,
        )

def record_adjustment(data: dict[str, Any], actor: dict[str, Any] | None = None) -> dict[str, Any]:
    product_id = parse_positive_int(data.get("product_id"), "Product")
    reason = require_non_empty(data.get("reason"), "Adjustment reason", 200)
    notes = optional_str(data.get("notes"), 500)
    tx_date = optional_str(data.get("transaction_date"), 20) or _today_str()

    with db.transaction() as tx:
        inv = tx.fetchone(
            "SELECT current_quantity, reserved_quantity FROM inventory WHERE product_id = ?",
            (product_id,),
        )
        if not inv:
            raise ValidationError("Inventory record not found for selected product.")

        if data.get("reserved_quantity") is not None and str(data.get("reserved_quantity")).strip() != "":
            new_reserved = parse_non_negative_int(data.get("reserved_quantity"), "Reserved quantity")
        else:
            new_reserved = int(inv["reserved_quantity"])

        if data.get("new_quantity") is not None and str(data.get("new_quantity")).strip() != "":
            target_qty = parse_non_negative_int(data.get("new_quantity"), "Counted quantity")
            delta = target_qty - int(inv["current_quantity"])
            if delta == 0 and new_reserved == int(inv["reserved_quantity"]):
                raise ValidationError("No quantity or reservation change detected.")
        else:
            delta = parse_signed_int(data.get("quantity_change"), "Quantity change")

        if new_reserved != int(inv["reserved_quantity"]):
            resulting_qty = int(inv["current_quantity"]) + delta
            if new_reserved > resulting_qty:
                raise ValidationError("Reserved quantity cannot exceed current stock quantity.")
            tx.execute(
                "UPDATE inventory SET reserved_quantity = ?, available_quantity = ?, updated_at = ? WHERE product_id = ?",
                (new_reserved, resulting_qty - new_reserved, _utc_now(), product_id),
            )
            if delta == 0:
                tx.insert(
                    """
                    INSERT INTO stock_transactions (
                        reference_no, product_id, transaction_type, quantity_change,
                        previous_quantity, updated_quantity, reason, reference_doc,
                        actor_id, actor_name, transaction_date, notes, created_at
                    )
                    VALUES (?, ?, 'ADJUSTMENT', 0, ?, ?, ?, 'RESERVATION-UPDATE', ?, ?, ?, ?, ?)
                    """,
                    (
                        _generate_tx_ref("ADJ"),
                        product_id,
                        resulting_qty,
                        resulting_qty,
                        f"{reason} (Reserved updated to {new_reserved})",
                        actor["id"] if actor else None,
                        actor["full_name"] if actor else "System",
                        tx_date,
                        notes,
                        _utc_now(),
                    ),
                )
                alert = evaluate_product_alert(tx, product_id)
                return {
                    "previous_quantity": resulting_qty,
                    "updated_quantity": resulting_qty,
                    "available_quantity": resulting_qty - new_reserved,
                    "alert": alert,
                }

        res = apply_stock_movement(
            tx,
            product_id=product_id,
            transaction_type="ADJUSTMENT",
            quantity_change=delta,
            reason=reason,
            reference_doc=optional_str(data.get("reference_doc"), 80) or "CYCLE-COUNT",
            actor=actor,
            transaction_date=tx_date,
            notes=notes,
        )
        tx.execute(
            "UPDATE inventory SET last_counted_at = ? WHERE product_id = ?",
            (_utc_now(), product_id),
        )
        return res

def list_transactions(
    search: str | None = None,
    transaction_type: str | None = None,
    product_id: int | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    clauses = ["1=1"]
    params: list[Any] = []

    if transaction_type and transaction_type in VALID_TRANSACTION_TYPES:
        clauses.append("st.transaction_type = ?")
        params.append(transaction_type)
    if product_id:
        clauses.append("st.product_id = ?")
        params.append(product_id)
    if date_from:
        clauses.append("st.transaction_date >= ?")
        params.append(date_from)
    if date_to:
        clauses.append("st.transaction_date <= ?")
        params.append(date_to)
    if search and search.strip():
        like = f"%{search.strip().lower()}%"
        clauses.append(
            "(lower(st.reference_no) LIKE ? OR lower(p.sku) LIKE ? OR lower(p.name) LIKE ? "
            "OR lower(st.reason) LIKE ? OR lower(st.reference_doc) LIKE ? OR lower(st.actor_name) LIKE ?)"
        )
        params.extend([like, like, like, like, like, like])

    where_sql = " AND ".join(clauses)
    params.append(max(1, min(int(limit), 1000)))
    return db.fetchall(
        f"""
        SELECT st.*, p.sku, p.name AS product_name, s.name AS supplier_name
        FROM stock_transactions st
        JOIN products p ON p.id = st.product_id
        LEFT JOIN suppliers s ON s.id = st.supplier_id
        WHERE {where_sql}
        ORDER BY st.transaction_date DESC, st.id DESC
        LIMIT ?
        """,
        params,
    )
