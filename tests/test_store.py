import http.client
import json
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

import server as app


class StoreFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="saci-test-")
        app.DATA_DIR = Path(cls.temp.name)
        app.UPLOAD_DIR = app.DATA_DIR / "uploads"
        app.DB_PATH = app.DATA_DIR / "test.sqlite3"
        app.COMMUNES_PATH = Path(cls.temp.name) / "communes.json"
        rows = []
        names = {16: "الجزائر الوسطى", 31: "وهران"}
        for code in range(1, 70):
            rows.append({"id": code, "wilaya_code": code, "name_ar": names.get(code, f"بلدية اختبار {code}"), "name": f"Test Commune {code}"})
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
        cls.order_id = None
        cls.login()
        cls.create_product()
        cls.create_delivery_rate()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=3)
        cls.temp.cleanup()

    @classmethod
    def request(cls, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=5)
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
        content_type = response_headers.get("Content-Type", "")
        if raw and content_type.startswith("application/json"):
            data = json.loads(raw.decode("utf-8"))
        else:
            data = raw.decode("utf-8", errors="replace") if raw else ""
        status = response.status
        conn.close()
        return status, data, response_headers

    @classmethod
    def login(cls):
        status, data, headers = cls.request("POST", "/api/admin/login", {
            "username": "testadmin", "password": "A-Strong-Test-Password-2026"
        })
        if status != 200:
            raise RuntimeError(f"Admin login failed in test setup: {status} {data}")
        cls.cookie = headers["Set-Cookie"].split(";", 1)[0]
        cls.csrf = data["csrf_token"]

    @classmethod
    def create_product(cls):
        body = {
            "title": "اختبار ساعة SACI",
            "title_fr": "Montre test SACI",
            "sku": "SACI-TEST-001",
            "category": "ساعات",
            "description": "منتج اختبار لاستخدام الاختبارات المحلية فقط.",
            "price_dzd": 2500,
            "compare_at_price": 3000,
            "cost_price": 1200,
            "stock_on_hand": 5,
            "status": "published",
            "images": [],
            "variants": [],
        }
        status, data, _ = cls.request("POST", "/api/admin/products", body, {"X-CSRF-Token": cls.csrf})
        if status != 201:
            raise RuntimeError(f"Product creation failed in test setup: {status} {data}")
        cls.product_id = data["product"]["id"]

    @classmethod
    def create_delivery_rate(cls):
        status, data, _ = cls.request("POST", "/api/admin/delivery-rates", {
            "wilaya_code": 16, "commune": "", "method": "home", "price_dzd": 500
        }, {"X-CSRF-Token": cls.csrf})
        if status != 201:
            raise RuntimeError(f"Delivery rule creation failed in test setup: {status} {data}")

    def make_order(self, key, quantity=2):
        return self.request("POST", "/api/orders", {
            "customer_name": "عميل الاختبار",
            "phone": "0550123456",
            "wilaya_code": 16,
            "commune": "الجزائر الوسطى",
            "address": "شارع الاختبار، بناية 10",
            "delivery_method": "home",
            "relay_point": "",
            "note": "",
            "idempotency_key": key,
            "items": [{"product_id": self.product_id, "quantity": quantity}],
        }, {"Idempotency-Key": key})

    def test_static_pages_and_assets_are_served(self):
        for path, marker in (("/", "SACI ACCSESOIRE"), ("/admin", "CONTROL PANEL"), ("/assets/store.css", "--ink"), ("/assets/admin.js", "checkSession")):
            status, data, headers = self.request("GET", path)
            self.assertEqual(status, 200, path)
            self.assertIsInstance(data, str)
            self.assertIn(marker, data)
            self.assertNotEqual(headers.get("Content-Type", "").split(";")[0], "application/json")

    def test_health_and_storefront(self):
        status, health, _ = self.request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertTrue(health["ok"])
        status, data, _ = self.request("GET", "/api/storefront")
        self.assertEqual(status, 200)
        product = next(p for p in data["products"] if p["id"] == self.product_id)
        self.assertNotIn("cost_price", product)
        self.assertEqual(len(data["wilayas"]), 69)

    def test_order_reservation_idempotency_no_answer_and_cancel(self):
        key = "test-order-key-000001"
        status, data, _ = self.make_order(key, quantity=2)
        self.assertEqual(status, 201)
        self.assertEqual(data["delivery_dzd"], 500)
        status, duplicate, _ = self.make_order(key, quantity=2)
        self.assertEqual(status, 200)
        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(duplicate["order_number"], data["order_number"])

        status, rows, _ = self.request("GET", "/api/admin/products")
        product = next(p for p in rows["products"] if p["id"] == self.product_id)
        self.assertEqual(product["stock_reserved"], 2)
        self.assertEqual(product["stock_available"], 3)

        status, orders, _ = self.request("GET", "/api/admin/orders")
        order = next(o for o in orders["orders"] if o["order_number"] == data["order_number"])
        self.__class__.order_id = order["id"]

        status, _, _ = self.request("PATCH", f"/api/admin/orders/{order['id']}", {"status": "no_answer"}, {"X-CSRF-Token": self.csrf})
        self.assertEqual(status, 200)
        status, rows, _ = self.request("GET", "/api/admin/products")
        product = next(p for p in rows["products"] if p["id"] == self.product_id)
        self.assertEqual(product["stock_reserved"], 2, "no_answer must retain its reservation")

        status, _, _ = self.request("PATCH", f"/api/admin/orders/{order['id']}", {"status": "cancelled"}, {"X-CSRF-Token": self.csrf})
        self.assertEqual(status, 200)
        status, rows, _ = self.request("GET", "/api/admin/products")
        product = next(p for p in rows["products"] if p["id"] == self.product_id)
        self.assertEqual(product["stock_reserved"], 0, "cancel must release its reservation")
        self.assertEqual(product["stock_on_hand"], 5)

    def test_confirmation_deducts_stock_and_cancel_restores_before_shipping(self):
        key = "test-order-key-000002"
        status, data, _ = self.make_order(key, quantity=3)
        self.assertEqual(status, 201)
        _, orders, _ = self.request("GET", "/api/admin/orders")
        order = next(o for o in orders["orders"] if o["order_number"] == data["order_number"])
        status, _, _ = self.request("PATCH", f"/api/admin/orders/{order['id']}", {"status": "confirmed"}, {"X-CSRF-Token": self.csrf})
        self.assertEqual(status, 200)
        _, rows, _ = self.request("GET", "/api/admin/products")
        product = next(p for p in rows["products"] if p["id"] == self.product_id)
        self.assertEqual(product["stock_reserved"], 0)
        self.assertEqual(product["stock_on_hand"], 2)
        status, _, _ = self.request("PATCH", f"/api/admin/orders/{order['id']}", {"status": "cancelled"}, {"X-CSRF-Token": self.csrf})
        self.assertEqual(status, 200)
        _, rows, _ = self.request("GET", "/api/admin/products")
        product = next(p for p in rows["products"] if p["id"] == self.product_id)
        self.assertEqual(product["stock_on_hand"], 5)

    def test_upload_image_and_delivery_quote(self):
        png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/vCkAAAAASUVORK5CYII="
        status, upload, _ = self.request("POST", "/api/admin/upload", {
            "data_url": "data:image/png;base64," + png
        }, {"X-CSRF-Token": self.csrf})
        self.assertEqual(status, 200)
        self.assertTrue(upload["url"].startswith("/uploads/"))
        self.assertTrue((app.UPLOAD_DIR / upload["url"].rsplit("/",1)[-1]).is_file())
        commune = quote("الجزائر الوسطى")
        status, quote_data, _ = self.request("GET", f"/api/delivery-quote?wilaya_code=16&commune={commune}&method=home")
        self.assertEqual(status, 200)
        self.assertTrue(quote_data["available"])
        self.assertEqual(quote_data["delivery_dzd"], 500)


    def test_quantity_offer_can_make_shipping_free_without_address_or_delivery_rate(self):
        body = {
            "title": "اختبار عرض قطعتين",
            "title_fr": "Offre deux pieces",
            "sku": "SACI-FREE-SHIP-TEST",
            "category": "اختبارات",
            "description": "اختبار داخلي للشحن المجاني.",
            "price_dzd": 2000,
            "stock_on_hand": 6,
            "status": "published",
            "images": [],
            "variants": [],
            "quantity_tiers": [{"min_quantity": 2, "unit_price_dzd": 1600, "free_shipping": True}],
        }
        status, created, _ = self.request("POST", "/api/admin/products", body, {"X-CSRF-Token": self.csrf})
        self.assertEqual(status, 201)
        pid = created["product"]["id"]
        key = "test-free-shipping-order-0001"
        order = {
            "customer_name": "عميل العرض", "phone": "0550123456", "wilaya_code": 31,
            "commune": "وهران", "address": "", "delivery_method": "home",
            "items": [{"product_id": pid, "quantity": 2}], "idempotency_key": key,
        }
        status, result, _ = self.request("POST", "/api/orders", order, {"Idempotency-Key": key})
        self.assertEqual(status, 201, result)
        self.assertEqual(result["subtotal_dzd"], 3200)
        self.assertEqual(result["delivery_dzd"], 0)
        self.assertEqual(result["total_dzd"], 3200)

    def test_telegram_message_has_full_order_and_pending_button(self):
        key = "test-telegram-order-00001"
        status, result, _ = self.make_order(key, quantity=2)
        self.assertEqual(status, 201)
        with app.db() as conn:
            conn.execute("INSERT INTO settings(key,value) VALUES('telegram_bot_token','123456:test-token') ON CONFLICT(key) DO UPDATE SET value=excluded.value")
            conn.execute("INSERT INTO settings(key,value) VALUES('telegram_chat_id','-1001234567890') ON CONFLICT(key) DO UPDATE SET value=excluded.value")
        captured = {}
        class FakeResponse:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, *_): return json.dumps({"ok": True, "result": {"message_id": 77}}).encode()
        def fake_urlopen(request, timeout=15):
            captured["payload"] = json.loads(request.data.decode("utf-8"))
            return FakeResponse()
        from unittest.mock import patch
        with patch.object(app.urllib.request, "urlopen", side_effect=fake_urlopen):
            _, rows, _ = self.request("GET", "/api/admin/orders")
            order = next(x for x in rows["orders"] if x["order_number"] == result["order_number"])
            app._send_order_telegram(order["id"])
        self.assertIn("الزبون", captured["payload"]["text"])
        self.assertIn("تفاصيل المنتجات", captured["payload"]["text"])
        buttons = captured["payload"]["reply_markup"]["inline_keyboard"]
        self.assertEqual(buttons[1][0]["callback_data"], f"wait:{order['id']}")
        self.assertIn("يبقى قيد الانتظار", buttons[1][0]["text"])
        self.assertEqual(app._telegram_wait_reply(order["id"]), "الطلب لا يزال قيد الانتظار؛ لم تتغير حالته.")
        with app.db() as conn:
            status_now = conn.execute("SELECT status FROM orders WHERE id=?", (order["id"],)).fetchone()["status"]
        self.assertEqual(status_now, "pending")

    def test_unconfigured_delivery_is_rejected(self):
        body = {
            "customer_name": "عميل الاختبار", "phone": "0550123456", "wilaya_code": 31,
            "commune": "وهران", "address": "عنوان اختبار واضح", "delivery_method": "home",
            "items": [{"product_id": self.product_id, "quantity": 1}],
            "idempotency_key": "test-order-key-000003",
        }
        status, data, _ = self.request("POST", "/api/orders", body, {"Idempotency-Key": body["idempotency_key"]})
        self.assertEqual(status, 409)
        self.assertIn("التوصيل غير مضبوط", data["error"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
