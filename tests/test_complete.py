import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

import server as app


class CompleteStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original_env = {k: os.environ.get(k) for k in (
            "SACI_WA_ACCESS_TOKEN", "SACI_WA_PHONE_NUMBER_ID", "SACI_WA_ADMIN_TO", "SACI_WA_TEMPLATE_NAME"
        )}
        for key in cls.original_env:
            os.environ.pop(key, None)
        cls.temp = tempfile.TemporaryDirectory(prefix="saci-complete-test-")
        app.DATA_DIR = Path(cls.temp.name) / "data"
        app.UPLOAD_DIR = app.DATA_DIR / "uploads"
        app.DB_PATH = app.DATA_DIR / "test.sqlite3"
        app.COMMUNES_PATH = Path(cls.temp.name) / "communes.json"
        rows = []
        names = {16: "الجزائر الوسطى", 31: "وهران"}
        # A structurally valid isolated fixture: 1,541 unique rows covering 69 codes.
        for code in range(1, 70):
            rows.append({"id": code, "wilaya_code": code, "name_ar": names.get(code, f"بلدية اختبار {code}") , "name": f"Test Commune {code}"})
        for row_id in range(70, 1542):
            code = ((row_id - 1) % 69) + 1
            rows.append({"id": row_id, "wilaya_code": code, "name_ar": f"بلدية إضافية {row_id}", "name": f"Extra Commune {row_id}"})
        app.COMMUNES_PATH.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        app.init_db()
        app.setup_admin("testadmin", "A-Strong-Test-Password-2026")
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), app.StoreHandler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.cookie = ""
        cls.csrf = ""
        cls.product_id = None
        cls.color_product_id = None
        cls.login()
        cls.create_product()
        cls.create_color_product()
        cls.create_delivery_rate()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=3)
        cls.temp.cleanup()
        for key, value in cls.original_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    @classmethod
    def request(cls, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=8)
        payload = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        request_headers = {"Content-Type": "application/json"}
        if cls.cookie:
            request_headers["Cookie"] = cls.cookie
        if headers:
            request_headers.update(headers)
        conn.request(method, path, body=payload, headers=request_headers)
        response = conn.getresponse()
        raw = response.read()
        response_headers = dict(response.getheaders())
        data = json.loads(raw.decode("utf-8")) if raw and response_headers.get("Content-Type", "").startswith("application/json") else raw.decode("utf-8", errors="replace")
        status = response.status
        conn.close()
        return status, data, response_headers

    @classmethod
    def login(cls):
        status, data, headers = cls.request("POST", "/api/admin/login", {"username": "testadmin", "password": "A-Strong-Test-Password-2026"})
        if status != 200:
            raise RuntimeError(f"Admin login failed: {status} {data}")
        cls.cookie = headers["Set-Cookie"].split(";", 1)[0]
        cls.csrf = data["csrf_token"]

    @classmethod
    def create_product(cls):
        body = {"title": "اختبار حامل هاتف", "sku": "SACI-COMP-001", "category": "إكسسوارات الهاتف", "description": "منتج للاختبارات فقط", "price_dzd": 2000, "stock_on_hand": 20, "status": "published", "images": [], "variants": []}
        status, data, _ = cls.request("POST", "/api/admin/products", body, {"X-CSRF-Token": cls.csrf})
        if status != 201:
            raise RuntimeError(f"Product creation failed: {status} {data}")
        cls.product_id = data["product"]["id"]

    @classmethod
    def create_color_product(cls):
        body = {"title": "سماعة متعددة الألوان", "sku": "SACI-COMP-COL", "category": "إكسسوارات الهاتف", "description": "منتج اختبار بخيارات ألوان", "price_dzd": 3500, "stock_on_hand": 12, "status": "published", "images": [], "variants": [
            {"type": "color", "name": "أسود", "hex": "#111111"}, {"type": "color", "name": "أبيض", "hex": "#FFFFFF"}
        ]}
        status, data, _ = cls.request("POST", "/api/admin/products", body, {"X-CSRF-Token": cls.csrf})
        if status != 201:
            raise RuntimeError(f"Colour product creation failed: {status} {data}")
        cls.color_product_id = data["product"]["id"]

    @classmethod
    def create_delivery_rate(cls):
        status, data, _ = cls.request("POST", "/api/admin/delivery-rates", {"wilaya_code": 16, "commune": "", "method": "home", "price_dzd": 500}, {"X-CSRF-Token": cls.csrf})
        if status != 201:
            raise RuntimeError(f"Delivery rate creation failed: {status} {data}")

    def make_order(self, key, items=None):
        body = {"customer_name": "عميل الاختبار", "phone": "0550123456", "wilaya_code": 16, "commune": "الجزائر الوسطى", "address": "شارع الاختبار بناية 10", "delivery_method": "home", "note": "", "idempotency_key": key, "items": items or [{"product_id": self.product_id, "quantity": 2}]}
        return self.request("POST", "/api/orders", body, {"Idempotency-Key": key})

    def test_health_storefront_and_admin_diagnostics(self):
        status, health, _ = self.request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertTrue(health["ok"])
        status, store, _ = self.request("GET", "/api/storefront")
        self.assertEqual(status, 200)
        self.assertEqual(len(store["wilayas"]), 69)
        status, diagnostics, _ = self.request("GET", "/api/admin/diagnostics")
        self.assertEqual(status, 200)
        self.assertEqual(diagnostics["database"], "connected")
        self.assertEqual(diagnostics["integrity"], "ok")

    def test_orders_appear_in_dashboard_and_notifications_ledger(self):
        status, result, _ = self.make_order("complete-order-key-000001")
        self.assertEqual(status, 201, result)
        self.assertIn("order_number", result)
        deadline = time.time() + 3
        notifications = {}
        while time.time() < deadline:
            status, notifications, _ = self.request("GET", "/api/admin/whatsapp-notifications")
            if notifications.get("notifications"):
                status_ = notifications["notifications"][0]["status"]
                if status_ != "queued":
                    break
            time.sleep(0.05)
        self.assertEqual(status, 200)
        self.assertTrue(notifications["notifications"])
        self.assertEqual(notifications["notifications"][0]["status"], "not_configured")
        status, orders, _ = self.request("GET", "/api/admin/orders")
        self.assertEqual(status, 200)
        self.assertTrue(any(o["order_number"] == result["order_number"] for o in orders["orders"]))
        status, dash, _ = self.request("GET", "/api/admin/dashboard")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(dash["orders_total"], 1)
        self.assertGreaterEqual(dash["orders_today"], 1)

    def test_colour_validation_and_distinct_colour_lines(self):
        wrong = [{"product_id": self.color_product_id, "quantity": 1}]
        status, data, _ = self.make_order("complete-order-key-000002", wrong)
        self.assertEqual(status, 400)
        self.assertIn("اختر لون", data["error"])
        bad_colour = [{"product_id": self.color_product_id, "quantity": 1, "variant": "أحمر"}]
        status, data, _ = self.make_order("complete-order-key-000003", bad_colour)
        self.assertEqual(status, 409)
        self.assertIn("اللون المختار", data["error"])
        good = [{"product_id": self.color_product_id, "quantity": 1, "variant": "أسود"}, {"product_id": self.color_product_id, "quantity": 2, "variant": "أبيض"}]
        status, result, _ = self.make_order("complete-order-key-000004", good)
        self.assertEqual(status, 201, result)
        status, orders, _ = self.request("GET", "/api/admin/orders")
        order = next(o for o in orders["orders"] if o["order_number"] == result["order_number"])
        self.assertEqual(len(order["items"]), 2)
        self.assertEqual({x["variant"] for x in order["items"]}, {"أسود", "أبيض"})

    def test_reviews_are_received_approved_and_public(self):
        service = {"kind": "service", "customer_name": "زبون سعيد", "rating": 5, "comment": "تعامل ممتاز وتوصيل سريع"}
        status, result, _ = self.request("POST", "/api/reviews", service)
        self.assertEqual(status, 201, result)
        product = {"kind": "product", "product_id": self.product_id, "customer_name": "مشتري", "rating": 4, "comment": "جودة المنتج جيدة جداً"}
        status, product_result, _ = self.request("POST", "/api/reviews", product)
        self.assertEqual(status, 201, product_result)
        status, rows, _ = self.request("GET", "/api/admin/reviews")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(len(rows["reviews"]), 2)
        for rid in (result["review_id"], product_result["review_id"]):
            status, _, _ = self.request("PATCH", f"/api/admin/reviews/{rid}", {"status": "published"}, {"X-CSRF-Token": self.csrf})
            self.assertEqual(status, 200)
        status, public_service, _ = self.request("GET", "/api/reviews?type=service")
        self.assertEqual(status, 200)
        self.assertTrue(any(r["customer_name"] == "زبون سعيد" for r in public_service["reviews"]))
        status, public_product, _ = self.request("GET", f"/api/reviews?product_id={self.product_id}")
        self.assertTrue(any(r["customer_name"] == "مشتري" for r in public_product["reviews"]))

    def test_category_counts_and_edit(self):
        status, created, _ = self.request("POST", "/api/admin/categories", {"name": "حاملات الهاتف"}, {"X-CSRF-Token": self.csrf})
        self.assertEqual(status, 201, created)
        category_id = created["category"]["id"]
        product = {"title": "حامل سيارة", "sku": "SACI-COMP-CAT", "category": "حاملات الهاتف", "price_dzd": 1300, "stock_on_hand": 2, "status": "published", "images": [], "variants": []}
        status, new_product, _ = self.request("POST", "/api/admin/products", product, {"X-CSRF-Token": self.csrf})
        self.assertEqual(status, 201, new_product)
        status, categories, _ = self.request("GET", "/api/admin/categories")
        row = next(c for c in categories["categories"] if c["id"] == category_id)
        self.assertEqual(row["product_count"], 1)
        self.assertEqual(row["published_count"], 1)
        status, changed, _ = self.request("PATCH", f"/api/admin/categories/{category_id}", {"name": "حاملات السيارات", "active": True}, {"X-CSRF-Token": self.csrf})
        self.assertEqual(status, 200, changed)
        status, products, _ = self.request("GET", "/api/admin/products")
        p = next(p for p in products["products"] if p["id"] == new_product["product"]["id"])
        self.assertEqual(p["category"], "حاملات السيارات")

    def test_invalid_colour_definition_is_rejected(self):
        body = {"title": "منتج لون خاطئ", "sku": "SACI-COMP-BAD", "category": "إكسسوارات الهاتف", "price_dzd": 1000, "stock_on_hand": 1, "status": "draft", "images": [], "variants": [{"type": "color", "name": "أحمر", "hex": "red"}]}
        status, data, _ = self.request("POST", "/api/admin/products", body, {"X-CSRF-Token": self.csrf})
        self.assertEqual(status, 400)
        self.assertIn("رمز اللون", data["error"])

    def test_whatsapp_cloud_api_sender_with_mocked_meta_response(self):
        # Do not send a real WhatsApp message from the test suite.
        import io
        from unittest.mock import patch
        status, result, _ = self.make_order("complete-order-key-000005")
        self.assertEqual(status, 201, result)
        status, notification_data, _ = self.request("GET", "/api/admin/whatsapp-notifications")
        row = next(n for n in notification_data["notifications"] if n["order_number"] == result["order_number"])
        order_id = row["order_id"]
        os.environ["SACI_WA_ACCESS_TOKEN"] = "unit-test-token"
        os.environ["SACI_WA_PHONE_NUMBER_ID"] = "123456789"
        os.environ["SACI_WA_ADMIN_TO"] = "213550000000"
        os.environ["SACI_WA_TEMPLATE_NAME"] = "saci_new_order"

        class FakeResponse:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, _limit): return b'{"messages":[{"id":"wamid.unit-test"}]}'

        with patch.object(app.urllib.request, "urlopen", return_value=FakeResponse()) as mocked:
            app._send_order_whatsapp(order_id)
        self.assertTrue(mocked.called)
        request = mocked.call_args.args[0]
        self.assertIn("/v27.0/123456789/messages", request.full_url)
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["template"]["name"], "saci_new_order")
        self.assertEqual(len(payload["template"]["components"][0]["parameters"]), 6)
        status, updated, _ = self.request("GET", "/api/admin/whatsapp-notifications")
        sent = next(n for n in updated["notifications"] if n["order_id"] == order_id)
        self.assertEqual(sent["status"], "sent")
        self.assertEqual(sent["message_id"], "wamid.unit-test")
        for key in ("SACI_WA_ACCESS_TOKEN", "SACI_WA_PHONE_NUMBER_ID", "SACI_WA_ADMIN_TO", "SACI_WA_TEMPLATE_NAME"):
            os.environ.pop(key, None)


if __name__ == "__main__":
    unittest.main(verbosity=2)
