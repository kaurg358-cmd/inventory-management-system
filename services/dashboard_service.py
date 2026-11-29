"""Dashboard KPI aggregation and Chart.js data series service (Module 1)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from database.db import db
from models.entities import OPEN_PO_STATUSES
from services.alert_service import get_alert_summary

def get_dashboard_data(days: int = 14) -> dict[str, Any]:
    window = max(7, min(int(days or 14), 60))
    today = datetime.now(timezone.utc).date()
    start_date = (today - timedelta(days=window - 1)).strftime("%Y-%m-%d")

    counts = db.fetchone(
        """
        SELECT
            (SELECT COUNT(*) FROM products WHERE is_active = 1) AS total_products,
            (SELECT COUNT(*) FROM categories) AS total_categories,
            (SELECT COUNT(*) FROM suppliers WHERE status = 'active') AS total_suppliers,
            (SELECT COALESCE(SUM(i.current_quantity), 0)
             FROM inventory i JOIN products p ON p.id = i.product_id WHERE p.is_active = 1) AS total_quantity,
            (SELECT COALESCE(ROUND(SUM(i.current_quantity * p.purchase_cost), 2), 0)
             FROM inventory i JOIN products p ON p.id = i.product_id WHERE p.is_active = 1) AS total_valuation,
            (SELECT COALESCE(ROUND(SUM(i.current_quantity * p.selling_price), 2), 0)
             FROM inventory i JOIN products p ON p.id = i.product_id WHERE p.is_active = 1) AS total_retail_value
        """
    ) or {}

    stock_health_rows = db.fetchall(
        """
        SELECT p.minimum_stock_level, p.reorder_point,
               COALESCE(i.available_quantity, 0) AS available_quantity
        FROM products p
        LEFT JOIN inventory i ON i.product_id = p.id
        WHERE p.is_active = 1
        """
    )
    out_of_stock_count = 0
    low_stock_count = 0
    reorder_count = 0
    healthy_count = 0
    for row in stock_health_rows:
        avail = int(row["available_quantity"])
        min_lvl = int(row["minimum_stock_level"])
        rop = int(row["reorder_point"])
        if avail <= 0:
            out_of_stock_count += 1
        elif avail <= min_lvl:
            low_stock_count += 1
        elif avail <= rop:
            reorder_count += 1
        else:
            healthy_count += 1

    placeholders = ", ".join(["?"] * len(OPEN_PO_STATUSES))
    po_summary = db.fetchone(
        f"""
        SELECT COUNT(*) AS pending_po_count,
               COALESCE(ROUND(SUM(total_amount), 2), 0) AS open_po_value
        FROM purchase_orders
        WHERE status IN ({placeholders})
        """,
        OPEN_PO_STATUSES,
    ) or {}

    recent_transactions = db.fetchall(
        """
        SELECT st.id, st.reference_no, st.transaction_type, st.quantity_change,
               st.previous_quantity, st.updated_quantity, st.reason, st.actor_name,
               st.transaction_date, p.sku, p.name AS product_name
        FROM stock_transactions st
        JOIN products p ON p.id = st.product_id
        ORDER BY st.transaction_date DESC, st.id DESC
        LIMIT 10
        """
    )

    movement_rows = db.fetchall(
        """
        SELECT transaction_date,
               COALESCE(SUM(CASE WHEN quantity_change > 0 THEN quantity_change ELSE 0 END), 0) AS inbound,
               COALESCE(SUM(CASE WHEN quantity_change < 0 THEN ABS(quantity_change) ELSE 0 END), 0) AS outbound
        FROM stock_transactions
        WHERE transaction_date >= ?
        GROUP BY transaction_date
        ORDER BY transaction_date ASC
        """,
        (start_date,),
    )
    mv_map = {r["transaction_date"]: r for r in movement_rows}
    labels: list[str] = []
    inbound_series: list[int] = []
    outbound_series: list[int] = []
    for offset in range(window):
        d = (today - timedelta(days=window - 1 - offset)).strftime("%Y-%m-%d")
        labels.append(d)
        row = mv_map.get(d)
        inbound_series.append(int(row["inbound"]) if row else 0)
        outbound_series.append(int(row["outbound"]) if row else 0)

    category_distribution = db.fetchall(
        """
        SELECT c.name AS category_name,
               COALESCE(SUM(i.current_quantity), 0) AS total_units,
               COALESCE(ROUND(SUM(i.current_quantity * p.purchase_cost), 2), 0) AS total_value
        FROM categories c
        LEFT JOIN products p ON p.category_id = c.id AND p.is_active = 1
        LEFT JOIN inventory i ON i.product_id = p.id
        GROUP BY c.id, c.name
        ORDER BY total_value DESC, c.name ASC
        """
    )

    alert_summary = get_alert_summary()

    return {
        "kpis": {
            "total_products": int(counts.get("total_products") or 0),
            "total_categories": int(counts.get("total_categories") or 0),
            "total_suppliers": int(counts.get("total_suppliers") or 0),
            "total_inventory_quantity": int(counts.get("total_quantity") or 0),
            "total_inventory_valuation": float(counts.get("total_valuation") or 0.0),
            "total_retail_value": float(counts.get("total_retail_value") or 0.0),
            "low_stock_products": low_stock_count + out_of_stock_count,
            "low_stock_only": low_stock_count,
            "out_of_stock_products": out_of_stock_count,
            "reorder_required_products": reorder_count,
            "healthy_products": healthy_count,
            "pending_purchase_orders": int(po_summary.get("pending_po_count") or 0),
            "open_po_value": float(po_summary.get("open_po_value") or 0.0),
            "active_alerts": alert_summary["total_active"],
        },
        "recent_transactions": recent_transactions,
        "charts": {
            "movement": {
                "labels": labels,
                "inbound": inbound_series,
                "outbound": outbound_series,
            },
            "stock_distribution": {
                "status_labels": ["Healthy", "Reorder Required", "Low Stock", "Out of Stock"],
                "status_counts": [healthy_count, reorder_count, low_stock_count, out_of_stock_count],
                "categories": [r["category_name"] for r in category_distribution],
                "category_units": [int(r["total_units"]) for r in category_distribution],
                "category_values": [float(r["total_value"]) for r in category_distribution],
            },
        },
    }
