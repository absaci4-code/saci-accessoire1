from __future__ import annotations

import base64
from contextlib import contextmanager
import binascii
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
import unicodedata
import uuid
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

BASE_DIR = Path(__file__).resolve().parent

def load_local_env_file() -> None:
    """Load local WhatsApp credentials without requiring python-dotenv."""
    env_file = BASE_DIR / "whatsapp.env"
    if not env_file.is_file():
        return
    try:
        for raw_line in env_file.read_text(encoding="utf-8-sig").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key, value = key.strip(), value.strip().strip('"').strip("'")
            if key.startswith("SACI_WA_") and value and key not in os.environ:
                os.environ[key] = value
    except OSError as exc:
        print(f"WhatsApp config file could not be read: {exc}", file=sys.stderr)

load_local_env_file()

DATA_DIR = (BASE_DIR / "data").resolve()
UPLOAD_DIR = DATA_DIR / "uploads"
DB_PATH = DATA_DIR / "store.sqlite3"
COMMUNES_PATH = BASE_DIR / "assets" / "communes.json"
HOST = os.environ.get("SACI_HOST", "127.0.0.1")
PORT = int(os.environ.get("SACI_PORT", "3000"))
HTTPS_MODE = os.environ.get("SACI_HTTPS", "0") == "1"
MAX_BODY = 6 * 1024 * 1024
SESSION_SECONDS = 12 * 60 * 60

WILAYAS = [
    (1, "أدرار", "Adrar"), (2, "الشلف", "Chlef"), (3, "الأغواط", "Laghouat"),
    (4, "أم البواقي", "Oum El Bouaghi"), (5, "باتنة", "Batna"), (6, "بجاية", "Bejaia"),
    (7, "بسكرة", "Biskra"), (8, "بشار", "Bechar"), (9, "البليدة", "Blida"),
    (10, "البويرة", "Bouira"), (11, "تمنراست", "Tamanrasset"), (12, "تبسة", "Tebessa"),
    (13, "تلمسان", "Tlemcen"), (14, "تيارت", "Tiaret"), (15, "تيزي وزو", "Tizi Ouzou"),
    (16, "الجزائر", "Alger"), (17, "الجلفة", "Djelfa"), (18, "جيجل", "Jijel"),
    (19, "سطيف", "Setif"), (20, "سعيدة", "Saida"), (21, "سكيكدة", "Skikda"),
    (22, "سيدي بلعباس", "Sidi Bel Abbes"), (23, "عنابة", "Annaba"), (24, "قالمة", "Guelma"),
    (25, "قسنطينة", "Constantine"), (26, "المدية", "Medea"), (27, "مستغانم", "Mostaganem"),
    (28, "المسيلة", "M'Sila"), (29, "معسكر", "Mascara"), (30, "ورقلة", "Ouargla"),
    (31, "وهران", "Oran"), (32, "البيض", "El Bayadh"), (33, "إليزي", "Illizi"),
    (34, "برج بوعريريج", "Bordj Bou Arreridj"), (35, "بومرداس", "Boumerdes"),
    (36, "الطارف", "El Tarf"), (37, "تندوف", "Tindouf"), (38, "تيسمسيلت", "Tissemsilt"),
    (39, "الوادي", "El Oued"), (40, "خنشلة", "Khenchela"), (41, "سوق أهراس", "Souk Ahras"),
    (42, "تيبازة", "Tipaza"), (43, "ميلة", "Mila"), (44, "عين الدفلى", "Ain Defla"),
    (45, "النعامة", "Naama"), (46, "عين تموشنت", "Ain Temouchent"), (47, "غرداية", "Ghardaia"),
    (48, "غليزان", "Relizane"), (49, "تيميمون", "Timimoun"), (50, "برج باجي مختار", "Bordj Badji Mokhtar"),
    (51, "أولاد جلال", "Ouled Djellal"), (52, "بني عباس", "Beni Abbes"), (53, "عين صالح", "In Salah"),
    (54, "عين قزام", "In Guezzam"), (55, "تقرت", "Touggourt"), (56, "جانت", "Djanet"),
    (57, "المغير", "El Meghaier"), (58, "المنيعة", "El Meniaa"),
    (59, "أفلو", "Aflou"), (60, "بريكة", "Barika"), (61, "القنطرة", "El Kantara"),
    (62, "بئر العاتر", "Bir El Ater"), (63, "العريشة", "El Aricha"),
    (64, "قصر الشلالة", "Ksar Chellala"), (65, "عين وسارة", "Ain Oussera"),
    (66, "مسعد", "Messaad"), (67, "قصر البخاري", "Ksar El Boukhari"),
    (68, "بوسعادة", "Bou Saada"), (69, "الأبيض سيدي الشيخ", "El Abiodh Sidi Cheikh"),
]

CATEGORIES = [
    "إكسسوارات الهاتف", "الشواحن", "الكابلات والأسلاك", "السماعات", "حماية الهاتف",
    "حوامل الهاتف", "الساعات الذكية", "إكسسوارات الكمبيوتر", "أجهزة إلكترونية صغيرة",
    "ساعات", "حقائب ومحافظ", "مجوهرات وإكسسوارات", "إكسسوارات رجالية",
    "إكسسوارات نسائية", "نظارات", "هدايا", "أخرى",
]

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS wilayas (
    code INTEGER PRIMARY KEY,
    name_ar TEXT NOT NULL,
    name_fr TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS admin_users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    sid_hash TEXT PRIMARY KEY,
    admin_id INTEGER NOT NULL REFERENCES admin_users(id) ON DELETE CASCADE,
    csrf_token TEXT NOT NULL,
    expires_at INTEGER NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS login_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ip TEXT NOT NULL,
    attempted_at INTEGER NOT NULL,
    success INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sku TEXT NOT NULL UNIQUE,
    slug TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    title_fr TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL,
    price_dzd INTEGER NOT NULL CHECK(price_dzd >= 0),
    compare_at_price INTEGER,
    cost_price INTEGER,
    stock_on_hand INTEGER NOT NULL DEFAULT 0 CHECK(stock_on_hand >= 0),
    stock_reserved INTEGER NOT NULL DEFAULT 0 CHECK(stock_reserved >= 0),
    images_json TEXT NOT NULL DEFAULT '[]',
    variants_json TEXT NOT NULL DEFAULT '[]',
    quantity_tiers_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','published','archived')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_products_status ON products(status);
CREATE TABLE IF NOT EXISTS delivery_rates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    wilaya_code INTEGER NOT NULL REFERENCES wilayas(code),
    commune TEXT NOT NULL DEFAULT '',
    method TEXT NOT NULL CHECK(method IN ('home','relay')),
    price_dzd INTEGER NOT NULL CHECK(price_dzd >= 0),
    active INTEGER NOT NULL DEFAULT 1,
    UNIQUE(wilaya_code, commune, method)
);
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_number TEXT NOT NULL UNIQUE,
    idempotency_key TEXT NOT NULL UNIQUE,
    customer_name TEXT NOT NULL,
    phone TEXT NOT NULL,
    wilaya_code INTEGER NOT NULL REFERENCES wilayas(code),
    wilaya_name TEXT NOT NULL,
    commune TEXT NOT NULL,
    address TEXT NOT NULL DEFAULT '',
    delivery_method TEXT NOT NULL CHECK(delivery_method IN ('home','relay')),
    relay_point TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    items_json TEXT NOT NULL,
    subtotal_dzd INTEGER NOT NULL,
    delivery_dzd INTEGER NOT NULL,
    total_dzd INTEGER NOT NULL,
    discount_dzd INTEGER NOT NULL DEFAULT 0,
    promo_code TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_orders_status_created ON orders(status, created_at DESC);
CREATE TABLE IF NOT EXISTS inventory_movements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL REFERENCES products(id),
    order_id INTEGER REFERENCES orders(id),
    movement_type TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS packs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    price_dzd INTEGER NOT NULL CHECK(price_dzd >= 0),
    image_url TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'published' CHECK(status IN ('published','hidden')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pack_items (
    pack_id INTEGER NOT NULL REFERENCES packs(id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES products(id),
    position INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(pack_id, product_id)
);
CREATE TABLE IF NOT EXISTS promo_codes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    discount_type TEXT NOT NULL CHECK(discount_type IN ('percent','fixed')),
    discount_value INTEGER NOT NULL CHECK(discount_value > 0),
    min_subtotal_dzd INTEGER NOT NULL DEFAULT 0,
    starts_at TEXT NOT NULL DEFAULT '',
    ends_at TEXT NOT NULL DEFAULT '',
    max_uses INTEGER,
    uses_count INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK(kind IN ('product','service')),
    product_id INTEGER REFERENCES products(id) ON DELETE CASCADE,
    customer_name TEXT NOT NULL,
    rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
    comment TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','published','rejected')),
    client_ip TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK((kind='product' AND product_id IS NOT NULL) OR (kind='service' AND product_id IS NULL))
);
CREATE INDEX IF NOT EXISTS idx_reviews_product_status ON reviews(product_id,status,created_at DESC);
CREATE INDEX IF NOT EXISTS idx_reviews_kind_status ON reviews(kind,status,created_at DESC);
CREATE TABLE IF NOT EXISTS whatsapp_notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL UNIQUE REFERENCES orders(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','sent','failed','not_configured')),
    message_id TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    attempted_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_wa_notifications_created ON whatsapp_notifications(created_at DESC);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA busy_timeout = 15000")
        yield conn
        if conn.in_transaction:
            conn.commit()
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with db() as conn:
        conn.executescript(SCHEMA)
        # Safe, additive migrations for stores created by earlier releases.
        existing = {r[1] for r in conn.execute("PRAGMA table_info(products)")}
        if "quantity_tiers_json" not in existing:
            conn.execute("ALTER TABLE products ADD COLUMN quantity_tiers_json TEXT NOT NULL DEFAULT '[]'")
        existing_orders = {r[1] for r in conn.execute("PRAGMA table_info(orders)")}
        if "discount_dzd" not in existing_orders:
            conn.execute("ALTER TABLE orders ADD COLUMN discount_dzd INTEGER NOT NULL DEFAULT 0")
        if "promo_code" not in existing_orders:
            conn.execute("ALTER TABLE orders ADD COLUMN promo_code TEXT NOT NULL DEFAULT ''")
        # Keep older databases usable while adding the operational notification ledger.
        conn.execute("CREATE TABLE IF NOT EXISTS whatsapp_notifications (id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL UNIQUE REFERENCES orders(id) ON DELETE CASCADE, status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','sent','failed','not_configured')), message_id TEXT NOT NULL DEFAULT '', error_message TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, attempted_at TEXT NOT NULL DEFAULT '')")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_wa_notifications_created ON whatsapp_notifications(created_at DESC)")
        conn.executemany(
            "INSERT OR IGNORE INTO wilayas(code,name_ar,name_fr) VALUES(?,?,?)", WILAYAS
        )
        conn.executemany("INSERT OR IGNORE INTO categories(name) VALUES(?)", [(x,) for x in CATEGORIES])
        defaults = {
            "store_name": "SACI ACCSESOIRE",
            "tagline": "تفاصيل صغيرة تصنع فرقاً كبيراً",
            "hero_title": "اكتشف إكسسواراتك بأسلوب مختلف",
            "hero_subtitle": "اختيارات أنيقة، تفاصيل مدروسة، وطلب سهل أينما كنت في الجزائر.",
            "phone": "",
            "whatsapp": "",
            "instagram": "",
            "shipping_note": "تُعرض تكلفة التوصيل قبل تأكيد الطلب.",
        }
        conn.executemany("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", defaults.items())


def setting_map(conn: sqlite3.Connection) -> dict:
    return {r["key"]: r["value"] for r in conn.execute("SELECT key,value FROM settings")}


def clean_text(value, limit=5000) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if len(text) > limit:
        raise ValueError("النص أطول من الحد المسموح.")
    return text


def money(value, nullable=False):
    if value in (None, "") and nullable:
        return None
    if isinstance(value, bool):
        raise ValueError("قيمة السعر غير صالحة.")
    try:
        amount = int(str(value).replace(" ", "").replace(",", ""))
    except (ValueError, TypeError):
        raise ValueError("أدخل السعر بالدينار كعدد صحيح.")
    if amount < 0 or amount > 2_000_000_000:
        raise ValueError("السعر خارج النطاق المسموح.")
    return amount


def positive_int(value, label="الكمية", allow_zero=False):
    try:
        number = int(value)
    except (ValueError, TypeError):
        raise ValueError(f"{label} غير صالحة.")
    if number < (0 if allow_zero else 1) or number > 100000:
        raise ValueError(f"{label} خارج النطاق المسموح.")
    return number


def normalize_whatsapp(value: str) -> str:
    raw = re.sub(r"\D", "", clean_text(value, 40))
    if raw.startswith("00213"):
        raw = raw[2:]
    elif raw.startswith("0"):
        raw = "213" + raw[1:]
    if not re.fullmatch(r"213[567]\d{8}", raw):
        raise ApiError("أدخل رقم WhatsApp جزائرياً بصيغة 2135xxxxxxxx أو 05xxxxxxxx.")
    return raw


def normalize_phone(value: str) -> str:
    raw = re.sub(r"[\s().-]", "", clean_text(value, 40))
    if raw.startswith("+213"):
        raw = "0" + raw[4:]
    elif raw.startswith("00213"):
        raw = "0" + raw[5:]
    if not re.fullmatch(r"0[567]\d{8}", raw):
        raise ValueError("أدخل رقم هاتف جزائرياً صحيحاً يبدأ بـ 05 أو 06 أو 07.")
    return raw


def normalize_key(value: str) -> str:
    value = unicodedata.normalize("NFKC", clean_text(value, 100)).casefold()
    value = re.sub(r"\s+", " ", value)
    return value

def load_commune_dataset() -> list[dict]:
    """Load the bundled, law-aligned 69-wilaya / 1,541-commune dataset."""
    try:
        with COMMUNES_PATH.open("r", encoding="utf-8") as handle:
            rows = json.load(handle)
    except FileNotFoundError:
        raise ApiError("قاعدة البلديات غير مثبتة. أعد تشغيل مثبت تحديث SACI مع اتصال بالإنترنت.", 503)
    except (OSError, json.JSONDecodeError):
        raise ApiError("تعذر قراءة قاعدة البلديات. أعد تثبيت تحديث SACI.", 503)
    if not isinstance(rows, list) or len(rows) != 1541:
        raise ApiError("قاعدة البلديات غير مكتملة؛ يجب أن تحتوي على 1541 بلدية.", 503)
    try:
        codes = {int(row.get("wilaya_code", 0)) for row in rows}
        ids = {int(row.get("id", 0)) for row in rows}
    except (AttributeError, TypeError, ValueError):
        raise ApiError("قاعدة البلديات تحتوي على سجلات غير صالحة.", 503)
    if codes != set(range(1, 70)) or len(ids) != 1541 or 0 in ids:
        raise ApiError("قاعدة البلديات لا تطابق تقسيم 69 ولاية و1541 بلدية.", 503)
    return rows


def find_commune(code: int, name: str) -> dict | None:
    key = normalize_key(name)
    if not key:
        return None
    for row in load_commune_dataset():
        if int(row.get("wilaya_code", 0)) == int(code) and normalize_key(row.get("name_ar") or row.get("name") or "") == key:
            return row
    return None



def slug_for(title: str) -> str:
    base = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    base = re.sub(r"[^a-z0-9]+", "-", base).strip("-")[:48]
    return (base or "article") + "-" + uuid.uuid4().hex[:7]


def quantity_unit_price(base_price: int, tiers, quantity: int) -> int:
    """Return the per-item price for a quantity-break rule (highest threshold wins)."""
    chosen = int(base_price)
    for tier in sorted(tiers or [], key=lambda x: int(x.get("min_quantity", 0))):
        if quantity >= int(tier.get("min_quantity", 0)):
            chosen = int(tier["unit_price_dzd"])
    return chosen


def calculate_cart(conn: sqlite3.Connection, items) -> tuple[list, int, dict]:
    """Validate and price cart lines, preserving different colour variants per product."""
    if not isinstance(items, list) or not items or len(items) > 60:
        raise ApiError("السلة فارغة أو تحتوي عدداً غير صالح من المنتجات.")

    grouped: dict[tuple[int, str], int] = {}
    requested: dict[int, int] = {}
    for item in items:
        if not isinstance(item, dict):
            raise ApiError("بيانات السلة غير صالحة.")
        pid = positive_int(item.get("product_id"), "المنتج")
        qty = positive_int(item.get("quantity"), "الكمية")
        variant = clean_text(item.get("variant", ""), 100)
        key = (pid, variant)
        grouped[key] = grouped.get(key, 0) + qty
        requested[pid] = requested.get(pid, 0) + qty

    products = {}
    for pid, total_qty in requested.items():
        product = conn.execute("SELECT * FROM products WHERE id=? AND status='published'", (pid,)).fetchone()
        if not product:
            raise ApiError("أحد المنتجات لم يعد متاحاً. حدّث السلة.", 409)
        available = product["stock_on_hand"] - product["stock_reserved"]
        if total_qty > available:
            raise ApiError(f"الكمية المتاحة من «{product['title']}» هي {max(0, available)} فقط.", 409)
        try:
            variants = json.loads(product["variants_json"] or "[]")
        except (TypeError, ValueError):
            variants = []
        colour_rows = [v for v in variants if isinstance(v, dict) and
                       ((v.get("type") or "").lower() == "color" or v.get("color") or v.get("hex"))]
        allowed_colours = {clean_text(v.get("name") or v.get("label") or v.get("color"), 100) for v in colour_rows}
        allowed_colours.discard("")
        selected = {variant for (product_id, variant), _qty in grouped.items() if product_id == pid}
        if colour_rows:
            if not selected or "" in selected:
                raise ApiError(f"اختر لون المنتج «{product['title']}» قبل إضافته إلى الطلب.")
            invalid = selected - allowed_colours
            if invalid:
                raise ApiError(f"اللون المختار غير متاح للمنتج «{product['title']}». حدّث السلة.", 409)
        elif any(selected):
            raise ApiError(f"لا يحتوي المنتج «{product['title']}» على خيارات ألوان.", 409)
        products[pid] = product

    snapshots, subtotal = [], 0
    for (pid, variant), qty in grouped.items():
        product = products[pid]
        tiers = json.loads(product["quantity_tiers_json"] or "[]")
        unit_price = quantity_unit_price(product["price_dzd"], tiers, requested[pid])
        line_total = unit_price * qty
        subtotal += line_total
        snapshots.append({"product_id": pid, "sku": product["sku"], "title": product["title"],
                          "unit_price_dzd": unit_price, "quantity": qty, "line_total_dzd": line_total,
                          "variant": variant, "free_shipping": bool(next((t.get("free_shipping", False) for t in reversed(sorted(tiers, key=lambda x: int(x.get("min_quantity", 0)))) if requested[pid] >= int(t.get("min_quantity", 0))), False))})
    return snapshots, subtotal, requested


def calculate_promo(conn: sqlite3.Connection, code: str, subtotal: int):
    code = clean_text(code, 40).upper()
    if not code:
        raise ApiError("أدخل كود التخفيض.")
    promo = conn.execute("SELECT * FROM promo_codes WHERE code=? AND active=1", (code,)).fetchone()
    if not promo:
        raise ApiError("كود التخفيض غير صحيح أو غير نشط.")
    today = datetime.now(timezone.utc).date().isoformat()
    if promo["starts_at"] and today < promo["starts_at"]:
        raise ApiError("هذا الكود لم يبدأ مفعوله بعد.")
    if promo["ends_at"] and today > promo["ends_at"]:
        raise ApiError("انتهت صلاحية كود التخفيض.")
    if promo["max_uses"] is not None and promo["uses_count"] >= promo["max_uses"]:
        raise ApiError("تم الوصول إلى الحد الأقصى لاستخدام هذا الكود.")
    if subtotal < promo["min_subtotal_dzd"]:
        raise ApiError(f"الحد الأدنى لاستخدام الكود هو {promo['min_subtotal_dzd']} دج.")
    if promo["discount_type"] == "percent":
        discount = (subtotal * promo["discount_value"]) // 100
    else:
        discount = min(subtotal, promo["discount_value"])
    return promo, max(0, discount)


def product_public(row: sqlite3.Row) -> dict:
    available = max(0, row["stock_on_hand"] - row["stock_reserved"])
    return {
        "id": row["id"], "sku": row["sku"], "slug": row["slug"],
        "title": row["title"], "title_fr": row["title_fr"], "description": row["description"],
        "category": row["category"], "price_dzd": row["price_dzd"],
        "compare_at_price": row["compare_at_price"], "stock_available": available,
        "images": json.loads(row["images_json"]), "variants": json.loads(row["variants_json"]),
        "quantity_tiers": json.loads(row["quantity_tiers_json"] or "[]"),
        "status": row["status"],
    }


def product_admin(row: sqlite3.Row) -> dict:
    result = product_public(row)
    result.update({
        "cost_price": row["cost_price"], "stock_on_hand": row["stock_on_hand"],
        "stock_reserved": row["stock_reserved"],
        "gross_margin_dzd": (row["price_dzd"] - row["cost_price"]) if row["cost_price"] is not None else None,
        "created_at": row["created_at"], "updated_at": row["updated_at"],
    })
    return result


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, rounds, salt_hex, hash_hex = stored.split("$")
        if scheme != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), int(rounds))
        return hmac.compare_digest(digest.hex(), hash_hex)
    except Exception:
        return False


def make_password_hash(password: str) -> str:
    if len(password) < 12:
        raise ValueError("كلمة المرور يجب أن تتكون من 12 حرفاً على الأقل.")
    salt = secrets.token_bytes(16)
    rounds = 420_000
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, rounds)
    return f"pbkdf2_sha256${rounds}${salt.hex()}${digest.hex()}"


def setup_admin(username: str, password: str) -> None:
    init_db()
    with db() as conn:
        if conn.execute("SELECT 1 FROM admin_users LIMIT 1").fetchone():
            raise RuntimeError("يوجد حساب مدير بالفعل. لم يتم إنشاء حساب آخر.")
        conn.execute(
            "INSERT INTO admin_users(username,password_hash,created_at) VALUES(?,?,?)",
            (username, make_password_hash(password), utc_now()),
        )


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400):
        self.message = message
        self.status = status


def telegram_configured() -> bool:
    with db() as conn:
        values = setting_map(conn)
    return bool(values.get("telegram_bot_token") and values.get("telegram_chat_id"))


def _set_telegram_result(order_id: int, status: str, message_id: str = "", error: str = "") -> None:
    with db() as conn:
        conn.execute("UPDATE whatsapp_notifications SET status=?,message_id=?,error_message=?,attempted_at=? WHERE order_id=?",
                     (status, message_id[:180], error[:1000], utc_now(), order_id))


def _tg_escape(value) -> str:
    text = str(value if value is not None else "")
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

def _send_order_telegram(order_id: int) -> None:
    with db() as conn:
        values = setting_map(conn)
        row = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    token = str(values.get("telegram_bot_token", "")).strip()
    chat_id = str(values.get("telegram_chat_id", "")).strip()
    if not token or not chat_id:
        _set_telegram_result(order_id, "not_configured", error="أدخل Bot Token وChat ID من إعدادات Telegram في لوحة الإدارة.")
        return
    if not row:
        _set_telegram_result(order_id, "failed", error="لم يتم العثور على الطلب.")
        return
    try:
        items = json.loads(row["items_json"])
        item_lines = []
        for item in items[:15]:
            title = _tg_escape(item.get("title", "منتج"))
            variant = f" — اللون: {_tg_escape(item.get('variant'))}" if item.get("variant") else ""
            item_lines.append(f"• <b>{title}</b> × {int(item.get('quantity', 1))}{variant}\n  سعر القطعة: {int(item.get('unit_price_dzd', 0)):,} دج | الإجمالي: {int(item.get('line_total_dzd', 0)):,} دج")
        area = f"{_tg_escape(row['wilaya_name'])} — {_tg_escape(row['commune'])}"
        method = "التوصيل إلى المنزل" if row["delivery_method"] == "home" else "مكتب التوصيل"
        details = ["🛍️ <b>طلب جديد — SACI ACCSESOIRE</b>",
            f"🔖 رقم الطلب: <b>{_tg_escape(row['order_number'])}</b>",
            f"👤 الزبون: {_tg_escape(row['customer_name'])}", f"📞 الهاتف: <code>{_tg_escape(row['phone'])}</code>",
            f"📍 الولاية والبلدية: {area}", f"🚚 طريقة الاستلام: {_tg_escape(method)}",
            f"📦 نقطة الاستلام: {_tg_escape(row['relay_point'])}" if row["relay_point"] else "",
            "", "<b>تفاصيل المنتجات:</b>", *item_lines, "",
            f"المجموع قبل كود التخفيض: <b>{int(row['subtotal_dzd']):,} دج</b>",
            f"كود التخفيض: {_tg_escape(row['promo_code'])}" if row["promo_code"] else "",
            f"الخصم الإضافي: <b>{int(row['discount_dzd']):,} دج</b>" if row["discount_dzd"] else "",
            f"الشحن: <b>{'مجاني' if int(row['delivery_dzd']) == 0 else str(int(row['delivery_dzd'])) + ' دج'}</b>",
            f"💰 الإجمالي النهائي: <b>{int(row['total_dzd']):,} دج</b>",
            f"📝 ملاحظة: {_tg_escape(row['note'])}" if row["note"] else "📝 ملاحظة: لا توجد", "", "⏳ الحالة الحالية: <b>قيد الانتظار</b>"]
        message = "\n".join(x for x in details if x is not None)
        keyboard = {"inline_keyboard": [[{"text": "✅ تأكيد الطلب", "callback_data": f"ok:{order_id}"}, {"text": "❌ رفض الطلب", "callback_data": f"cancel:{order_id}"}], [{"text": "⏳ عدم الرد — يبقى قيد الانتظار", "callback_data": f"wait:{order_id}"}]]}
        body = json.dumps({"chat_id": chat_id, "text": message, "parse_mode": "HTML", "disable_web_page_preview": True, "reply_markup": keyboard}, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=body, headers={"Content-Type":"application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=15) as response: result = json.loads(response.read(1024*1024).decode("utf-8"))
        if not result.get("ok"): raise RuntimeError(result.get("description", "Telegram API rejected the message"))
        _set_telegram_result(order_id, "sent", message_id=str(result.get("result", {}).get("message_id", "")))
    except urllib.error.HTTPError as exc:
        detail = exc.read(12000).decode("utf-8", errors="replace")
        try: detail = json.loads(detail).get("description", detail)
        except Exception: pass
        _set_telegram_result(order_id, "failed", error=f"Telegram API: {detail}")
    except Exception as exc:
        _set_telegram_result(order_id, "failed", error=f"تعذر إرسال إشعار Telegram: {exc}")


def send_order_telegram_async(order_id: int) -> None:
    threading.Thread(target=_send_order_telegram, args=(order_id,), daemon=True, name=f"saci-tg-{order_id}").start()


def _telegram_api(token: str, method: str, payload: dict, timeout: int = 20) -> dict:
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/{method}", data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers={"Content-Type":"application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as response: return json.loads(response.read(1024*1024).decode("utf-8"))

def _telegram_set_order_status(order_id: int, target: str) -> tuple[bool, str]:
    now = utc_now()
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        order = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        if not order: conn.rollback(); return False, "الطلب غير موجود."
        current = order["status"]; items = json.loads(order["items_json"])
        if target == "confirmed":
            if current != "pending": conn.rollback(); return False, "الطلب لم يعد قيد الانتظار."
            for item in items:
                product = conn.execute("SELECT stock_reserved,stock_on_hand FROM products WHERE id=?", (int(item["product_id"]),)).fetchone()
                if not product or product["stock_reserved"] < int(item["quantity"]) or product["stock_on_hand"] < int(item["quantity"]): conn.rollback(); return False, "تعذر التأكيد بسبب تغير المخزون."
            for item in items:
                qty,pid=int(item["quantity"]),int(item["product_id"])
                conn.execute("UPDATE products SET stock_reserved=stock_reserved-?,stock_on_hand=stock_on_hand-?,updated_at=? WHERE id=?",(qty,qty,now,pid))
                conn.execute("INSERT INTO inventory_movements(product_id,order_id,movement_type,quantity,note,created_at) VALUES(?,?,?,?,?,?)",(pid,order_id,"sale",-qty,"تأكيد الطلب من Telegram",now))
        elif target == "cancelled":
            if current not in ("pending","no_answer"): conn.rollback(); return False, "لا يمكن رفض الطلب بعد بدء تنفيذه."
            for item in items:
                qty,pid=int(item["quantity"]),int(item["product_id"])
                conn.execute("UPDATE products SET stock_reserved=MAX(0,stock_reserved-?),updated_at=? WHERE id=?",(qty,now,pid))
                conn.execute("INSERT INTO inventory_movements(product_id,order_id,movement_type,quantity,note,created_at) VALUES(?,?,?,?,?,?)",(pid,order_id,"release",qty,"رفض الطلب من Telegram",now))
        else: conn.rollback(); return False, "إجراء غير معروف."
        conn.execute("UPDATE orders SET status=?,updated_at=? WHERE id=?",(target,now,order_id)); conn.commit()
    return True, "تم تأكيد الطلب." if target=="confirmed" else "تم رفض الطلب."

def _telegram_wait_reply(order_id: int) -> str:
    with db() as conn:
        order = conn.execute("SELECT status FROM orders WHERE id=?", (order_id,)).fetchone()
    return "الطلب لا يزال قيد الانتظار؛ لم تتغير حالته." if order and order["status"] == "pending" else "حالة الطلب تغيرت مسبقاً."

def _telegram_callback_loop() -> None:
    offset = None
    while True:
        try:
            with db() as conn: values=setting_map(conn)
            token=str(values.get("telegram_bot_token","")).strip(); chat_id=str(values.get("telegram_chat_id","")).strip()
            if not token or not chat_id: time.sleep(5); continue
            payload={"timeout":20,"allowed_updates":["callback_query"]}
            if offset is not None: payload["offset"]=offset
            result=_telegram_api(token,"getUpdates",payload,timeout=25)
            for update in result.get("result",[]) if result.get("ok") else []:
                offset=int(update.get("update_id",0))+1; cb=update.get("callback_query") or {}; match=re.fullmatch(r"(ok|cancel|wait):(\d+)",str(cb.get("data","")))
                if not match: continue
                action,oid=match.group(1),int(match.group(2)); msg=cb.get("message") or {}; chat=msg.get("chat") or {}; user=cb.get("from") or {}
                if str(chat.get("id",""))!=chat_id:
                    _telegram_api(token,"answerCallbackQuery",{"callback_query_id":cb.get("id"),"text":"هذه المجموعة غير مخولة.","show_alert":True},8); continue
                member=_telegram_api(token,"getChatMember",{"chat_id":chat_id,"user_id":user.get("id")},8)
                status=(member.get("result") or {}).get("status") if member.get("ok") else "member"
                if status not in ("creator","administrator"):
                    _telegram_api(token,"answerCallbackQuery",{"callback_query_id":cb.get("id"),"text":"هذا الإجراء متاح لمشرفي المجموعة فقط.","show_alert":True},8); continue
                if action=="wait":
                    answer = _telegram_wait_reply(oid)
                    _telegram_api(token,"answerCallbackQuery",{"callback_query_id":cb.get("id"),"text":answer},8); continue
                ok,answer=_telegram_set_order_status(oid,"confirmed" if action=="ok" else "cancelled")
                _telegram_api(token,"answerCallbackQuery",{"callback_query_id":cb.get("id"),"text":answer,"show_alert":not ok},8)
                if ok and msg.get("message_id"):
                    _telegram_api(token,"editMessageReplyMarkup",{"chat_id":chat_id,"message_id":msg["message_id"],"reply_markup":{"inline_keyboard":[]}},8)
        except Exception as exc:
            print(f"Telegram callback poll warning: {exc}",file=sys.stderr); time.sleep(4)


class StoreHandler(BaseHTTPRequestHandler):
    server_version = "SACIStore/1.0"
    sys_version = ""

    def log_message(self, fmt, *args):
        # Keep normal requests out of the console; unexpected errors are logged explicitly.
        return

    def _security_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data: https:; style-src 'self'; script-src 'self'; connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'")
        if HTTPS_MODE:
            self.send_header("Strict-Transport-Security", "max-age=31536000; includeSubDomains")

    def _json(self, value, status=200, extra_headers=None):
        payload = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self._security_headers()
        if extra_headers:
            for key, val in extra_headers.items():
                self.send_header(key, val)
        self.end_headers()
        self.wfile.write(payload)

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ApiError("حجم الطلب غير صالح.")
        if length <= 0 or length > MAX_BODY:
            raise ApiError("حجم الطلب فارغ أو أكبر من الحد المسموح.", 413)
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ApiError("تعذر قراءة بيانات الطلب.")
        if not isinstance(data, dict):
            raise ApiError("تنسيق البيانات غير صالح.")
        return data

    def _client_ip(self):
        # No proxy headers are trusted. Configure a reverse proxy separately in production.
        return self.client_address[0]

    def _session(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
            sid = cookie["saci_session"].value
        except Exception:
            return None
        sid_hash = hashlib.sha256(sid.encode()).hexdigest()
        with db() as conn:
            row = conn.execute(
                "SELECT s.*,u.username FROM sessions s JOIN admin_users u ON u.id=s.admin_id WHERE sid_hash=? AND expires_at>?",
                (sid_hash, int(time.time())),
            ).fetchone()
            if row:
                return row
        return None

    def _require_admin(self, mutate=False):
        session = self._session()
        if not session:
            raise ApiError("يرجى تسجيل الدخول إلى لوحة الإدارة.", 401)
        if mutate:
            token = self.headers.get("X-CSRF-Token", "")
            if not token or not hmac.compare_digest(token, session["csrf_token"]):
                raise ApiError("تعذر التحقق من الطلب. حدّث الصفحة وحاول مجدداً.", 403)
        return session

    def _static(self, path: str):
        if path in ("/", "/index.html"):
            target = BASE_DIR / "index.html"
        elif path in ("/admin", "/admin.html"):
            target = BASE_DIR / "admin.html"
        elif path.startswith("/assets/"):
            target = (BASE_DIR / "assets" / unquote(path[len("/assets/"):])).resolve()
            if BASE_DIR / "assets" not in target.parents:
                raise ApiError("المسار غير صالح.", 404)
        elif path.startswith("/uploads/"):
            target = (UPLOAD_DIR / unquote(path[len("/uploads/"):])).resolve()
            if UPLOAD_DIR not in target.parents:
                raise ApiError("المسار غير صالح.", 404)
        else:
            raise ApiError("الصفحة غير موجودة.", 404)
        if not target.is_file():
            raise ApiError("الملف غير موجود.", 404)
        data = target.read_bytes()
        mime = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if mime == "text/html":
            mime += "; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache" if target.suffix in (".html", ".js", ".css") else "public, max-age=86400")
        self._security_headers()
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        try:
            path = urlparse(self.path).path
            if path == "/health":
                with db() as conn:
                    conn.execute("SELECT 1").fetchone()
                return self._json({"ok": True, "service": "SACI ACCSESOIRE", "database": "connected"})
            if path == "/api/storefront":
                with db() as conn:
                    settings = setting_map(conn)
                    settings.pop("telegram_bot_token", None)
                    wilayas = [{"code": x[0], "name_ar": x[1], "name_fr": x[2]} for x in WILAYAS]
                    categories = [r[0] for r in conn.execute("SELECT name FROM categories WHERE active=1 ORDER BY id")]
                    products = conn.execute("SELECT * FROM products WHERE status='published' ORDER BY created_at DESC").fetchall()
                    review_stats = {int(r["product_id"]): {"count": int(r["cnt"]), "average": round(float(r["avg"]), 1)}
                                    for r in conn.execute("SELECT product_id,COUNT(*) AS cnt,AVG(rating) AS avg FROM reviews WHERE kind='product' AND status='published' GROUP BY product_id")}
                    products = [dict(product_public(row), rating_count=review_stats.get(int(row["id"]), {}).get("count", 0),
                                     rating_average=review_stats.get(int(row["id"]), {}).get("average", 0)) for row in products]
                    packs = conn.execute("""SELECT p.*, GROUP_CONCAT(pi.product_id) AS product_ids FROM packs p
                        LEFT JOIN pack_items pi ON pi.pack_id=p.id WHERE p.status='published' GROUP BY p.id
                        ORDER BY p.created_at DESC,p.id DESC""").fetchall()
                    pack_rows = []
                    for pack in packs:
                        ids = [int(x) for x in (pack['product_ids'] or '').split(',') if x]
                        selected = []
                        for pid in ids:
                            product = conn.execute("SELECT * FROM products WHERE id=? AND status='published'", (pid,)).fetchone()
                            if product: selected.append(product_public(product))
                        if len(selected) >= 3:
                            item = dict(pack); item.pop('product_ids', None); item['products'] = selected
                            item['regular_total_dzd'] = sum(x['price_dzd'] for x in selected)
                            item['saving_dzd'] = max(0, item['regular_total_dzd'] - item['price_dzd'])
                            item['discount_percent'] = round(item['saving_dzd'] * 100 / item['regular_total_dzd']) if item['regular_total_dzd'] else 0
                            pack_rows.append(item)
                return self._json({"settings": settings, "wilayas": wilayas, "categories": categories,
                                   "products": products, "packs": pack_rows})
            if path == "/api/communes":
                from urllib.parse import parse_qs
                params = parse_qs(urlparse(self.path).query)
                try: code = int((params.get("wilaya_code") or [""])[0])
                except (ValueError, TypeError): raise ApiError("اختر الولاية أولاً.")
                if code < 1 or code > 69: raise ApiError("رمز الولاية غير صالح.")
                rows = [r for r in load_commune_dataset() if int(r.get("wilaya_code", 0)) == code]
                rows.sort(key=lambda x: normalize_key(x.get("name_ar") or x.get("name") or ""))
                return self._json({"wilaya_code": code, "communes": [{"name_ar": r.get("name_ar") or r.get("name"), "name_fr": r.get("name") or "", "daira_ar": r.get("daira_ar") or ""} for r in rows]})
            if path == "/api/reviews":
                from urllib.parse import parse_qs
                params = parse_qs(urlparse(self.path).query)
                kind = (params.get("type") or ["product"])[0]
                if kind == "service":
                    where, values = "kind='service' AND status='published'", ()
                else:
                    try: product_id = int((params.get("product_id") or [""])[0])
                    except (ValueError, TypeError): raise ApiError("معرّف المنتج غير صالح.")
                    where, values = "kind='product' AND product_id=? AND status='published'", (product_id,)
                with db() as conn:
                    rows = conn.execute(f"SELECT id,kind,product_id,customer_name,rating,comment,created_at FROM reviews WHERE {where} ORDER BY created_at DESC,id DESC LIMIT 50", values).fetchall()
                    stats = conn.execute(f"SELECT COUNT(*) AS cnt,AVG(rating) AS avg FROM reviews WHERE {where}", values).fetchone()
                return self._json({"reviews": [dict(r) for r in rows], "count": int(stats["cnt"] or 0), "average": round(float(stats["avg"] or 0), 1)})
            if path == "/api/admin/reviews":
                self._require_admin()
                with db() as conn:
                    rows = conn.execute("SELECT r.*,p.title AS product_title FROM reviews r LEFT JOIN products p ON p.id=r.product_id ORDER BY CASE r.status WHEN 'pending' THEN 0 ELSE 1 END, r.created_at DESC LIMIT 500").fetchall()
                return self._json({"reviews": [dict(r) for r in rows]})
            if path == "/api/delivery-quote":
                from urllib.parse import parse_qs
                params = parse_qs(urlparse(self.path).query)
                try: code = int((params.get("wilaya_code") or [""])[0])
                except (ValueError, TypeError): raise ApiError("اختر الولاية.")
                commune = clean_text((params.get("commune") or [""])[0], 120)
                if not find_commune(code, commune): raise ApiError("البلدية المختارة لا تتبع الولاية المحددة.")
                method = (params.get("method") or ["home"])[0]
                if method not in ("home", "relay"): raise ApiError("نوع التوصيل غير صالح.")
                with db() as conn:
                    rate = None
                    if commune:
                        rate = conn.execute("SELECT price_dzd FROM delivery_rates WHERE wilaya_code=? AND method=? AND active=1 AND lower(commune)=? ORDER BY id DESC LIMIT 1", (code,method,normalize_key(commune))).fetchone()
                    if not rate:
                        rate = conn.execute("SELECT price_dzd FROM delivery_rates WHERE wilaya_code=? AND method=? AND active=1 AND commune='' ORDER BY id DESC LIMIT 1", (code,method)).fetchone()
                if not rate: return self._json({"available": False, "message": "تكلفة التوصيل لهذه المنطقة لم تُضبط بعد."})
                return self._json({"available": True, "delivery_dzd": rate["price_dzd"]})
            if path == "/api/products":
                from urllib.parse import parse_qs
                params = parse_qs(urlparse(self.path).query)
                category = (params.get("category") or [""])[0]
                search = (params.get("q") or [""])[0].strip()[:80]
                sql = "SELECT * FROM products WHERE status='published'"
                vals = []
                if category and category != "الكل":
                    sql += " AND category=?"; vals.append(category)
                if search:
                    sql += " AND (title LIKE ? OR title_fr LIKE ? OR sku LIKE ?)"
                    vals.extend([f"%{search}%"] * 3)
                sql += " ORDER BY created_at DESC"
                with db() as conn:
                    rows = conn.execute(sql, vals).fetchall()
                return self._json({"products": [product_public(r) for r in rows]})
            if path.startswith("/api/products/"):
                slug = unquote(path.rsplit("/", 1)[-1])
                with db() as conn:
                    row = conn.execute("SELECT * FROM products WHERE slug=? AND status='published'", (slug,)).fetchone()
                if not row: raise ApiError("المنتج غير موجود.", 404)
                return self._json({"product": product_public(row)})
            if path == "/api/admin/me":
                session = self._session()
                if not session: return self._json({"authenticated": False}, 200)
                return self._json({"authenticated": True, "username": session["username"], "csrf_token": session["csrf_token"]})
            if path == "/api/admin/wilayas":
                self._require_admin()
                return self._json({"wilayas": [{"code": a, "name_ar": b, "name_fr": c} for a,b,c in WILAYAS]})
            if path == "/api/admin/categories":
                self._require_admin()
                with db() as conn:
                    rows = conn.execute("""SELECT c.id,c.name,c.active,COUNT(p.id) AS product_count,
                        SUM(CASE WHEN p.status='published' THEN 1 ELSE 0 END) AS published_count
                        FROM categories c LEFT JOIN products p ON lower(p.category)=lower(c.name)
                        GROUP BY c.id ORDER BY c.name COLLATE NOCASE""").fetchall()
                return self._json({"categories": [dict(r) for r in rows]})
            if path == "/api/admin/promos":
                self._require_admin()
                with db() as conn:
                    rows = conn.execute("SELECT * FROM promo_codes ORDER BY created_at DESC,id DESC").fetchall()
                return self._json({"promos": [dict(r) for r in rows]})
            if path == "/api/admin/packs":
                self._require_admin()
                with db() as conn:
                    rows = conn.execute("SELECT * FROM packs ORDER BY created_at DESC,id DESC").fetchall()
                    result=[]
                    for row in rows:
                        item=dict(row)
                        item['product_ids']=[r[0] for r in conn.execute("SELECT product_id FROM pack_items WHERE pack_id=? ORDER BY position", (row['id'],))]
                        result.append(item)
                return self._json({"packs": result})
            if path == "/api/admin/products":
                self._require_admin()
                with db() as conn:
                    rows = conn.execute("SELECT * FROM products ORDER BY updated_at DESC").fetchall()
                return self._json({"products": [product_admin(r) for r in rows]})
            if path == "/api/admin/orders":
                self._require_admin()
                with db() as conn:
                    rows = conn.execute("SELECT * FROM orders ORDER BY created_at DESC,id DESC LIMIT 1000").fetchall()
                return self._json({"orders": [self._order_out(r) for r in rows]})
            if path == "/api/admin/delivery-rates":
                self._require_admin()
                with db() as conn:
                    rows = conn.execute("SELECT d.*,w.name_ar,w.name_fr FROM delivery_rates d JOIN wilayas w ON w.code=d.wilaya_code ORDER BY d.wilaya_code,d.method,d.commune").fetchall()
                return self._json({"rates": [dict(r) for r in rows]})
            if path == "/api/admin/settings":
                self._require_admin()
                with db() as conn:
                    values = setting_map(conn)
                values["telegram_configured"] = telegram_configured()
                values["telegram_bot_token"] = "" if values.get("telegram_bot_token") else ""
                values["telegram_chat_id"] = values.get("telegram_chat_id", "")
                return self._json({"settings": values})
            if path == "/api/admin/telegram-notifications":
                self._require_admin()
                with db() as conn:
                    rows = conn.execute("""SELECT n.*,o.order_number,o.customer_name,o.phone,o.total_dzd
                        FROM whatsapp_notifications n JOIN orders o ON o.id=n.order_id
                        ORDER BY n.created_at DESC,n.id DESC LIMIT 30""").fetchall()
                return self._json({"notifications": [dict(r) for r in rows], "configured": telegram_configured()})
            if path == "/api/admin/diagnostics":
                self._require_admin()
                with db() as conn:
                    counts = {}
                    for table, label in (("orders", "orders"), ("products", "products"), ("categories", "categories"), ("reviews", "reviews"), ("packs", "packs"), ("admin_users", "admins")):
                        try:
                            counts[label] = int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                        except sqlite3.Error:
                            counts[label] = None
                    integrity = conn.execute("PRAGMA quick_check").fetchone()[0]
                return self._json({"database": "connected", "integrity": integrity,
                                   "counts": counts, "telegram_configured": telegram_configured(),
                                   "server_time": utc_now()})
            if path == "/api/admin/dashboard":
                self._require_admin()
                with db() as conn:
                    counts = {status: conn.execute("SELECT COUNT(*) FROM orders WHERE status=?", (status,)).fetchone()[0]
                              for status in ("pending","confirmed","no_answer","cancelled","shipped","delivered","returned")}
                    total = conn.execute("SELECT COALESCE(SUM(total_dzd),0) FROM orders WHERE status='delivered'").fetchone()[0]
                    products = conn.execute("SELECT COUNT(*) FROM products WHERE status='published'").fetchone()[0]
                    low = conn.execute("SELECT COUNT(*) FROM products WHERE status='published' AND stock_on_hand-stock_reserved<=3").fetchone()[0]
                    reviews_pending = conn.execute("SELECT COUNT(*) FROM reviews WHERE status='pending'").fetchone()[0]
                    reviews_published = conn.execute("SELECT COUNT(*) FROM reviews WHERE status='published'").fetchone()[0]
                    categories_total = conn.execute("SELECT COUNT(*) FROM categories WHERE active=1").fetchone()[0]
                    packs_total = conn.execute("SELECT COUNT(*) FROM packs WHERE status='published'").fetchone()[0]
                    today_orders = conn.execute("SELECT COUNT(*) FROM orders WHERE date(created_at)=date('now')").fetchone()[0]
                    today_total = conn.execute("SELECT COALESCE(SUM(total_dzd),0) FROM orders WHERE date(created_at)=date('now')").fetchone()[0]
                    last_notification = conn.execute("SELECT status,attempted_at,error_message FROM whatsapp_notifications ORDER BY id DESC LIMIT 1").fetchone()
                result = {"orders_total": sum(counts.values()), **counts, "sales_delivered_dzd": total,
                          "published_products": products, "low_stock": low, "reviews_pending": reviews_pending,
                          "reviews_published": reviews_published, "categories_total": categories_total,
                          "packs_total": packs_total, "orders_today": today_orders, "today_total_dzd": today_total,
                          "telegram_configured": telegram_configured(),
                          "whatsapp_last_status": last_notification["status"] if last_notification else "none"}
                return self._json(result)
            return self._static(path)
        except ApiError as e:
            self._json({"error": e.message}, e.status)
        except Exception as e:
            print(f"GET error: {e}", file=sys.stderr)
            self._json({"error": "حدث خطأ داخلي. راجع سجل الخادم."}, 500)

    def _order_out(self, row):
        data = dict(row)
        data["items"] = json.loads(data.pop("items_json"))
        data["wilaya_code"] = int(data["wilaya_code"])
        return data

    def do_POST(self):
        try:
            path = urlparse(self.path).path
            if path == "/api/reviews": return self._create_review()
            if path == "/api/admin/login": return self._login()
            if path == "/api/orders": return self._create_order()
            if path == "/api/promo-quote":
                data = self._read_json()
                with db() as conn:
                    _snapshots, subtotal, _requested = calculate_cart(conn, data.get("items"))
                    promo, discount = calculate_promo(conn, data.get("code", ""), subtotal)
                return self._json({"valid": True, "code": promo["code"], "subtotal_dzd": subtotal,
                                   "discount_dzd": discount, "total_after_discount_dzd": subtotal-discount})
            self._require_admin(mutate=True)
            if path == "/api/admin/logout": return self._logout()
            if path == "/api/admin/packs": return self._save_pack(None)
            if path == "/api/admin/products": return self._save_product(None)
            if path == "/api/admin/categories": return self._save_category()
            if path == "/api/admin/promos": return self._save_promo()
            if path == "/api/admin/upload": return self._upload()
            if path == "/api/admin/delivery-rates": return self._save_delivery_rate()
            if path == "/api/admin/telegram-test":
                data = self._read_json()
                token = clean_text(data.get("telegram_bot_token", ""), 500)
                chat_id = clean_text(data.get("telegram_chat_id", ""), 120)
                if not token or not chat_id:
                    with db() as conn: saved = setting_map(conn)
                    token = token or str(saved.get("telegram_bot_token", ""))
                    chat_id = chat_id or str(saved.get("telegram_chat_id", ""))
                if not token or not chat_id: raise ApiError("أدخل Bot Token وChat ID واحفظهما أولاً.")
                body = json.dumps({"chat_id":chat_id,"text":"✅ تم ربط إشعارات SACI ACCSESOIRE بنجاح."},ensure_ascii=False).encode("utf-8")
                req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage",data=body,headers={"Content-Type":"application/json"},method="POST")
                try:
                    with urllib.request.urlopen(req,timeout=15) as response: result=json.loads(response.read(1024*1024).decode("utf-8"))
                    if not result.get("ok"): raise ApiError(result.get("description","فشل اختبار Telegram."),400)
                except urllib.error.HTTPError as exc: raise ApiError("Telegram رفض الاتصال: "+exc.read(4000).decode("utf-8",errors="replace"),400)
                return self._json({"ok":True,"message":"تم إرسال رسالة الاختبار."})
            if path.startswith("/api/admin/telegram-notifications/") and path.endswith("/retry"):
                notification_id = positive_int(path.split("/")[-2], "معرّف الإشعار")
                return self._retry_whatsapp_notification(notification_id)
            raise ApiError("المسار غير موجود.", 404)
        except ApiError as e:
            self._json({"error": e.message}, e.status)
        except Exception as e:
            print(f"POST error: {e}", file=sys.stderr)
            self._json({"error": "حدث خطأ داخلي. راجع سجل الخادم."}, 500)

    def do_PUT(self):
        try:
            path = urlparse(self.path).path
            self._require_admin(mutate=True)
            if path == "/api/admin/settings": return self._save_settings()
            if path.startswith("/api/admin/packs/"):
                return self._save_pack(positive_int(path.rsplit("/", 1)[-1], "معرّف الباقة"))
            if path.startswith("/api/admin/products/"):
                product_id = positive_int(path.rsplit("/", 1)[-1], "معرّف المنتج")
                return self._save_product(product_id)
            if path.startswith("/api/admin/promos/"):
                promo_id = positive_int(path.rsplit("/", 1)[-1], "معرّف الكود")
                return self._toggle_promo(promo_id)
            raise ApiError("المسار غير موجود.", 404)
        except ApiError as e:
            self._json({"error": e.message}, e.status)
        except Exception as e:
            print(f"PUT error: {e}", file=sys.stderr)
            self._json({"error": "حدث خطأ داخلي. راجع سجل الخادم."}, 500)

    def do_DELETE(self):
        try:
            path = urlparse(self.path).path
            self._require_admin(mutate=True)
            if path.startswith("/api/admin/packs/"):
                pack_id = positive_int(path.rsplit("/", 1)[-1], "معرّف الباقة")
                with db() as conn:
                    cur = conn.execute("DELETE FROM packs WHERE id=?", (pack_id,))
                    if not cur.rowcount: raise ApiError("الباقة غير موجودة.", 404)
                return self._json({"ok": True})
            raise ApiError("المسار غير موجود.", 404)
        except ApiError as e: self._json({"error": e.message}, e.status)
        except Exception as e:
            print(f"DELETE error: {e}", file=sys.stderr); self._json({"error": "حدث خطأ داخلي."}, 500)

    def do_PATCH(self):
        try:
            path = urlparse(self.path).path
            self._require_admin(mutate=True)
            if path.startswith("/api/admin/orders/"):
                order_id = positive_int(path.rsplit("/", 1)[-1], "معرّف الطلب")
                return self._update_order(order_id)
            if path.startswith("/api/admin/reviews/"):
                review_id = positive_int(path.rsplit("/", 1)[-1], "معرّف التقييم")
                return self._update_review_status(review_id)
            if path.startswith("/api/admin/categories/"):
                category_id = positive_int(path.rsplit("/", 1)[-1], "معرّف التصنيف")
                return self._update_category(category_id)
            raise ApiError("المسار غير موجود.", 404)
        except ApiError as e:
            self._json({"error": e.message}, e.status)
        except Exception as e:
            print(f"PATCH error: {e}", file=sys.stderr)
            self._json({"error": "حدث خطأ داخلي. راجع سجل الخادم."}, 500)

    def _update_category(self, category_id: int):
        data = self._read_json()
        name = clean_text(data.get("name"), 80)
        active = 1 if data.get("active") else 0
        with db() as conn:
            row = conn.execute("SELECT * FROM categories WHERE id=?", (category_id,)).fetchone()
            if not row:
                raise ApiError("التصنيف غير موجود.", 404)
            if name:
                try:
                    conn.execute("UPDATE categories SET name=?,active=? WHERE id=?", (name,active,category_id))
                    # Products store category names for backwards compatibility.
                    conn.execute("UPDATE products SET category=?,updated_at=? WHERE lower(category)=lower(?)", (name,utc_now(),row["name"]))
                except sqlite3.IntegrityError as exc:
                    raise ApiError("اسم التصنيف مستخدم بالفعل.", 409) from exc
            else:
                conn.execute("UPDATE categories SET active=? WHERE id=?", (active,category_id))
            updated = conn.execute("SELECT id,name,active FROM categories WHERE id=?", (category_id,)).fetchone()
        return self._json({"ok": True, "category": dict(updated)})

    def _create_review(self):
        data = self._read_json()
        # Honeypot field: silently accept bot submissions without storing them.
        if clean_text(data.get("website"), 200):
            return self._json({"ok": True, "status": "pending"}, 201)
        cutoff = datetime.fromtimestamp(datetime.now(timezone.utc).timestamp()-600, timezone.utc).isoformat(timespec="seconds")
        with db() as conn:
            recent = conn.execute("SELECT COUNT(*) FROM reviews WHERE client_ip=? AND created_at>=?", (self._client_ip(), cutoff)).fetchone()[0]
            if recent >= 6: raise ApiError("أرسلت عدة تقييمات خلال وقت قصير. حاول لاحقاً.", 429)
        kind = clean_text(data.get("kind"), 20)
        if kind not in ("product", "service"):
            raise ApiError("نوع التقييم غير صالح.")
        name = clean_text(data.get("customer_name"), 80)
        comment = clean_text(data.get("comment"), 1000)
        try: rating = int(data.get("rating"))
        except (ValueError, TypeError): raise ApiError("اختر تقييماً من نجمة إلى خمس نجوم.")
        if len(name) < 2: raise ApiError("اكتب اسمك أو الاسم الذي تريد عرضه.")
        if rating < 1 or rating > 5: raise ApiError("التقييم يجب أن يكون بين نجمة وخمس نجوم.")
        if len(comment) < 5: raise ApiError("اكتب رأيك في خمس كلمات على الأقل.")
        product_id = None
        if kind == "product":
            try: product_id = positive_int(data.get("product_id"), "معرّف المنتج")
            except ValueError as exc: raise ApiError(str(exc))
            with db() as conn:
                if not conn.execute("SELECT id FROM products WHERE id=? AND status='published'", (product_id,)).fetchone():
                    raise ApiError("المنتج غير متاح للتقييم.", 404)
        with db() as conn:
            cur = conn.execute("INSERT INTO reviews(kind,product_id,customer_name,rating,comment,status,client_ip,created_at) VALUES(?,?,?,?,?,'pending',?,?)",
                               (kind, product_id, name, rating, comment, self._client_ip(), utc_now()))
        return self._json({"ok": True, "review_id": cur.lastrowid, "status": "pending", "message": "وصل رأيك، وسيظهر بعد مراجعته."}, 201)

    def _update_review_status(self, review_id: int):
        data = self._read_json()
        status = clean_text(data.get("status"), 20)
        if status not in ("pending", "published", "rejected"):
            raise ApiError("حالة التقييم غير صالحة.")
        with db() as conn:
            cur = conn.execute("UPDATE reviews SET status=? WHERE id=?", (status, review_id))
            if not cur.rowcount: raise ApiError("التقييم غير موجود.", 404)
        return self._json({"ok": True, "status": status})

    def _login(self):
        data = self._read_json()
        username = clean_text(data.get("username"), 80)
        password = clean_text(data.get("password"), 200)
        ip = self._client_ip()
        now = int(time.time())
        with db() as conn:
            conn.execute("DELETE FROM login_attempts WHERE attempted_at<?", (now - 86400,))
            recent = conn.execute("SELECT COUNT(*) FROM login_attempts WHERE ip=? AND attempted_at>? AND success=0", (ip, now - 900)).fetchone()[0]
            if recent >= 8:
                raise ApiError("محاولات كثيرة. حاول بعد 15 دقيقة.", 429)
            user = conn.execute("SELECT * FROM admin_users WHERE username=?", (username,)).fetchone()
            ok = bool(user and verify_password(password, user["password_hash"]))
            conn.execute("INSERT INTO login_attempts(ip,attempted_at,success) VALUES(?,?,?)", (ip, now, int(ok)))
            if ok:
                sid = secrets.token_urlsafe(36)
                csrf = secrets.token_urlsafe(32)
                conn.execute("INSERT INTO sessions(sid_hash,admin_id,csrf_token,expires_at,created_at) VALUES(?,?,?,?,?)",
                             (hashlib.sha256(sid.encode()).hexdigest(), user["id"], csrf, now + SESSION_SECONDS, utc_now()))
        if not ok:
            raise ApiError("اسم المستخدم أو كلمة المرور غير صحيحة.", 401)
        cookie = f"saci_session={sid}; HttpOnly; SameSite=Strict; Path=/; Max-Age={SESSION_SECONDS}" + ("; Secure" if HTTPS_MODE else "")
        return self._json({"authenticated": True, "username": username, "csrf_token": csrf}, 200, {"Set-Cookie": cookie})

    def _logout(self):
        session = self._session()
        if session:
            with db() as conn: conn.execute("DELETE FROM sessions WHERE sid_hash=?", (session["sid_hash"],))
        cookie = "saci_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0" + ("; Secure" if HTTPS_MODE else "")
        return self._json({"ok": True}, extra_headers={"Set-Cookie": cookie})

    def _retry_whatsapp_notification(self, notification_id: int):
        with db() as conn:
            row = conn.execute("SELECT order_id,status FROM whatsapp_notifications WHERE id=?", (notification_id,)).fetchone()
            if not row:
                raise ApiError("إشعار الطلب غير موجود.", 404)
            if row["status"] == "sent":
                raise ApiError("تم إرسال هذا الإشعار بالفعل.", 409)
            conn.execute("UPDATE whatsapp_notifications SET status='queued',error_message='',attempted_at='' WHERE id=?", (notification_id,))
        send_order_telegram_async(int(row["order_id"]))
        return self._json({"ok": True, "message": "تمت جدولة إعادة إرسال إشعار واتساب."})

    def _create_order(self):
        data = self._read_json()
        name = clean_text(data.get("customer_name"), 120)
        if len(name) < 2: raise ApiError("أدخل الاسم الكامل.")
        phone = normalize_phone(data.get("phone", ""))
        try: wilaya_code = int(data.get("wilaya_code"))
        except (TypeError, ValueError): raise ApiError("اختر الولاية.")
        commune = clean_text(data.get("commune"), 120)
        if len(commune) < 2: raise ApiError("اختر البلدية.")
        if not find_commune(wilaya_code, commune): raise ApiError("البلدية المختارة لا تتبع الولاية المحددة.")
        method = data.get("delivery_method", "home")
        if method not in ("home", "relay"): raise ApiError("طريقة التوصيل غير صالحة.")
        address = clean_text(data.get("address"), 500)
        relay = clean_text(data.get("relay_point"), 180)
        if method == "relay" and len(relay) < 2: raise ApiError("اختر مكتب أو نقطة الاستلام.")
        note = clean_text(data.get("note"), 1000)
        key = clean_text(self.headers.get("Idempotency-Key") or data.get("idempotency_key"), 100)
        if not re.fullmatch(r"[A-Za-z0-9_-]{16,100}", key): raise ApiError("معرّف الطلب غير صالح. أعد المحاولة.")
        with db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute("SELECT order_number,status,total_dzd,discount_dzd FROM orders WHERE idempotency_key=?", (key,)).fetchone()
            if existing:
                conn.commit()
                return self._json({"ok": True, "duplicate": True, "order_number": existing["order_number"],
                                   "status": existing["status"], "total_dzd": existing["total_dzd"],
                                   "discount_dzd": existing["discount_dzd"]}, 200)
            wilaya = conn.execute("SELECT * FROM wilayas WHERE code=?", (wilaya_code,)).fetchone()
            if not wilaya: raise ApiError("الولاية المختارة غير موجودة.")
            rate = None
            if commune:
                rate = conn.execute("SELECT * FROM delivery_rates WHERE wilaya_code=? AND method=? AND active=1 AND lower(commune)=? ORDER BY id DESC LIMIT 1",
                                    (wilaya_code, method, normalize_key(commune))).fetchone()
            if not rate:
                rate = conn.execute("SELECT * FROM delivery_rates WHERE wilaya_code=? AND method=? AND active=1 AND commune='' ORDER BY id DESC LIMIT 1",
                                    (wilaya_code, method)).fetchone()
            product_snapshots, subtotal, requested = calculate_cart(conn, data.get("items"))
            promo, discount = calculate_promo(conn, data.get("promo_code", ""), subtotal) if clean_text(data.get("promo_code", ""), 40) else (None, 0)
            free_shipping = any(bool(item.get("free_shipping")) for item in product_snapshots)
            if not rate and not free_shipping:
                raise ApiError("التوصيل غير مضبوط لهذه المنطقة حالياً. تواصل مع المتجر قبل إتمام الطلب.", 409)
            delivery = 0 if free_shipping else rate["price_dzd"]
            total = max(0, subtotal - discount) + delivery
            order_number = "SACI-" + datetime.now().strftime("%y%m%d") + "-" + secrets.token_hex(3).upper()
            now_iso = utc_now()
            cur = conn.execute("""INSERT INTO orders(order_number,idempotency_key,customer_name,phone,wilaya_code,wilaya_name,commune,address,delivery_method,relay_point,note,items_json,subtotal_dzd,delivery_dzd,total_dzd,discount_dzd,promo_code,status,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (order_number,key,name,phone,wilaya_code,wilaya["name_ar"],commune,address,method,relay,note,
                 json.dumps(product_snapshots,ensure_ascii=False),subtotal,delivery,total,discount,promo["code"] if promo else "","pending",now_iso,now_iso))
            order_id = cur.lastrowid
            for pid, qty in requested.items():
                conn.execute("UPDATE products SET stock_reserved=stock_reserved+?,updated_at=? WHERE id=?", (qty,now_iso,pid))
                conn.execute("INSERT INTO inventory_movements(product_id,order_id,movement_type,quantity,note,created_at) VALUES(?,?,?,?,?,?)",
                             (pid,order_id,"reserve",qty,"حجز عند إنشاء طلب COD",now_iso))
            if promo:
                conn.execute("UPDATE promo_codes SET uses_count=uses_count+1 WHERE id=?", (promo["id"],))
            conn.execute("INSERT OR IGNORE INTO whatsapp_notifications(order_id,status,created_at) VALUES(?,'queued',?)", (order_id,now_iso))
            conn.commit()
        send_order_telegram_async(order_id)
        return self._json({"ok": True, "order_number": order_number, "status": "pending", "subtotal_dzd": subtotal,
                           "discount_dzd": discount, "promo_code": promo["code"] if promo else "",
                           "delivery_dzd": delivery, "total_dzd": total}, 201)

    def _product_payload(self, data, existing=None):
        title = clean_text(data.get("title", existing["title"] if existing else ""), 180)
        if len(title) < 2: raise ApiError("اسم المنتج مطلوب.")
        sku = clean_text(data.get("sku", existing["sku"] if existing else ""), 80)
        if len(sku) < 2: raise ApiError("رمز SKU مطلوب.")
        category = clean_text(data.get("category", existing["category"] if existing else ""), 100)
        if not category: raise ApiError("اختر تصنيف المنتج.")
        description = clean_text(data.get("description", existing["description"] if existing else ""), 5000)
        title_fr = clean_text(data.get("title_fr", existing["title_fr"] if existing else ""), 180)
        price = money(data.get("price_dzd", existing["price_dzd"] if existing else None))
        compare = money(data.get("compare_at_price", existing["compare_at_price"] if existing else None), nullable=True)
        cost = money(data.get("cost_price", existing["cost_price"] if existing else None), nullable=True)
        stock = positive_int(data.get("stock_on_hand", existing["stock_on_hand"] if existing else 0), "المخزون", True)
        status = clean_text(data.get("status", existing["status"] if existing else "draft"), 20)
        if status not in ("draft", "published", "archived"): raise ApiError("حالة النشر غير صالحة.")
        images = data.get("images", json.loads(existing["images_json"]) if existing else [])
        variants = data.get("variants", json.loads(existing["variants_json"]) if existing else [])
        quantity_tiers = data.get("quantity_tiers", json.loads(existing["quantity_tiers_json"] or "[]") if existing else [])
        if not isinstance(images, list) or len(images) > 12: raise ApiError("قائمة الصور غير صالحة (الحد 12 صورة).")
        if not all(isinstance(x,str) and (x.startswith("/uploads/") or x.startswith("https://")) and len(x)<500 for x in images):
            raise ApiError("صور المنتج يجب أن تكون مرفوعة على المتجر أو برابط HTTPS.")
        if not isinstance(variants, list) or len(variants) > 80: raise ApiError("قائمة الخيارات غير صالحة.")
        normalized_variants = []
        seen_colours = set()
        for variant in variants:
            if not isinstance(variant, dict):
                raise ApiError("أحد خيارات المنتج غير صالح.")
            kind = clean_text(variant.get("type", "option"), 20).lower() or "option"
            if kind == "video":
                video_url = clean_text(variant.get("url") or variant.get("video_url"), 500)
                if not video_url.startswith("https://") or not re.search(r"\.(mp4|webm)(\?|$)", video_url, re.I):
                    raise ApiError("رابط فيديو المنتج يجب أن يكون HTTPS وينتهي بـ MP4 أو WEBM.")
                normalized_variants.append({"type": "video", "name": "فيديو المنتج", "url": video_url})
                continue
            name = clean_text(variant.get("name") or variant.get("label") or variant.get("color"), 80)
            if not name:
                raise ApiError("اكتب اسم كل لون أو خيار قبل حفظ المنتج.")
            if kind == "color" or variant.get("hex") or variant.get("color"):
                hex_value = clean_text(variant.get("hex") or variant.get("value") or "#BBBBBB", 7)
                if not re.fullmatch(r"#[0-9a-fA-F]{6}", hex_value):
                    raise ApiError(f"رمز اللون «{name}» غير صالح. استخدم لوناً سداسياً مثل #1A2B3C.")
                key = normalize_key(name)
                if key in seen_colours:
                    raise ApiError("لا تكرر اسم اللون نفسه للمنتج.")
                seen_colours.add(key)
                normalized_variants.append({"type": "color", "name": name, "hex": hex_value.upper()})
            else:
                normalized_variants.append({"type": kind, "name": name})
        variants = normalized_variants
        if not isinstance(quantity_tiers, list) or len(quantity_tiers) > 20:
            raise ApiError("قائمة عروض الكميات غير صالحة.")
        seen_thresholds = set()
        normalized_tiers = []
        for tier in quantity_tiers:
            if not isinstance(tier, dict): raise ApiError("أحد عروض الكمية غير صالح.")
            min_qty = positive_int(tier.get("min_quantity"), "حد الكمية")
            unit_price = money(tier.get("unit_price_dzd"))
            if min_qty <= 1 or min_qty in seen_thresholds:
                raise ApiError("يجب أن يكون حد كل عرض أكبر من 1 وغير مكرر.")
            seen_thresholds.add(min_qty)
            if unit_price > price:
                raise ApiError("سعر القطعة في عرض الكمية لا يمكن أن يتجاوز السعر الأساسي.")
            normalized_tiers.append({"min_quantity": min_qty, "unit_price_dzd": unit_price, "free_shipping": bool(tier.get("free_shipping", False))})
        normalized_tiers.sort(key=lambda x: x["min_quantity"])
        return (sku,title,title_fr,description,category,price,compare,cost,stock,json.dumps(images,ensure_ascii=False),json.dumps(variants,ensure_ascii=False),json.dumps(normalized_tiers,ensure_ascii=False),status)

    def _save_pack(self, pack_id=None):
        data = self._read_json()
        title = clean_text(data.get("title"), 180)
        description = clean_text(data.get("description"), 2000)
        price = money(data.get("price_dzd"))
        image_url = clean_text(data.get("image_url"), 500)
        status = data.get("status", "published")
        ids = data.get("product_ids")
        if not title: raise ApiError("اكتب اسم الباقة.")
        if status not in ("published", "hidden"): raise ApiError("حالة الباقة غير صحيحة.")
        if not isinstance(ids, list): raise ApiError("اختر المنتجات المكونة للباقة.")
        try: ids = list(dict.fromkeys(int(x) for x in ids))
        except (TypeError, ValueError): raise ApiError("قائمة المنتجات غير صحيحة.")
        if len(ids) < 3: raise ApiError("يجب اختيار ثلاثة منتجات على الأقل.")
        now = datetime.now(timezone.utc).isoformat()
        with db() as conn:
            marks = ",".join("?" for _ in ids)
            found = conn.execute(f"SELECT id FROM products WHERE id IN ({marks}) AND status='published'", ids).fetchall()
            if len(found) != len(ids): raise ApiError("تأكد أن جميع المنتجات المختارة منشورة ومتاحة.")
            if pack_id:
                cur = conn.execute("UPDATE packs SET title=?,description=?,price_dzd=?,image_url=?,status=?,updated_at=? WHERE id=?", (title,description,price,image_url,status,now,pack_id))
                if not cur.rowcount: raise ApiError("الباقة غير موجودة.", 404)
                conn.execute("DELETE FROM pack_items WHERE pack_id=?", (pack_id,))
            else:
                cur = conn.execute("INSERT INTO packs(title,description,price_dzd,image_url,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?)", (title,description,price,image_url,status,now,now))
                pack_id = cur.lastrowid
            conn.executemany("INSERT INTO pack_items(pack_id,product_id,position) VALUES(?,?,?)", [(pack_id,pid,i) for i,pid in enumerate(ids)])
        return self._json({"ok": True, "pack_id": pack_id}, 201 if not data.get("id") else 200)

    def _save_product(self, product_id):
        data = self._read_json()
        now = utc_now()
        try:
            with db() as conn:
                if product_id:
                    existing = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
                    if not existing: raise ApiError("المنتج غير موجود.", 404)
                    vals = self._product_payload(data, existing)
                    # Never reduce stock below the quantity already reserved by open orders.
                    if vals[8] < existing["stock_reserved"]:
                        raise ApiError("لا يمكن ضبط المخزون أقل من الكمية المحجوزة حالياً.")
                    conn.execute("""UPDATE products SET sku=?,title=?,title_fr=?,description=?,category=?,price_dzd=?,compare_at_price=?,cost_price=?,stock_on_hand=?,images_json=?,variants_json=?,quantity_tiers_json=?,status=?,updated_at=? WHERE id=?""", vals + (now,product_id))
                    row = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
                else:
                    vals = self._product_payload(data)
                    slug = slug_for(vals[1])
                    conn.execute("""INSERT INTO products(sku,slug,title,title_fr,description,category,price_dzd,compare_at_price,cost_price,stock_on_hand,images_json,variants_json,quantity_tiers_json,status,created_at,updated_at)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (vals[0],slug)+vals[1:]+(now,now))
                    row = conn.execute("SELECT * FROM products WHERE sku=?", (vals[0],)).fetchone()
        except sqlite3.IntegrityError as exc:
            raise ApiError("رمز SKU مستخدم من قبل أو توجد قيمة مرتبطة غير صالحة.") from exc
        return self._json({"ok": True, "product": product_admin(row)}, 201 if not product_id else 200)

    def _upload(self):
        data = self._read_json()
        raw = clean_text(data.get("data_url"), 5 * 1024 * 1024)
        match = re.fullmatch(r"data:image/(png|jpeg|webp);base64,([A-Za-z0-9+/=]+)", raw)
        if not match: raise ApiError("نوع الصورة غير مدعوم. استخدم PNG أو JPEG أو WebP.")
        try: binary = base64.b64decode(match.group(2), validate=True)
        except binascii.Error: raise ApiError("ملف الصورة غير صالح.")
        if len(binary) > 3 * 1024 * 1024: raise ApiError("حجم الصورة يتجاوز 3 ميغابايت.", 413)
        ext = match.group(1).replace("jpeg", "jpg")
        signatures = {"png": binary.startswith(b"\x89PNG\r\n\x1a\n"), "jpg": binary.startswith(b"\xff\xd8\xff"),
                      "webp": len(binary) > 12 and binary[:4] == b"RIFF" and binary[8:12] == b"WEBP"}
        if not signatures.get(ext, False): raise ApiError("محتوى الصورة لا يطابق امتدادها.")
        filename = uuid.uuid4().hex + "." + ext
        (UPLOAD_DIR / filename).write_bytes(binary)
        return self._json({"ok": True, "url": "/uploads/" + filename})

    def _save_category(self):
        data = self._read_json()
        name = clean_text(data.get("name"), 80)
        if len(name) < 2:
            raise ApiError("اسم التصنيف يجب أن يتكون من حرفين على الأقل.")
        with db() as conn:
            conn.execute("INSERT INTO categories(name,active) VALUES(?,1) ON CONFLICT(name) DO UPDATE SET active=1", (name,))
            row = conn.execute("SELECT id,name,active FROM categories WHERE name=?", (name,)).fetchone()
        return self._json({"ok": True, "category": dict(row)}, 201)

    def _save_promo(self):
        data = self._read_json()
        code = re.sub(r"\s+", "", clean_text(data.get("code"), 40)).upper()
        if not re.fullmatch(r"[A-Z0-9_-]{3,32}", code):
            raise ApiError("استخدم 3 إلى 32 حرفاً أو رقماً في الكود.")
        discount_type = data.get("discount_type", "percent")
        if discount_type not in ("percent", "fixed"):
            raise ApiError("نوع التخفيض غير صالح.")
        value = positive_int(data.get("discount_value"), "قيمة التخفيض")
        if discount_type == "percent" and value > 100:
            raise ApiError("نسبة التخفيض لا يمكن أن تتجاوز 100%.")
        minimum = money(data.get("min_subtotal_dzd", 0))
        max_uses = data.get("max_uses")
        max_uses = None if max_uses in (None, "") else positive_int(max_uses, "حد الاستخدام")
        starts_at = clean_text(data.get("starts_at"), 10)
        ends_at = clean_text(data.get("ends_at"), 10)
        for date_value in (starts_at, ends_at):
            if date_value:
                try: datetime.strptime(date_value, "%Y-%m-%d")
                except ValueError: raise ApiError("صيغة تاريخ الكود غير صحيحة.")
        if starts_at and ends_at and starts_at > ends_at:
            raise ApiError("تاريخ الانتهاء يجب أن يأتي بعد تاريخ البداية.")
        active = 1 if data.get("active", True) else 0
        with db() as conn:
            conn.execute("""INSERT INTO promo_codes(code,discount_type,discount_value,min_subtotal_dzd,starts_at,ends_at,max_uses,active,created_at)
                VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(code) DO UPDATE SET discount_type=excluded.discount_type,discount_value=excluded.discount_value,
                min_subtotal_dzd=excluded.min_subtotal_dzd,starts_at=excluded.starts_at,ends_at=excluded.ends_at,max_uses=excluded.max_uses,active=excluded.active""",
                (code,discount_type,value,minimum,starts_at,ends_at,max_uses,active,utc_now()))
            row = conn.execute("SELECT * FROM promo_codes WHERE code=?", (code,)).fetchone()
        return self._json({"ok": True, "promo": dict(row)}, 201)

    def _toggle_promo(self, promo_id):
        data = self._read_json()
        active = 1 if data.get("active") else 0
        with db() as conn:
            cur = conn.execute("UPDATE promo_codes SET active=? WHERE id=?", (active,promo_id))
            if not cur.rowcount: raise ApiError("كود التخفيض غير موجود.", 404)
            row = conn.execute("SELECT * FROM promo_codes WHERE id=?", (promo_id,)).fetchone()
        return self._json({"ok": True, "promo": dict(row)})

    def _save_delivery_rate(self):
        data = self._read_json()
        try: code = int(data.get("wilaya_code"))
        except (ValueError, TypeError): raise ApiError("اختر الولاية.")
        commune = clean_text(data.get("commune"), 120)
        method = data.get("method", "home")
        if method not in ("home", "relay"): raise ApiError("نوع التوصيل غير صالح.")
        price = money(data.get("price_dzd"))
        active = 1 if data.get("active", True) else 0
        with db() as conn:
            if not conn.execute("SELECT 1 FROM wilayas WHERE code=?", (code,)).fetchone(): raise ApiError("الولاية غير موجودة.")
            conn.execute("""INSERT INTO delivery_rates(wilaya_code,commune,method,price_dzd,active) VALUES(?,?,?,?,?)
                ON CONFLICT(wilaya_code,commune,method) DO UPDATE SET price_dzd=excluded.price_dzd,active=excluded.active""",
                (code,commune,method,price,active))
            row = conn.execute("SELECT d.*,w.name_ar,w.name_fr FROM delivery_rates d JOIN wilayas w ON w.code=d.wilaya_code WHERE wilaya_code=? AND commune=? AND method=?", (code,commune,method)).fetchone()
        return self._json({"ok": True, "rate": dict(row)}, 201)

    def _save_settings(self):
        data = self._read_json()
        allowed = {"store_name": 100, "tagline": 180, "hero_title": 180, "hero_subtitle": 400,
                   "phone": 40, "whatsapp": 40, "instagram": 200, "telegram_bot_token": 500, "telegram_chat_id": 120, "shipping_note": 300,
                   "logo_url": 500, "theme_primary": 7, "theme_secondary": 7, "theme_accent": 7, "font_family": 24}
        with db() as conn:
            for key, limit in allowed.items():
                if key in data:
                    value = clean_text(data[key], limit)
                    if key == "whatsapp" and value:
                        value = normalize_whatsapp(value)
                    conn.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key,value))
            result = setting_map(conn)
            result.pop("telegram_bot_token", None)
            result["telegram_configured"] = bool(setting_map(conn).get("telegram_bot_token") and result.get("telegram_chat_id"))
        return self._json({"ok": True, "settings": result})

    def _update_order(self, order_id):
        data = self._read_json()
        target = clean_text(data.get("status"), 30)
        allowed = {"confirmed", "no_answer", "cancelled", "shipped", "delivered", "returned"}
        if target not in allowed: raise ApiError("حالة الطلب غير صالحة.")
        now = utc_now()
        with db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            order = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
            if not order: raise ApiError("الطلب غير موجود.", 404)
            current = order["status"]
            transitions = {
                "pending": {"confirmed", "no_answer", "cancelled"},
                "no_answer": {"confirmed", "cancelled"},
                "confirmed": {"shipped", "cancelled"},
                "shipped": {"delivered"},
                "delivered": {"returned"},
            }
            if target not in transitions.get(current, set()):
                raise ApiError(f"لا يمكن تغيير حالة الطلب من {current} إلى {target}.", 409)
            items = json.loads(order["items_json"])
            if target == "confirmed":
                for item in items:
                    qty = item["quantity"]; pid = item["product_id"]
                    product = conn.execute("SELECT stock_reserved,stock_on_hand FROM products WHERE id=?", (pid,)).fetchone()
                    if not product or product["stock_reserved"] < qty or product["stock_on_hand"] < qty:
                        raise ApiError("تعذر تأكيد الطلب بسبب تغير المخزون. راجع المخزون يدوياً.", 409)
                    conn.execute("UPDATE products SET stock_reserved=stock_reserved-?,stock_on_hand=stock_on_hand-?,updated_at=? WHERE id=?", (qty,qty,now,pid))
                    conn.execute("INSERT INTO inventory_movements(product_id,order_id,movement_type,quantity,note,created_at) VALUES(?,?,?,?,?,?)",
                                 (pid,order_id,"sale",-qty,"خصم المخزون عند تأكيد الطلب",now))
            elif target == "cancelled":
                if current in ("pending", "no_answer"):
                    for item in items:
                        qty=item["quantity"]; pid=item["product_id"]
                        conn.execute("UPDATE products SET stock_reserved=MAX(0,stock_reserved-?),updated_at=? WHERE id=?", (qty,now,pid))
                        conn.execute("INSERT INTO inventory_movements(product_id,order_id,movement_type,quantity,note,created_at) VALUES(?,?,?,?,?,?)",
                                     (pid,order_id,"release",qty,"تحرير الحجز بعد إلغاء الطلب",now))
                elif current == "confirmed":
                    for item in items:
                        qty=item["quantity"]; pid=item["product_id"]
                        conn.execute("UPDATE products SET stock_on_hand=stock_on_hand+?,updated_at=? WHERE id=?", (qty,now,pid))
                        conn.execute("INSERT INTO inventory_movements(product_id,order_id,movement_type,quantity,note,created_at) VALUES(?,?,?,?,?,?)",
                                     (pid,order_id,"restock",qty,"إرجاع للمخزون بعد إلغاء طلب مؤكد وقبل الشحن",now))
            conn.execute("UPDATE orders SET status=?,updated_at=? WHERE id=?", (target,now,order_id))
            updated = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
            conn.commit()
        return self._json({"ok": True, "order": self._order_out(updated)})


def run_server():
    init_db()
    server = ThreadingHTTPServer((HOST, PORT), StoreHandler)
    server.daemon_threads = True
    threading.Thread(target=_telegram_callback_loop, daemon=True, name="saci-telegram-callbacks").start()
    print("=" * 58)
    print("SACI ACCSESOIRE — Local store server")
    print(f"Store: http://{HOST}:{PORT}/")
    print(f"Admin: http://{HOST}:{PORT}/admin")
    print(f"Health: http://{HOST}:{PORT}/health")
    print(f"Database: {DB_PATH}")
    print("Stop with Ctrl+C")
    print("=" * 58)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\nStopping server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    run_server()
