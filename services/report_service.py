"""Operational Reports and CSV export service (Module 12)."""

from __future__ import annotations

import csv
import io
from typing import Any

from database.db import db
from models.entities import ValidationError
from services.inventory_service import list_inventory, list_transactions
from services.purchase_order_service import list_purchase_orders
from services.replenishment_service import calculate_replenishment_plan

REPORT_TYPES = {
    "current_inventory": "Current Inventory Report",
    "low_stock": "Low-Stock Report",
    "out_of_stock": "Out-of-Stock Report",
    "stock_movement": "Stock Movement Report",
    "supplier": "Supplier Performance Report",
    "purchase_order": "Purchase Order Report",
    "inventory_valuation": "Inventory Valuation Report",
    "replenishment": "Replenishment Recommendation Report",
    "product_performance": "Product Performance Report",
}

def generate_report(
    report_type: str,
    date_from: str | None = None,
    date_to: str | None = None,
) -> dict[str, Any]:
    if report_type not in REPORT_TYPES:
        raise ValidationError(f"Unsupported report type '{report_type}'.")

    title = REPORT_TYPES[report_type]

    if report_type == "current_inventory":
        rows = list_inventory()
        columns = [
            ("sku", "SKU"),
            ("name", "Product Name"),
            ("category_name", "Category"),
            ("supplier_name", "Supplier"),
            ("current_quantity", "On Hand"),
            ("reserved_quantity", "Reserved"),
            ("available_quantity", "Available"),
            ("minimum_stock_level", "Min Level"),
            ("reorder_point", "ROP"),
            ("stock_status", "Status"),
        ]
        summary = {
            "total_skus": len(rows),
            "total_units": sum(int(r["current_quantity"]) for r in rows),
            "total_available": sum(int(r["available_quantity"]) for r in rows),
        }

    elif report_type == "low_stock":
        all_inv = list_inventory()
        rows = [
            r
            for r in all_inv
            if r["stock_status"] in ("Low Stock", "Out of Stock", "Reorder Required")
        ]
        columns = [
            ("sku", "SKU"),
            ("name", "Product Name"),
            ("category_name", "Category"),
            ("supplier_name", "Supplier"),
            ("available_quantity", "Available"),
            ("minimum_stock_level", "Min Level"),
            ("reorder_point", "ROP"),
            ("target_stock_level", "Target"),
            ("stock_status", "Status"),
        ]
        summary = {
            "flagged_skus": len(rows),
            "low_or_out": sum(1 for r in rows if r["stock_status"] in ("Low Stock", "Out of Stock")),
        }

    elif report_type == "out_of_stock":
        rows = list_inventory(status_filter="Out of Stock")
        columns = [
            ("sku", "SKU"),
            ("name", "Product Name"),
            ("category_name", "Category"),
            ("supplier_name", "Supplier"),
            ("current_quantity", "On Hand"),
            ("available_quantity", "Available"),
            ("reorder_point", "ROP"),
            ("target_stock_level", "Target Stock"),
        ]
        summary = {"out_of_stock_skus": len(rows)}

    elif report_type == "stock_movement":
        rows = list_transactions(date_from=date_from, date_to=date_to, limit=500)
        columns = [
            ("transaction_date", "Date"),
            ("reference_no", "Reference"),
            ("transaction_type", "Type"),
            ("sku", "SKU"),
            ("product_name", "Product"),
            ("previous_quantity", "Prev Qty"),
            ("quantity_change", "Change"),
            ("updated_quantity", "Updated Qty"),
            ("reason", "Reason"),
            ("actor_name", "Actor"),
        ]
        inbound = sum(int(r["quantity_change"]) for r in rows if int(r["quantity_change"]) > 0)
        outbound = sum(abs(int(r["quantity_change"])) for r in rows if int(r["quantity_change"]) < 0)
        summary = {
            "total_movements": len(rows),
            "total_inbound_units": inbound,
            "total_outbound_units": outbound,
        }

    elif report_type == "supplier":
        rows = db.fetchall(
            """
            SELECT s.id, s.name AS supplier_name, s.contact_person, s.email, s.phone,
                   s.lead_time_days, s.status,
                   COUNT(DISTINCT p.id) AS products_supplied,
                   COUNT(DISTINCT po.id) AS total_pos,
                   COALESCE(SUM(CASE WHEN po.status = 'Completed' THEN 1 ELSE 0 END), 0) AS completed_pos,
                   COALESCE(ROUND(SUM(CASE WHEN po.status != 'Cancelled' THEN po.total_amount ELSE 0 END), 2), 0) AS total_order_value
            FROM suppliers s
            LEFT JOIN products p ON p.supplier_id = s.id AND p.is_active = 1
            LEFT JOIN purchase_orders po ON po.supplier_id = s.id
            GROUP BY s.id
            ORDER BY total_order_value DESC, s.name ASC
            """
        )
        columns = [
            ("supplier_name", "Supplier"),
            ("contact_person", "Contact"),
            ("email", "Email"),
            ("lead_time_days", "Lead Time (d)"),
            ("status", "Status"),
            ("products_supplied", "Products"),
            ("total_pos", "Total POs"),
            ("completed_pos", "Completed POs"),
            ("total_order_value", "Total Order Value"),
        ]
        summary = {
            "total_suppliers": len(rows),
            "total_spend": round(sum(float(r["total_order_value"]) for r in rows), 2),
        }

    elif report_type == "purchase_order":
        all_pos = list_purchase_orders()
        rows = [
            po
            for po in all_pos
            if (not date_from or po["order_date"] >= date_from)
            and (not date_to or po["order_date"] <= date_to)
        ]
        columns = [
            ("po_number", "PO Number"),
            ("order_date", "Order Date"),
            ("supplier_name", "Supplier"),
            ("status", "Status"),
            ("line_count", "Lines"),
            ("total_ordered_units", "Ordered Units"),
            ("total_received_units", "Received Units"),
            ("total_amount", "Total Amount"),
            ("expected_delivery_date", "Expected Delivery"),
        ]
        summary = {
            "total_pos": len(rows),
            "total_value": round(sum(float(r["total_amount"]) for r in rows if r["status"] != "Cancelled"), 2),
        }

    elif report_type == "inventory_valuation":
        rows = list_inventory()
        for r in rows:
            r["potential_margin"] = round(float(r["retail_valuation"]) - float(r["cost_valuation"]), 2)
        columns = [
            ("sku", "SKU"),
            ("name", "Product Name"),
            ("category_name", "Category"),
            ("current_quantity", "On Hand"),
            ("purchase_cost", "Unit Cost"),
            ("selling_price", "Selling Price"),
            ("cost_valuation", "Cost Valuation"),
            ("retail_valuation", "Retail Valuation"),
            ("potential_margin", "Potential Margin"),
        ]
        total_cost = round(sum(float(r["cost_valuation"]) for r in rows), 2)
        total_retail = round(sum(float(r["retail_valuation"]) for r in rows), 2)
        summary = {
            "total_cost_valuation": total_cost,
            "total_retail_valuation": total_retail,
            "total_potential_margin": round(total_retail - total_cost, 2),
        }

    elif report_type == "replenishment":
        plan = calculate_replenishment_plan(demand_mode="configured", lookback_days=30)
        rows = plan["items"]
        columns = [
            ("sku", "SKU"),
            ("product_name", "Product"),
            ("supplier_name", "Supplier"),
            ("effective_daily_demand", "Daily Demand"),
            ("lead_time_days", "Lead Time"),
            ("safety_stock", "Safety Stock"),
            ("calculated_rop", "ROP"),
            ("available_stock", "Available"),
            ("outstanding_order_qty", "On Order"),
            ("target_stock_level", "Target"),
            ("recommended_order_qty", "Order Qty (RQ)"),
            ("estimated_cost", "Est. Cost"),
            ("recommendation_status", "Status"),
        ]
        summary = plan["summary"]

    else:
        clauses = ["p.is_active = 1"]
        tx_cond = ["st.product_id = p.id"]
        params: list[Any] = []
        if date_from:
            tx_cond.append("st.transaction_date >= ?")
            params.append(date_from)
        if date_to:
            tx_cond.append("st.transaction_date <= ?")
            params.append(date_to)
        join_cond = " AND ".join(tx_cond)
        where_sql = " AND ".join(clauses)
        rows = db.fetchall(
            f"""
            SELECT p.sku, p.name AS product_name, c.name AS category_name,
                   p.purchase_cost, p.selling_price,
                   COALESCE(i.current_quantity, 0) AS current_quantity,
                   COALESCE(SUM(CASE WHEN st.transaction_type = 'STOCK_OUT' THEN ABS(st.quantity_change) ELSE 0 END), 0) AS units_sold_or_used,
                   COALESCE(SUM(CASE WHEN st.transaction_type IN ('STOCK_IN', 'PURCHASE_RECEIPT') THEN st.quantity_change ELSE 0 END), 0) AS units_replenished,
                   COUNT(st.id) AS transaction_count
            FROM products p
            JOIN categories c ON c.id = p.category_id
            LEFT JOIN inventory i ON i.product_id = p.id
            LEFT JOIN stock_transactions st ON {join_cond}
            WHERE {where_sql}
            GROUP BY p.id, c.name, i.current_quantity
            ORDER BY units_sold_or_used DESC, p.name ASC
            """,
            params,
        )
        for r in rows:
            sold = int(r["units_sold_or_used"])
            curr = int(r["current_quantity"])
            margin_unit = float(r["selling_price"]) - float(r["purchase_cost"])
            r["estimated_revenue"] = round(sold * float(r["selling_price"]), 2)
            r["estimated_gross_profit"] = round(sold * margin_unit, 2)
            r["turnover_ratio"] = round(sold / curr, 2) if curr > 0 else float(sold)
        columns = [
            ("sku", "SKU"),
            ("product_name", "Product"),
            ("category_name", "Category"),
            ("current_quantity", "On Hand"),
            ("units_sold_or_used", "Units Out"),
            ("units_replenished", "Units In"),
            ("transaction_count", "Transactions"),
            ("estimated_revenue", "Est. Revenue"),
            ("estimated_gross_profit", "Est. Margin"),
            ("turnover_ratio", "Turnover"),
        ]
        summary = {
            "total_units_out": sum(int(r["units_sold_or_used"]) for r in rows),
            "total_estimated_revenue": round(sum(float(r["estimated_revenue"]) for r in rows), 2),
            "total_estimated_profit": round(sum(float(r["estimated_gross_profit"]) for r in rows), 2),
        }

    return {
        "report_type": report_type,
        "title": title,
        "date_from": date_from or "",
        "date_to": date_to or "",
        "columns": [{"key": k, "label": lbl} for k, lbl in columns],
        "rows": rows,
        "summary": summary,
    }

def report_to_csv(report: dict[str, Any]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    cols = report["columns"]
    writer.writerow([c["label"] for c in cols])
    for row in report["rows"]:
        writer.writerow([row.get(c["key"], "") for c in cols])
    return buf.getvalue()
