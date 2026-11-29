"""Operations Management Replenishment Engine (Module 8)."""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from database.db import db
from models.entities import (
    OPEN_PO_STATUSES,
    VALID_DEMAND_MODES,
    ValidationError,
    parse_non_negative_float,
    parse_non_negative_int,
)
from services.alert_service import evaluate_product_alert

def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

def _cutoff_date(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")

def _today_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")

def calculate_replenishment_plan(
    demand_mode: str = "configured",
    lookback_days: int = 30,
    product_id: int | None = None,
    only_recommended: bool = False,
) -> dict[str, Any]:
    mode = demand_mode if demand_mode in VALID_DEMAND_MODES else "configured"
    window_days = max(1, min(int(lookback_days or 30), 365))
    cutoff = _cutoff_date(window_days)

    product_clause = "p.is_active = 1"
    params: list[Any] = []
    if product_id:
        product_clause += " AND p.id = ?"
        params.append(product_id)

    products = db.fetchall(
        f"""
        SELECT p.*,
               c.name AS category_name,
               s.name AS supplier_name,
               s.status AS supplier_status,
               s.lead_time_days AS supplier_default_lead_time,
               COALESCE(i.current_quantity, 0) AS current_quantity,
               COALESCE(i.reserved_quantity, 0) AS reserved_quantity,
               COALESCE(i.available_quantity, 0) AS available_quantity
        FROM products p
        JOIN categories c ON c.id = p.category_id
        JOIN suppliers s ON s.id = p.supplier_id
        LEFT JOIN inventory i ON i.product_id = p.id
        WHERE {product_clause}
        ORDER BY p.name ASC
        """,
        params,
    )

    demand_rows = db.fetchall(
        """
        SELECT product_id, COALESCE(SUM(ABS(quantity_change)), 0) AS total_out
        FROM stock_transactions
        WHERE transaction_type = 'STOCK_OUT' AND transaction_date >= ?
        GROUP BY product_id
        """,
        (cutoff,),
    )
    observed_map = {int(r["product_id"]): int(r["total_out"]) for r in demand_rows}

    placeholders = ", ".join(["?"] * len(OPEN_PO_STATUSES))
    po_rows = db.fetchall(
        f"""
        SELECT poi.product_id,
               COALESCE(SUM(poi.ordered_quantity - poi.received_quantity), 0) AS outstanding_qty
        FROM purchase_order_items poi
        JOIN purchase_orders po ON po.id = poi.purchase_order_id
        WHERE po.status IN ({placeholders})
        GROUP BY poi.product_id
        """,
        OPEN_PO_STATUSES,
    )
    outstanding_map = {int(r["product_id"]): max(0, int(r["outstanding_qty"])) for r in po_rows}

    items: list[dict[str, Any]] = []
    total_recommended_units = 0
    total_estimated_cost = 0.0
    action_required_count = 0

    for p in products:
        pid = int(p["id"])
        configured_demand = float(p["average_daily_demand"] or 0.0)
        observed_total_out = observed_map.get(pid, 0)
        observed_demand = round(observed_total_out / window_days, 2)

        if mode == "observed":
            effective_demand = observed_demand if observed_total_out > 0 else configured_demand
        elif mode == "blended":
            effective_demand = round(max(configured_demand, observed_demand), 2)
        else:
            effective_demand = round(configured_demand, 2)

        lead_time = int(p["lead_time_days"] if p["lead_time_days"] is not None else p["supplier_default_lead_time"])
        safety_stock = int(p["safety_stock"] or 0)
        target_stock = int(p["target_stock_level"] or 0)
        avail = int(p["available_quantity"] or 0)
        outstanding_qty = outstanding_map.get(pid, 0)
        purchase_cost = float(p["purchase_cost"] or 0.0)

        calculated_rop = round((effective_demand * lead_time) + safety_stock, 2)
        recommended_qty = max(0, target_stock - avail - outstanding_qty)
        estimated_cost = round(recommended_qty * purchase_cost, 2)

        below_rop = avail <= calculated_rop
        if recommended_qty > 0 and below_rop:
            recommendation_status = "Reorder Now"
        elif below_rop and recommended_qty == 0 and outstanding_qty > 0:
            recommendation_status = "Covered by Open PO"
        elif recommended_qty > 0:
            recommendation_status = "Top-Up Recommended"
        else:
            recommendation_status = "Sufficient"

        needs_order = recommended_qty > 0
        if only_recommended and not needs_order:
            continue

        if needs_order:
            action_required_count += 1
            total_recommended_units += recommended_qty
            total_estimated_cost += estimated_cost

        assumptions = {
            "demand_mode": mode,
            "lookback_days": window_days,
            "configured_daily_demand": configured_demand,
            "observed_window_outflow": observed_total_out,
            "observed_daily_demand": observed_demand,
            "effective_daily_demand": effective_demand,
            "lead_time_days": lead_time,
            "safety_stock": safety_stock,
            "rop_formula": f"({effective_demand} x {lead_time}) + {safety_stock} = {calculated_rop}",
            "rq_formula": f"max(0, {target_stock} - {avail} - {outstanding_qty}) = {recommended_qty}",
        }

        items.append(
            {
                "product_id": pid,
                "sku": p["sku"],
                "product_name": p["name"],
                "category_name": p["category_name"],
                "supplier_id": int(p["supplier_id"]),
                "supplier_name": p["supplier_name"],
                "unit_of_measure": p["unit_of_measure"],
                "purchase_cost": purchase_cost,
                "configured_daily_demand": configured_demand,
                "observed_daily_demand": observed_demand,
                "effective_daily_demand": effective_demand,
                "lead_time_days": lead_time,
                "safety_stock": safety_stock,
                "stored_reorder_point": int(p["reorder_point"] or 0),
                "calculated_rop": calculated_rop,
                "current_quantity": int(p["current_quantity"] or 0),
                "reserved_quantity": int(p["reserved_quantity"] or 0),
                "available_stock": avail,
                "outstanding_order_qty": outstanding_qty,
                "target_stock_level": target_stock,
                "recommended_order_qty": recommended_qty,
                "estimated_cost": estimated_cost,
                "below_rop": below_rop,
                "recommendation_status": recommendation_status,
                "assumptions": assumptions,
            }
        )

    history = db.fetchall(
        """
        SELECT rr.*, p.sku, p.name AS product_name, po.po_number
        FROM replenishment_records rr
        JOIN products p ON p.id = rr.product_id
        LEFT JOIN purchase_orders po ON po.id = rr.linked_po_id
        ORDER BY rr.calculated_at DESC, rr.id DESC
        LIMIT 25
        """
    )

    return {
        "demand_mode": mode,
        "lookback_days": window_days,
        "summary": {
            "total_evaluated": len(items),
            "action_required_count": action_required_count,
            "total_recommended_units": total_recommended_units,
            "total_estimated_cost": round(total_estimated_cost, 2),
        },
        "assumptions_guide": {
            "rop_formula": "ROP = (Average Daily Demand x Supplier Lead Time) + Safety Stock",
            "rq_formula": "RQ = max(0, Target Stock Level - Available Stock - Outstanding Order Quantity)",
            "available_stock_definition": "Available Stock = Current On-Hand Quantity - Reserved Quantity",
            "outstanding_definition": "Sum of (Ordered - Received) quantities across Pending, Approved, and Partially Received POs.",
            "demand_modes": {
                "configured": "Uses each product's configured Average Daily Demand planning parameter.",
                "observed": f"Uses actual average daily Stock-Out over the past {window_days} days (falls back to configured if zero history).",
                "blended": "Uses max(Configured, Observed) to safeguard against demand spikes.",
            },
        },
        "items": items,
        "history": history,
    }

def update_replenishment_parameters(product_id: int, data: dict[str, Any]) -> dict[str, Any]:
    product = db.fetchone("SELECT * FROM products WHERE id = ?", (product_id,))
    if not product:
        raise ValidationError("Product not found.")

    avg_demand = parse_non_negative_float(
        data.get("average_daily_demand") if "average_daily_demand" in data else product["average_daily_demand"],
        "Average daily demand",
    )
    lead_time = parse_non_negative_int(
        data.get("lead_time_days") if "lead_time_days" in data else product["lead_time_days"],
        "Supplier lead time",
    )
    safety_stock = parse_non_negative_int(
        data.get("safety_stock") if "safety_stock" in data else product["safety_stock"],
        "Safety stock",
    )
    target_stock = parse_non_negative_int(
        data.get("target_stock_level") if "target_stock_level" in data else product["target_stock_level"],
        "Target stock level",
    )
    min_stock = parse_non_negative_int(
        data.get("minimum_stock_level") if "minimum_stock_level" in data else product["minimum_stock_level"],
        "Minimum stock level",
    )
    calculated_rop = round((avg_demand * lead_time) + safety_stock)
    now = _utc_now()

    with db.transaction() as tx:
        tx.execute(
            """
            UPDATE products
            SET average_daily_demand = ?, lead_time_days = ?, safety_stock = ?,
                target_stock_level = ?, minimum_stock_level = ?, reorder_point = ?, updated_at = ?
            WHERE id = ?
            """,
            (avg_demand, lead_time, safety_stock, target_stock, min_stock, calculated_rop, now, product_id),
        )
        evaluate_product_alert(tx, product_id)

    plan = calculate_replenishment_plan(product_id=product_id)
    return plan["items"][0] if plan["items"] else {}

def save_replenishment_snapshot(
    product_id: int,
    demand_mode: str = "configured",
    lookback_days: int = 30,
    linked_po_id: int | None = None,
    status: str = "Recommended",
) -> dict[str, Any]:
    plan = calculate_replenishment_plan(
        demand_mode=demand_mode, lookback_days=lookback_days, product_id=product_id
    )
    if not plan["items"]:
        raise ValidationError("Active product not found for replenishment calculation.")
    item = plan["items"][0]
    now = _utc_now()
    rec_id = db.insert(
        """
        INSERT INTO replenishment_records (
            product_id, calculated_at, demand_mode, average_daily_demand,
            lead_time_days, safety_stock, calculated_rop, available_stock,
            outstanding_order_qty, target_stock_level, recommended_order_qty,
            estimated_cost, status, linked_po_id, assumptions_json
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            product_id,
            now,
            demand_mode,
            item["effective_daily_demand"],
            item["lead_time_days"],
            item["safety_stock"],
            item["calculated_rop"],
            item["available_stock"],
            item["outstanding_order_qty"],
            item["target_stock_level"],
            item["recommended_order_qty"],
            item["estimated_cost"],
            status,
            linked_po_id,
            json.dumps(item["assumptions"]),
        ),
    )
    return db.fetchone("SELECT * FROM replenishment_records WHERE id = ?", (rec_id,))

def create_po_from_replenishment(
    product_id: int,
    demand_mode: str = "configured",
    lookback_days: int = 30,
    actor: dict[str, Any] | None = None,
) -> dict[str, Any]:
    plan = calculate_replenishment_plan(
        demand_mode=demand_mode, lookback_days=lookback_days, product_id=product_id
    )
    if not plan["items"]:
        raise ValidationError("Active product not found.")
    item = plan["items"][0]
    qty = int(item["recommended_order_qty"])
    if qty <= 0:
        raise ValidationError(
            f"No replenishment order is required for {item['product_name']} "
            f"(Recommended Order Quantity = 0; Outstanding PO Qty = {item['outstanding_order_qty']})."
        )

    po_number = f"PO-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{secrets.token_hex(2).upper()}"
    expected_date = (datetime.now(timezone.utc) + timedelta(days=int(item["lead_time_days"]))).strftime("%Y-%m-%d")
    now = _utc_now()
    line_total = round(qty * float(item["purchase_cost"]), 2)
    actor_id = actor["id"] if actor else None

    with db.transaction() as tx:
        po_id = tx.insert(
            """
            INSERT INTO purchase_orders (
                po_number, supplier_id, status, order_date, expected_delivery_date,
                total_amount, notes, created_by, created_at, updated_at
            )
            VALUES (?, ?, 'Pending', ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                po_number,
                item["supplier_id"],
                _today_str(),
                expected_date,
                line_total,
                f"Auto-generated from Replenishment Recommendation ({demand_mode} demand mode).",
                actor_id,
                now,
                now,
            ),
        )
        tx.insert(
            """
            INSERT INTO purchase_order_items (
                purchase_order_id, product_id, ordered_quantity, received_quantity, unit_cost, line_total
            )
            VALUES (?, ?, ?, 0, ?, ?)
            """,
            (po_id, product_id, qty, item["purchase_cost"], line_total),
        )
        tx.insert(
            """
            INSERT INTO replenishment_records (
                product_id, calculated_at, demand_mode, average_daily_demand,
                lead_time_days, safety_stock, calculated_rop, available_stock,
                outstanding_order_qty, target_stock_level, recommended_order_qty,
                estimated_cost, status, linked_po_id, assumptions_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PO Created', ?, ?)
            """,
            (
                product_id,
                now,
                demand_mode,
                item["effective_daily_demand"],
                item["lead_time_days"],
                item["safety_stock"],
                item["calculated_rop"],
                item["available_stock"],
                item["outstanding_order_qty"],
                item["target_stock_level"],
                qty,
                line_total,
                po_id,
                json.dumps(item["assumptions"]),
            ),
        )

    return {
        "purchase_order": db.fetchone("SELECT * FROM purchase_orders WHERE id = ?", (po_id,)),
        "recommended_qty": qty,
        "estimated_cost": line_total,
    }
