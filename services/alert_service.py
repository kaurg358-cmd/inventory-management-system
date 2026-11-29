"""Automated stock alert evaluation and alert history management."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from database.db import db

def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

def compute_product_rop(product: dict[str, Any]) -> float:
    demand = float(product.get("average_daily_demand") or 0)
    lead_time = int(product.get("lead_time_days") or 0)
    safety_stock = int(product.get("safety_stock") or 0)
    return round((demand * lead_time) + safety_stock, 2)

def evaluate_product_alert(tx: Any, product_id: int) -> dict[str, Any] | None:
    """Evaluate stock thresholds for a product inside an active transaction."""
    row = tx.fetchone(
        """
        SELECT p.id, p.sku, p.name, p.is_active, p.minimum_stock_level,
               p.safety_stock, p.reorder_point, p.average_daily_demand, p.lead_time_days,
               COALESCE(i.current_quantity, 0) AS current_quantity,
               COALESCE(i.available_quantity, 0) AS available_quantity
        FROM products p
        LEFT JOIN inventory i ON i.product_id = p.id
        WHERE p.id = ?
        """,
        (product_id,),
    )
    if not row:
        return None

    now = _utc_now()
    if not row["is_active"]:
        tx.execute(
            """
            UPDATE alerts
            SET status = 'RESOLVED', resolved_at = ?, updated_at = ?
            WHERE product_id = ? AND status = 'ACTIVE'
            """,
            (now, now, product_id),
        )
        return None

    avail = int(row["available_quantity"])
    min_level = int(row["minimum_stock_level"])
    formula_rop = compute_product_rop(row)
    effective_rop = max(int(row["reorder_point"] or 0), round(formula_rop))

    target_type: str | None = None
    priority: str | None = None
    threshold_qty = 0
    message = ""

    if avail <= 0:
        target_type = "OUT_OF_STOCK"
        priority = "CRITICAL"
        threshold_qty = 0
        message = f"{row['name']} ({row['sku']}) is out of stock (0 available)."
    elif avail <= min_level:
        target_type = "LOW_STOCK"
        priority = "HIGH"
        threshold_qty = min_level
        message = (
            f"{row['name']} ({row['sku']}) is critically low: {avail} available "
            f"(minimum stock level: {min_level})."
        )
    elif avail <= effective_rop:
        target_type = "REORDER_REQUIRED"
        priority = "MEDIUM"
        threshold_qty = effective_rop
        message = (
            f"{row['name']} ({row['sku']}) reached reorder point: {avail} available "
            f"(ROP: {effective_rop})."
        )

    existing_active = tx.fetchone(
        """
        SELECT id, alert_type
        FROM alerts
        WHERE product_id = ? AND status = 'ACTIVE'
        ORDER BY id DESC
        LIMIT 1
        """,
        (product_id,),
    )

    if target_type is None:
        if existing_active:
            tx.execute(
                """
                UPDATE alerts
                SET status = 'RESOLVED', resolved_at = ?, updated_at = ?
                WHERE product_id = ? AND status = 'ACTIVE'
                """,
                (now, now, product_id),
            )
        return None

    if existing_active and existing_active["alert_type"] == target_type:
        tx.execute(
            """
            UPDATE alerts
            SET priority = ?, message = ?, current_quantity = ?, threshold_quantity = ?, updated_at = ?
            WHERE id = ?
            """,
            (priority, message, avail, threshold_qty, now, existing_active["id"]),
        )
        return tx.fetchone("SELECT * FROM alerts WHERE id = ?", (existing_active["id"],))

    if existing_active:
        tx.execute(
            """
            UPDATE alerts
            SET status = 'RESOLVED', resolved_at = ?, updated_at = ?
            WHERE product_id = ? AND status = 'ACTIVE'
            """,
            (now, now, product_id),
        )

    new_id = tx.insert(
        """
        INSERT INTO alerts (
            product_id, alert_type, priority, message,
            current_quantity, threshold_quantity, status, triggered_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, 'ACTIVE', ?, ?)
        """,
        (product_id, target_type, priority, message, avail, threshold_qty, now, now),
    )
    return tx.fetchone("SELECT * FROM alerts WHERE id = ?", (new_id,))

def list_alerts(
    status: str | None = None,
    priority: str | None = None,
    product_id: int | None = None,
    search: str | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = ["1=1"]
    params: list[Any] = []

    if status:
        clauses.append("a.status = ?")
        params.append(status.upper())
    if priority:
        clauses.append("a.priority = ?")
        params.append(priority.upper())
    if product_id:
        clauses.append("a.product_id = ?")
        params.append(product_id)
    if search:
        like = f"%{search.strip().lower()}%"
        clauses.append("(lower(p.sku) LIKE ? OR lower(p.name) LIKE ? OR lower(a.message) LIKE ?)")
        params.extend([like, like, like])

    where_sql = " AND ".join(clauses)
    return db.fetchall(
        f"""
        SELECT a.*, p.sku, p.name AS product_name, p.target_stock_level,
               c.name AS category_name, s.name AS supplier_name,
               COALESCE(i.available_quantity, 0) AS live_available_quantity
        FROM alerts a
        JOIN products p ON p.id = a.product_id
        JOIN categories c ON c.id = p.category_id
        JOIN suppliers s ON s.id = p.supplier_id
        LEFT JOIN inventory i ON i.product_id = p.id
        WHERE {where_sql}
        ORDER BY
            CASE a.status WHEN 'ACTIVE' THEN 0 ELSE 1 END,
            CASE a.priority WHEN 'CRITICAL' THEN 0 WHEN 'HIGH' THEN 1 ELSE 2 END,
            a.triggered_at DESC,
            a.id DESC
        """,
        params,
    )

def get_alert_summary() -> dict[str, int]:
    rows = db.fetchall(
        """
        SELECT alert_type, priority, COUNT(*) AS cnt
        FROM alerts
        WHERE status = 'ACTIVE'
        GROUP BY alert_type, priority
        """
    )
    summary = {"total_active": 0, "critical": 0, "high": 0, "medium": 0, "out_of_stock": 0, "low_stock": 0, "reorder_required": 0}
    for row in rows:
        cnt = int(row["cnt"])
        summary["total_active"] += cnt
        summary[row["priority"].lower()] += cnt
        summary[row["alert_type"].lower()] += cnt
    return summary
