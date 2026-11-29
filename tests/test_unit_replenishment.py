"""Unit & API tests for Replenishment calculations, Catalog, Stock In/Out, and Reports."""

from __future__ import annotations

import os
import tempfile
import unittest

from app import create_app
from seed_data.seed import seed_if_empty

class BaseIMSTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp_dir.name, "test_ims.db")
        self.app = create_app(
            {
                "TESTING": True,
                "SQLITE_DB_PATH": self.db_path,
                "SKIP_AUTO_SEED": True,
            }
        )
        seed_if_empty(force=True)
        self.client = self.app.test_client()
        self.csrf_token = self._login("admin@ims-ops.local", "AdminOps@352!")

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def _login(self, identifier: str, password: str) -> str:
        me = self.client.get("/api/auth/me")
        csrf = me.get_json()["csrf_token"]
        resp = self.client.post(
            "/api/auth/login",
            json={"identifier": identifier, "password": password},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        return resp.get_json()["csrf_token"]

    def _headers(self) -> dict[str, str]:
        return {"X-CSRF-Token": self.csrf_token}

class TestReplenishmentAndCatalog(BaseIMSTestCase):
    def test_tc01_product_creation_and_tc02_duplicate_sku(self):
        payload = {
            "sku": "UNIT-SKU-01",
            "name": "Industrial Label Printer",
            "category_id": 1,
            "supplier_id": 1,
            "purchase_cost": 110.0,
            "selling_price": 175.0,
            "current_quantity": 25,
            "minimum_stock_level": 8,
            "safety_stock": 10,
            "average_daily_demand": 5,
            "lead_time_days": 4,
            "target_stock_level": 60,
        }
        r1 = self.client.post("/api/products", json=payload, headers=self._headers())
        self.assertEqual(r1.status_code, 201, r1.get_data(as_text=True))
        prod = r1.get_json()["item"]
        self.assertEqual(prod["reorder_point"], 30)
        self.assertEqual(prod["current_quantity"], 25)

        r2 = self.client.post("/api/products", json=payload, headers=self._headers())
        self.assertEqual(r2.status_code, 409)
        self.assertIn("already exists", r2.get_json()["error"].lower())

    def test_tc03_category_safe_delete_and_reassign(self):
        c_new = self.client.post(
            "/api/categories",
            json={"name": "Temporary Category", "description": "Temp"},
            headers=self._headers(),
        )
        self.assertEqual(c_new.status_code, 201)
        temp_id = c_new.get_json()["item"]["id"]

        fail_del = self.client.delete("/api/categories/1", json={}, headers=self._headers())
        self.assertEqual(fail_del.status_code, 409)

        p_resp = self.client.post(
            "/api/products",
            json={
                "sku": "CAT-TEST-1",
                "name": "Cat Test Item",
                "category_id": temp_id,
                "supplier_id": 1,
                "purchase_cost": 10,
                "selling_price": 15,
                "current_quantity": 5,
            },
            headers=self._headers(),
        )
        self.assertEqual(p_resp.status_code, 201)

        blocked = self.client.delete(f"/api/categories/{temp_id}", json={}, headers=self._headers())
        self.assertEqual(blocked.status_code, 409)

        reassigned = self.client.delete(
            f"/api/categories/{temp_id}",
            json={"reassign_to_category_id": 1},
            headers=self._headers(),
        )
        self.assertEqual(reassigned.status_code, 200)
        self.assertEqual(reassigned.get_json()["reassigned_count"], 1)

    def test_tc04_supplier_crud_and_detail(self):
        create = self.client.post(
            "/api/suppliers",
            json={
                "name": "Nordic Hardware Co",
                "contact_person": "Erik Lindqvist",
                "email": "erik@nordic.example.com",
                "phone": "+46 8 555 010",
                "address": "Stockholm",
                "lead_time_days": 6,
                "status": "active",
            },
            headers=self._headers(),
        )
        self.assertEqual(create.status_code, 201)
        sup_id = create.get_json()["item"]["id"]

        upd = self.client.put(
            f"/api/suppliers/{sup_id}",
            json={
                "name": "Nordic Hardware Co",
                "contact_person": "Erik Lindqvist",
                "email": "orders@nordic.example.com",
                "phone": "+46 8 555 010",
                "address": "Stockholm",
                "lead_time_days": 7,
                "status": "active",
            },
            headers=self._headers(),
        )
        self.assertEqual(upd.status_code, 200)
        self.assertEqual(upd.get_json()["item"]["lead_time_days"], 7)

        detail = self.client.get(f"/api/suppliers/{sup_id}")
        self.assertEqual(detail.status_code, 200)
        self.assertIn("products", detail.get_json()["item"])
        self.assertIn("purchase_orders", detail.get_json()["item"])

    def test_tc05_rop_and_tc06_rq_calculations(self):
        prod_res = self.client.post(
            "/api/products",
            json={
                "sku": "CALC-ROP-1",
                "name": "Formula Test Valve",
                "category_id": 5,
                "supplier_id": 3,
                "purchase_cost": 20.0,
                "selling_price": 35.0,
                "current_quantity": 15,
                "minimum_stock_level": 8,
                "safety_stock": 10,
                "average_daily_demand": 5,
                "lead_time_days": 4,
                "target_stock_level": 60,
            },
            headers=self._headers(),
        )
        self.assertEqual(prod_res.status_code, 201)
        pid = prod_res.get_json()["item"]["id"]

        po_res = self.client.post(
            "/api/purchase-orders",
            json={
                "supplier_id": 3,
                "items": [{"product_id": pid, "ordered_quantity": 10, "unit_cost": 20.0}],
            },
            headers=self._headers(),
        )
        self.assertEqual(po_res.status_code, 201)

        rep_res = self.client.get(f"/api/replenishment?product_id={pid}&demand_mode=configured")
        self.assertEqual(rep_res.status_code, 200)
        item = rep_res.get_json()["items"][0]
        self.assertEqual(item["calculated_rop"], 30.0)
        self.assertEqual(item["available_stock"], 15)
        self.assertEqual(item["outstanding_order_qty"], 10)
        self.assertEqual(item["recommended_order_qty"], 35)
        self.assertEqual(item["estimated_cost"], 700.0)

    def test_tc07_all_nine_reports_and_csv_export(self):
        report_keys = [
            "current_inventory",
            "low_stock",
            "out_of_stock",
            "stock_movement",
            "supplier",
            "purchase_order",
            "inventory_valuation",
            "replenishment",
            "product_performance",
        ]
        for key in report_keys:
            r = self.client.get(f"/api/reports/{key}")
            self.assertEqual(r.status_code, 200, f"Report {key} failed")
            data = r.get_json()["report"]
            self.assertEqual(data["report_type"], key)
            self.assertGreater(len(data["columns"]), 0)

        csv_resp = self.client.get("/api/reports/inventory_valuation?format=csv")
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn("text/csv", csv_resp.content_type)
        self.assertIn("SKU,Product Name", csv_resp.get_data(as_text=True))

    def test_tc08_all_12_html_views_render_cleanly(self):
        routes = [
            "/",
            "/products",
            "/categories",
            "/suppliers",
            "/inventory",
            "/stock-in",
            "/stock-out",
            "/replenishment",
            "/alerts",
            "/purchase-orders",
            "/transactions",
            "/reports",
        ]
        for path in routes:
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200, f"Route {path} returned {resp.status_code}")
            html = resp.get_data(as_text=True)
            self.assertIn("OpsStock IMS", html)

        anon = self.app.test_client()
        self.assertEqual(anon.get("/login").status_code, 200)

if __name__ == "__main__":
    unittest.main()
