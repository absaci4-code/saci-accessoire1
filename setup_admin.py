import getpass
import re
from server import init_db, setup_admin


def main():
    init_db()
    print("إنشاء حساب مدير SACI ACCSESOIRE")
    username = input("اسم المستخدم [admin]: ").strip() or "admin"
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,40}", username):
        raise SystemExit("اسم المستخدم يجب أن يحتوي على 3 إلى 40 حرفاً/رقماً.")
    password = getpass.getpass("كلمة المرور (12 حرفاً على الأقل): ")
    confirm = getpass.getpass("تأكيد كلمة المرور: ")
    if password != confirm:
        raise SystemExit("كلمتا المرور غير متطابقتين.")
    setup_admin(username, password)
    print("تم إنشاء حساب المدير في قاعدة البيانات المحلية.")
    print("احتفظ بكلمة المرور بأمان. لن يتم عرضها أو تخزينها كنص صريح.")


if __name__ == "__main__":
    main()
