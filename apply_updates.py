from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

import server

# Prices transcribed from the supplied screenshot.
# Higher column = home delivery; lower column = delivery to the office.
# Only the 27 wilayas visible in the screenshot are configured here.
SCREENSHOT_RATES = {
    23: (850, 530),   # عنابة
    24: (800, 530),   # قالمة
    25: (800, 530),   # قسنطينة
    26: (750, 530),   # المدية
    27: (700, 530),   # مستغانم
    28: (850, 580),   # المسيلة
    29: (700, 530),   # معسكر
    30: (950, 680),   # ورقلة
    31: (700, 530),   # وهران
    32: (1050, 680),  # البيض
    34: (800, 530),   # برج بوعريريج
    35: (750, 530),   # بومرداس
    36: (850, 530),   # الطارف
    38: (700, 530),   # تيسمسيلت
    39: (950, 680),   # الوادي
    40: (800, 530),   # خنشلة
    41: (800, 530),   # سوق أهراس
    42: (750, 530),   # تيبازة
    43: (800, 530),   # ميلة
    44: (600, 530),   # عين الدفلى
    45: (1050, 680),  # النعامة
    46: (750, 530),   # عين تموشنت
    47: (950, 680),   # غرداية
    48: (600, 380),   # غليزان
    51: (950, 680),   # أولاد جلال
    55: (950, 680),   # تقرت
    57: (1000, 680),  # المنيعة
}


def backup_database(db_path: Path) -> Path:
    if not db_path.is_file():
        raise SystemExit(
            f"لم أجد قاعدة البيانات الحالية: {db_path}\n"
            "لم يتم إنشاء قاعدة جديدة أو تعديل أي شيء. تأكد من تشغيل هذا الملف داخل مجلد المتجر الصحيح."
        )
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = db_path.with_name(f"store_before_saci_updates_{stamp}.sqlite3")
    with sqlite3.connect(db_path) as source, sqlite3.connect(backup_path) as target:
        source.backup(target)
    return backup_path


def main() -> None:
    backup = backup_database(server.DB_PATH)
    server.init_db()  # Adds new columns/tables without dropping existing data.

    wilaya_names = {code: name for code, name, _ in server.WILAYAS}
    with server.db() as conn:
        before = {
            "products": conn.execute("SELECT COUNT(*) FROM products").fetchone()[0],
            "orders": conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0],
            "categories": conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0],
        }
        for code, (home_price, office_price) in SCREENSHOT_RATES.items():
            if code not in wilaya_names:
                raise RuntimeError(f"رمز الولاية غير موجود: {code}")
            for method, price in (("home", home_price), ("relay", office_price)):
                conn.execute(
                    """INSERT INTO delivery_rates(wilaya_code,commune,method,price_dzd,active)
                       VALUES(?, '', ?, ?, 1)
                       ON CONFLICT(wilaya_code,commune,method)
                       DO UPDATE SET price_dzd=excluded.price_dzd,active=1""",
                    (code, method, price),
                )
        after = {
            "products": conn.execute("SELECT COUNT(*) FROM products").fetchone()[0],
            "orders": conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0],
            "categories": conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0],
        }
        conn.commit()

    print("تم تطبيق تحديثات SACI بنجاح.")
    print(f"نسخة احتياطية لقاعدة البيانات: {backup}")
    print(f"تعريفات التوصيل التي تم ضبطها: {len(SCREENSHOT_RATES)} ولاية × منزل ومكتب = {len(SCREENSHOT_RATES)*2} تعريفة")
    print(f"المنتجات: {before['products']} -> {after['products']}")
    print(f"الطلبات: {before['orders']} -> {after['orders']}")
    print(f"التصنيفات: {before['categories']} -> {after['categories']}")
    print("لم يتم حذف المنتجات أو الطلبات أو الصور.")
    print("لم تُضبط أسعار الولايات غير الظاهرة في الصورة؛ أضف أسعارها من لوحة الإدارة بعد التحقق منها.")


if __name__ == "__main__":
    main()
