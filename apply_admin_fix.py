from datetime import datetime
from pathlib import Path
import shutil
import sys

root = Path(__file__).resolve().parent
server = root / 'server.py'
target = root / 'assets' / 'admin.js'
source = root / 'admin.js.updated'

if not server.is_file() or not (root / 'admin.html').is_file():
    print('خطأ: استخرج هذا الملف داخل مجلد SACI_ACCSESOIRE_NEW الصحيح بجانب server.py و admin.html.')
    sys.exit(1)
if not target.is_file():
    print('خطأ: لم أجد assets\\admin.js. لم يتم تعديل أي ملف.')
    sys.exit(1)

backup = target.with_name(f"admin_before_category_fix_{datetime.now():%Y%m%d_%H%M%S}.js")
shutil.copy2(target, backup)
shutil.copy2(source, target)
print('تم تحديث واجهة لوحة الإدارة.')
print(f'نسخة احتياطية: {backup}')
print('لم يتم تعديل قاعدة البيانات أو المنتجات أو الطلبات أو الصور.')
print('أوقف الخادم ثم أعد تشغيله، وبعدها افتح لوحة الإدارة واضغط Ctrl+F5.')
