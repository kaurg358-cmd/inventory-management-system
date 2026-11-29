"""End-to-end integration tests for Closed-Loop Workflow, PO Receipts, Alerts & Persistence."""

from __future__ import annotations

import os
import tempfile
import unittest

from app import create_app
from seed_data.seed import seed_if_empty
from tests.test_unit_replenishment import BaseIMSTestCase

class TestClosedLoopIntegration(BaseIMSTestCase):
    def test_mandatory_12_step_closed_loop_workflow(self):
        p_resp = self.client.post(
            "/api/products",
            json={
                "sku": "LOOP-9001",
                "name": "Closed-Loop Thermal Printer",
                "category_id": 1,
                "supplier_id": 1,
                "purchase_cost": 80.0,
                "selling_price": 140.0,
                "current_quantity": 40,
                "minimum_stock_level": 10,
                "safety_stock": 8,
                "average_daily_demand": 4.0,
                "lead_time_days": 3,
                "target_stock_level": 50,
            },
            headers=self._headers(),
        )
        self.assertEqual(p_resp.status_code, 201)
        product = p_resp.get_json()["item"]
        pid = product["id"]
        self.assertEqual(product["reorder_point"], 20)
        self.assertEqual(product["available_quantity"], 40)

        dash_before = self.client.get("/api/dashboard").get_json()["kpis"]

        so_resp = self.client.post(
            "/api/stock/out",
            json={
                "product_id": pid,
                "quantity": 25,
                "reason": "Customer Order",
                "reference_doc": "ORD-LOOP-1",
            },
            headers=self._headers(),
        )
        self.assertEqual(so_resp.status_code, 201)
        self.assertEqual(so_resp.get_json()["updated_quantity"], 15)
        self.assertIsNotNone(so_resp.get_json()["alert"])
        self.assertEqual(so_resp.get_json()["alert"]["alert_type"], "REORDER_REQUIRED")

        rep1 = self.client.get(f"/api/replenishment?product_id={pid}").get_json()["items"][0]
        self.assertEqual(rep1["calculated_rop"], 20.0)
        self.assertEqual(rep1["available_stock"], 15)
        self.assertEqual(rep1["recommended_order_qty"], 35)
        self.assertEqual(rep1["recommendation_status"], "Reorder Now")

        po_gen = self.client.post(
            f"/api/replenishment/{pid}/create-po",
            json={"demand_mode": "configured", "lookback_days": 30},
            headers=self._headers(),
        )
        self.assertEqual(po_gen.status_code, 201)
        po_id = po_gen.get_json()["purchase_order"]["id"]
        self.assertEqual(po_gen.get_json()["recommended_qty"], 35)

        rep_mid = self.client.get(f"/api/replenishment?product_id={pid}").get_json()["items"][0]
        self.assertEqual(rep_mid["outstanding_order_qty"], 35)
        self.assertEqual(rep_mid["recommended_order_qty"], 0)
        self.assertEqual(rep_mid["recommendation_status"], "Covered by Open PO")

        app_resp = self.client.post(f"/api/purchase-orders/{po_id}/approve", json={}, headers=self._headers())
        self.assertEqual(app_resp.status_code, 200)
        self.assertEqual(app_resp.get_json()["item"]["status"], "Approved")

        po_detail = self.client.get(f"/api/purchase-orders/{po_id}").get_json()["item"]
        po_item_id = po_detail["items"][0]["id"]

        rcv_partial = self.client.post(
            f"/api/purchase-orders/{po_id}/receive",
            json={
                "receipt_reference": "GRN-LOOP-PART-1",
                "items": [{"item_id": po_item_id, "quantity": 20}],
            },
            headers=self._headers(),
        )
        self.assertEqual(rcv_partial.status_code, 200)
        self.assertEqual(rcv_partial.get_json()["purchase_order"]["status"], "Partially Received")

        dup_rcv = self.client.post(
            f"/api/purchase-orders/{po_id}/receive",
            json={
                "receipt_reference": "GRN-LOOP-PART-1",
                "items": [{"item_id": po_item_id, "quantity": 15}],
            },
            headers=self._headers(),
        )
        self.assertEqual(dup_rcv.status_code, 400)
        self.assertIn("duplicate", dup_rcv.get_json()["error"].lower())

        rcv_final = self.client.post(
            f"/api/purchase-orders/{po_id}/receive",
            json={
                "receipt_reference": "GRN-LOOP-FINAL-2",
                "items": [{"item_id": po_item_id, "quantity": 15}],
            },
            headers=self._headers(),
        )
        self.assertEqual(rcv_final.status_code, 200)
        self.assertEqual(rcv_final.get_json()["purchase_order"]["status"], "Completed")

        prod_after = self.client.get(f"/api/products/{pid}").get_json()["item"]
        self.assertEqual(prod_after["available_quantity"], 50)
        self.assertEqual(prod_after["stock_status"], "Healthy")

        active_alerts = self.client.get(f"/api/alerts?product_id={pid}&status=ACTIVE").get_json()["items"]
        self.assertEqual(len(active_alerts), 0)
        resolved_alerts = self.client.get(f"/api/alerts?product_id={pid}&status=RESOLVED").get_json()["items"]
        self.assertGreaterEqual(len(resolved_alerts), 1)

        rep_after = self.client.get(f"/api/replenishment?product_id={pid}").get_json()["items"][0]
        self.assertEqual(rep_after["available_stock"], 50)
        self.assertEqual(rep_after["outstanding_order_qty"], 0)
        self.assertEqual(rep_after["recommended_order_qty"], 0)
        self.assertEqual(rep_after["recommendation_status"], "Sufficient")

        dash_after = self.client.get("/api/dashboard").get_json()["kpis"]
        self.assertEqual(
            dash_after["total_inventory_quantity"],
            dash_before["total_inventory_quantity"] + 10,
        )

        tx_hist = self.client.get(f"/api/transactions?product_id={pid}").get_json()["items"]
        tx_types = [t["transaction_type"] for t in tx_hist]
        self.assertIn("STOCK_IN", tx_types)
        self.assertIn("STOCK_OUT", tx_types)
        self.assertEqual(tx_types.count("PURCHASE_RECEIPT"), 2)

        rep_report = self.client.get("/api/reports/stock_movement").get_json()["report"]
        refs = [r["reference_no"] for r in rep_report["rows"]]
        self.assertTrue(any("GRN-LOOP-FINAL-2" in ref for ref in refs))

    def test_stock_in_and_database_persistence_across_app_restart(self):
        si = self.client.post(
            "/api/stock/in",
            json={"product_id": 1, "quantity": 12, "purchase_reference": "PERSIST-CHK-1"},
            headers=self._headers(),
        )
        self.assertEqual(si.status_code, 201)
        expected_qty = si.get_json()["updated_quantity"]

        fresh_app = create_app({"TESTING": True, "SQLITE_DB_PATH": self.db_path})
        fresh_client = fresh_app.test_client()
        me = fresh_client.get("/api/auth/me").get_json()
        login = fresh_client.post(
            "/api/auth/login",
            json={"identifier": "admin@ims-ops.local", "password": "AdminOps@352!"},
            headers={"X-CSRF-Token": me["csrf_token"]},
        )
        self.assertEqual(login.status_code, 200)
        prod = fresh_client.get("/api/products/1").get_json()["item"]
        self.assertEqual(prod["current_quantity"], expected_qty)

if __name__ == "__main__":
    unittest.main()
