"""HTML view routes for all 12 Inventory Management System modules."""

from __future__ import annotations

from flask import Blueprint, render_template

from services.auth_service import login_required

web_bp = Blueprint("web", __name__)

@web_bp.route("/")
@login_required
def dashboard():
    return render_template("dashboard.html", active_page="dashboard", page_title="Dashboard")

@web_bp.route("/products")
@login_required
def products_page():
    return render_template("products.html", active_page="products", page_title="Product Management")

@web_bp.route("/categories")
@login_required
def categories_page():
    return render_template("categories.html", active_page="categories", page_title="Category Management")

@web_bp.route("/suppliers")
@login_required
def suppliers_page():
    return render_template("suppliers.html", active_page="suppliers", page_title="Supplier Management")

@web_bp.route("/inventory")
@login_required
def inventory_page():
    return render_template("inventory.html", active_page="inventory", page_title="Inventory Management")

@web_bp.route("/stock-in")
@login_required
def stock_in_page():
    return render_template("stock_in.html", active_page="stock_in", page_title="Stock In")

@web_bp.route("/stock-out")
@login_required
def stock_out_page():
    return render_template("stock_out.html", active_page="stock_out", page_title="Stock Out")

@web_bp.route("/replenishment")
@login_required
def replenishment_page():
    return render_template(
        "replenishment.html", active_page="replenishment", page_title="Replenishment Management"
    )

@web_bp.route("/alerts")
@login_required
def alerts_page():
    return render_template("alerts.html", active_page="alerts", page_title="Low Stock Alerts")

@web_bp.route("/purchase-orders")
@login_required
def purchase_orders_page():
    return render_template(
        "purchase_orders.html", active_page="purchase_orders", page_title="Purchase Orders"
    )

@web_bp.route("/transactions")
@login_required
def transactions_page():
    return render_template(
        "transactions.html", active_page="transactions", page_title="Stock Transaction History"
    )

@web_bp.route("/reports")
@login_required
def reports_page():
    return render_template("reports.html", active_page="reports", page_title="Reports & Analytics")
