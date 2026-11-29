"""REST JSON API routes covering all 12 application modules."""

from __future__ import annotations

from flask import Blueprint, Response, jsonify, request

from database.db import db
from models.entities import ValidationError
from services.alert_service import get_alert_summary, list_alerts
from services.auth_service import get_current_user, login_required, roles_required
from services.catalog_service import (
    create_category,
    create_product,
    create_supplier,
    delete_category,
    delete_product,
    get_category_detail,
    get_product_detail,
    get_supplier_detail,
    list_categories,
    list_products,
    list_suppliers,
    update_category,
    update_product,
    update_supplier,
)
from services.dashboard_service import get_dashboard_data
from services.inventory_service import (
    list_inventory,
    list_transactions,
    record_adjustment,
    record_stock_in,
    record_stock_out,
)
from services.purchase_order_service import (
    approve_purchase_order,
    cancel_purchase_order,
    create_purchase_order,
    get_purchase_order_detail,
    list_purchase_orders,
    receive_purchase_order,
)
from services.replenishment_service import (
    calculate_replenishment_plan,
    create_po_from_replenishment,
    save_replenishment_snapshot,
    update_replenishment_parameters,
)
from services.report_service import REPORT_TYPES, generate_report, report_to_csv

api_bp = Blueprint("api", __name__, url_prefix="/api")

def _json_body() -> dict:
    data = request.get_json(silent=True)
    if data is None:
        raise ValidationError("Request body must be valid JSON.")
    if not isinstance(data, dict):
        raise ValidationError("JSON payload must be an object.")
    return data

def _int_arg(name: str) -> int | None:
    raw = request.args.get(name, "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError as exc:
        raise ValidationError(f"Query parameter '{name}' must be an integer.") from exc

@api_bp.route("/health", methods=["GET"])
def health_check():
    try:
        row = db.fetchone("SELECT COUNT(*) AS products_count FROM products")
        return jsonify(
            {
                "status": "ok",
                "database_backend": db.get_backend_name(),
                "ephemeral_storage_warning": db.is_ephemeral_warning(),
                "products_count": int(row["products_count"]) if row else 0,
            }
        )
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 500

@api_bp.route("/dashboard", methods=["GET"])
@login_required
def api_dashboard():
    days = _int_arg("days") or 14
    return jsonify(get_dashboard_data(days=days))

@api_bp.route("/products", methods=["GET"])
@login_required
def api_list_products():
    include_inactive = request.args.get("include_inactive", "false").lower() == "true"
    items = list_products(
        search=request.args.get("search"),
        category_id=_int_arg("category_id"),
        supplier_id=_int_arg("supplier_id"),
        stock_status=request.args.get("stock_status"),
        include_inactive=include_inactive,
    )
    return jsonify({"items": items})

@api_bp.route("/products", methods=["POST"])
@login_required
def api_create_product():
    product = create_product(_json_body(), actor=get_current_user())
    return jsonify({"item": product}), 201

@api_bp.route("/products/<int:product_id>", methods=["GET"])
@login_required
def api_get_product(product_id: int):
    product = get_product_detail(product_id)
    if not product:
        return jsonify({"error": "Product not found."}), 404
    return jsonify({"item": product})

@api_bp.route("/products/<int:product_id>", methods=["PUT"])
@login_required
def api_update_product(product_id: int):
    product = update_product(product_id, _json_body())
    return jsonify({"item": product})

@api_bp.route("/products/<int:product_id>", methods=["DELETE"])
@roles_required("admin", "manager")
def api_delete_product(product_id: int):
    result = delete_product(product_id)
    return jsonify(result)

@api_bp.route("/categories", methods=["GET"])
@login_required
def api_list_categories():
    return jsonify({"items": list_categories(search=request.args.get("search"))})

@api_bp.route("/categories/<int:category_id>", methods=["GET"])
@login_required
def api_get_category(category_id: int):
    cat = get_category_detail(category_id)
    if not cat:
        return jsonify({"error": "Category not found."}), 404
    return jsonify({"item": cat})

@api_bp.route("/categories", methods=["POST"])
@login_required
def api_create_category():
    return jsonify({"item": create_category(_json_body())}), 201

@api_bp.route("/categories/<int:category_id>", methods=["PUT"])
@login_required
def api_update_category(category_id: int):
    return jsonify({"item": update_category(category_id, _json_body())})

@api_bp.route("/categories/<int:category_id>", methods=["DELETE"])
@roles_required("admin", "manager")
def api_delete_category(category_id: int):
    body = request.get_json(silent=True) or {}
    reassign_raw = body.get("reassign_to_category_id") or request.args.get("reassign_to_category_id")
    reassign_id = int(reassign_raw) if reassign_raw else None
    return jsonify(delete_category(category_id, reassign_to_id=reassign_id))

@api_bp.route("/suppliers", methods=["GET"])
@login_required
def api_list_suppliers():
    return jsonify(
        {
            "items": list_suppliers(
                search=request.args.get("search"),
                status=request.args.get("status"),
            )
        }
    )

@api_bp.route("/suppliers/<int:supplier_id>", methods=["GET"])
@login_required
def api_get_supplier(supplier_id: int):
    sup = get_supplier_detail(supplier_id)
    if not sup:
        return jsonify({"error": "Supplier not found."}), 404
    return jsonify({"item": sup})

@api_bp.route("/suppliers", methods=["POST"])
@login_required
def api_create_supplier():
    return jsonify({"item": create_supplier(_json_body())}), 201

@api_bp.route("/suppliers/<int:supplier_id>", methods=["PUT"])
@login_required
def api_update_supplier(supplier_id: int):
    return jsonify({"item": update_supplier(supplier_id, _json_body())})

@api_bp.route("/inventory", methods=["GET"])
@login_required
def api_list_inventory():
    items = list_inventory(
        search=request.args.get("search"),
        category_id=_int_arg("category_id"),
        status_filter=request.args.get("status"),
    )
    return jsonify({"items": items})

@api_bp.route("/inventory/adjust", methods=["POST"])
@roles_required("admin", "manager")
def api_adjust_inventory():
    res = record_adjustment(_json_body(), actor=get_current_user())
    return jsonify(res), 201

@api_bp.route("/stock/in", methods=["POST"])
@login_required
def api_stock_in():
    res = record_stock_in(_json_body(), actor=get_current_user())
    return jsonify(res), 201

@api_bp.route("/stock/out", methods=["POST"])
@login_required
def api_stock_out():
    res = record_stock_out(_json_body(), actor=get_current_user())
    return jsonify(res), 201

@api_bp.route("/transactions", methods=["GET"])
@login_required
def api_list_transactions():
    items = list_transactions(
        search=request.args.get("search"),
        transaction_type=request.args.get("transaction_type"),
        product_id=_int_arg("product_id"),
        date_from=request.args.get("date_from"),
        date_to=request.args.get("date_to"),
        limit=_int_arg("limit") or 250,
    )
    return jsonify({"items": items})

@api_bp.route("/replenishment", methods=["GET"])
@login_required
def api_get_replenishment():
    mode = request.args.get("demand_mode", "configured")
    lookback = _int_arg("lookback_days") or 30
    only_rec = request.args.get("only_recommended", "false").lower() == "true"
    return jsonify(
        calculate_replenishment_plan(
            demand_mode=mode,
            lookback_days=lookback,
            product_id=_int_arg("product_id"),
            only_recommended=only_rec,
        )
    )

@api_bp.route("/replenishment/<int:product_id>/parameters", methods=["PUT"])
@roles_required("admin", "manager")
def api_update_replenishment_params(product_id: int):
    updated = update_replenishment_parameters(product_id, _json_body())
    return jsonify({"item": updated})

@api_bp.route("/replenishment/<int:product_id>/snapshot", methods=["POST"])
@login_required
def api_snapshot_replenishment(product_id: int):
    body = request.get_json(silent=True) or {}
    rec = save_replenishment_snapshot(
        product_id=product_id,
        demand_mode=body.get("demand_mode", "configured"),
        lookback_days=int(body.get("lookback_days", 30)),
    )
    return jsonify({"record": rec}), 201

@api_bp.route("/replenishment/<int:product_id>/create-po", methods=["POST"])
@login_required
def api_create_po_from_replenishment(product_id: int):
    body = request.get_json(silent=True) or {}
    res = create_po_from_replenishment(
        product_id=product_id,
        demand_mode=body.get("demand_mode", "configured"),
        lookback_days=int(body.get("lookback_days", 30)),
        actor=get_current_user(),
    )
    return jsonify(res), 201

@api_bp.route("/alerts", methods=["GET"])
@login_required
def api_list_alerts():
    items = list_alerts(
        status=request.args.get("status"),
        priority=request.args.get("priority"),
        product_id=_int_arg("product_id"),
        search=request.args.get("search"),
    )
    return jsonify({"items": items, "summary": get_alert_summary()})

@api_bp.route("/purchase-orders", methods=["GET"])
@login_required
def api_list_pos():
    return jsonify(
        {
            "items": list_purchase_orders(
                status=request.args.get("status"),
                supplier_id=_int_arg("supplier_id"),
                search=request.args.get("search"),
            )
        }
    )

@api_bp.route("/purchase-orders/<int:po_id>", methods=["GET"])
@login_required
def api_get_po(po_id: int):
    po = get_purchase_order_detail(po_id)
    if not po:
        return jsonify({"error": "Purchase order not found."}), 404
    return jsonify({"item": po})

@api_bp.route("/purchase-orders", methods=["POST"])
@login_required
def api_create_po():
    po = create_purchase_order(_json_body(), actor=get_current_user())
    return jsonify({"item": po}), 201

@api_bp.route("/purchase-orders/<int:po_id>/approve", methods=["POST"])
@roles_required("admin", "manager")
def api_approve_po(po_id: int):
    return jsonify({"item": approve_purchase_order(po_id, actor=get_current_user())})

@api_bp.route("/purchase-orders/<int:po_id>/cancel", methods=["POST"])
@roles_required("admin", "manager")
def api_cancel_po(po_id: int):
    return jsonify({"item": cancel_purchase_order(po_id)})

@api_bp.route("/purchase-orders/<int:po_id>/receive", methods=["POST"])
@login_required
def api_receive_po(po_id: int):
    res = receive_purchase_order(po_id, _json_body(), actor=get_current_user())
    return jsonify(res)

@api_bp.route("/reports/<report_type>", methods=["GET"])
@login_required
def api_get_report(report_type: str):
    report = generate_report(
        report_type=report_type,
        date_from=request.args.get("date_from") or None,
        date_to=request.args.get("date_to") or None,
    )
    if request.args.get("format", "").lower() == "csv":
        csv_text = report_to_csv(report)
        return Response(
            csv_text,
            mimetype="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{report_type}_report.csv"'},
        )
    return jsonify({"report": report, "available_reports": REPORT_TYPES})
