"""Security, validation, negative stock, RBAC, and CSRF tests."""

from __future__ import annotations

import unittest

from tests.test_unit_replenishment import BaseIMSTestCase

class TestSecurityAndValidation(BaseIMSTestCase):
    def test_negative_stock_and_invalid_quantities_blocked(self):
        r_out_zero_stock = self.client.post(
            "/api/stock/out",
            json={"product_id": 5, "quantity": 1, "reason": "Sale"},
            headers=self._headers(),
        )
        self.assertEqual(r_out_zero_stock.status_code, 400)
        self.assertIn("insufficient available stock", r_out_zero_stock.get_json()["error"].lower())

        r_neg = self.client.post(
            "/api/stock/in",
            json={"product_id": 1, "quantity": -5},
            headers=self._headers(),
        )
        self.assertEqual(r_neg.status_code, 400)

        r_zero = self.client.post(
            "/api/stock/out",
            json={"product_id": 1, "quantity": 0, "reason": "Sale"},
            headers=self._headers(),
        )
        self.assertEqual(r_zero.status_code, 400)

    def test_product_deletion_blocked_when_transactions_exist(self):
        r_del = self.client.delete("/api/products/1", headers=self._headers())
        self.assertEqual(r_del.status_code, 409)
        self.assertIn("cannot delete", r_del.get_json()["error"].lower())

    def test_csrf_and_auth_and_rbac_enforcement(self):
        r_no_csrf = self.client.post(
            "/api/categories",
            json={"name": "Unauthorized CSRF Cat"},
        )
        self.assertEqual(r_no_csrf.status_code, 403)

        anon_client = self.app.test_client()
        r_anon = anon_client.get("/api/products")
        self.assertEqual(r_anon.status_code, 401)

        me = anon_client.get("/api/auth/me").get_json()
        staff_login = anon_client.post(
            "/api/auth/login",
            json={"identifier": "staff@ims-ops.local", "password": "StaffOps@352!"},
            headers={"X-CSRF-Token": me["csrf_token"]},
        )
        self.assertEqual(staff_login.status_code, 200)
        staff_csrf = staff_login.get_json()["csrf_token"]

        r_adj = anon_client.post(
            "/api/inventory/adjust",
            json={"product_id": 1, "new_quantity": 99, "reason": "Unauthorized attempt"},
            headers={"X-CSRF-Token": staff_csrf},
        )
        self.assertEqual(r_adj.status_code, 403)

    def test_cannot_receive_unapproved_or_over_ordered_po(self):
        po3 = self.client.get("/api/purchase-orders/3").get_json()["item"]
        self.assertEqual(po3["status"], "Pending")
        item_id = po3["items"][0]["id"]

        r_pending = self.client.post(
            "/api/purchase-orders/3/receive",
            json={"items": [{"item_id": item_id, "quantity": 1}]},
            headers=self._headers(),
        )
        self.assertEqual(r_pending.status_code, 400)
        self.assertIn("approve", r_pending.get_json()["error"].lower())

        po2 = self.client.get("/api/purchase-orders/2").get_json()["item"]
        po2_item_id = po2["items"][0]["id"]
        r_over = self.client.post(
            "/api/purchase-orders/2/receive",
            json={"items": [{"item_id": po2_item_id, "quantity": 31}]},
            headers=self._headers(),
        )
        self.assertEqual(r_over.status_code, 400)
        self.assertIn("remaining", r_over.get_json()["error"].lower())

if __name__ == "__main__":
    unittest.main()
