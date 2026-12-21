"""Set-up and rescue commands for whoever runs the server.

    python -m app.manage check                                   is the configuration ready to go live?
    python -m app.manage create-admin --phone 07.. --name "..."  first ElimuBora admin (partner portal)
    python -m app.manage test-alert                              send a test alert to the webhook and phones
"""
import argparse
import getpass
import sys

from sqlalchemy import select, text

from .config import get_settings, problems
from .db import SessionLocal
from .models import PlatformUser, User
from .security import hash_password
from .services import errors
from .util import normalize_phone


def check() -> int:
    with SessionLocal() as db:
        bypass = db.scalar(text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user"))
    stop, warn = problems(get_settings(), "bypassed" if bypass else "enforced")
    if get_settings().debug:
        stop.insert(0, "Set ELIMU_DEBUG=false: sign-in codes are shown on screen in debug mode")
    for s in stop:
        print("MUST FIX ", s)
    for w in warn:
        print("CHECK    ", w)
    print("Ready to go live." if not stop and not warn else f"{len(stop)} to fix, {len(warn)} to check.")
    return 1 if stop else 0


def create_admin(phone_raw: str, name: str) -> int:
    phone = normalize_phone(phone_raw)
    if not phone:
        print("Enter a valid Kenyan phone number")
        return 1
    password = getpass.getpass("Password (12 characters or more): ") if sys.stdin.isatty() else sys.stdin.readline().strip()
    if len(password) < 12:
        print("Use at least 12 characters")
        return 1
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.phone == phone))
        if user is None:
            user = User(full_name=name, phone=phone, password_hash=hash_password(password))
            db.add(user)
            db.flush()
        else:  # an existing account keeps its name; its password becomes the one just typed
            user.password_hash, user.password_tenant_id = hash_password(password), None
            user.session_version = User.session_version + 1
        pu = db.scalar(select(PlatformUser).where(PlatformUser.user_id == user.id))
        if pu is None:
            db.add(PlatformUser(user_id=user.id, role="admin"))
        else:
            pu.role, pu.is_active = "admin", True
        db.commit()
    print(f"{phone} can now sign in at /platform")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(prog="python -m app.manage")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    sub.add_parser("test-alert")
    a = sub.add_parser("create-admin")
    a.add_argument("--phone", required=True)
    a.add_argument("--name", required=True)
    args = p.parse_args()
    if args.cmd == "check":
        return check()
    if args.cmd == "create-admin":
        return create_admin(args.phone, args.name)
    s = get_settings()
    if not s.alert_webhook_url and not s.alert_phones:
        print("Set ELIMU_ALERT_WEBHOOK_URL or ELIMU_ALERT_PHONES first")
        return 1
    ok = errors.notify("ElimuBora: this is a test alert. Alerts are working.")
    print("Sent." if ok else "It could not be sent; see the log.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
