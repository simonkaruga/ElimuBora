"""Set-up and rescue commands for whoever runs the server.

    python -m app.manage check                                   is the configuration ready to go live?
    python -m app.manage create-admin --phone 07.. --name "..."  an Avinaya admin for the partner portal
    python -m app.manage list-admins                             who controls the platform, and their two-step sign-in
    python -m app.manage remove-admin --phone 07..               take platform control away from an account

Only someone with access to this server can create or remove platform admins: there is no way to do it from
the website, so control of the platform stays with Avinaya.
    python -m app.manage test-alert                              send a test alert to the webhook and phones
"""
import argparse
import getpass
import sys

from sqlalchemy import func, select, text

from .config import get_settings, problems
from .db import SessionLocal
from .models import PlatformUser, User, UserMfa
from .security import hash_password
from .services import errors
from .util import normalize_phone


def check() -> int:
    with SessionLocal() as db:
        bypass = db.scalar(text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user"))
    stop, warn = problems(get_settings(), "bypassed" if bypass else "enforced")
    if get_settings().debug:
        stop.insert(0, "Set ELIMU_DEBUG=false: sign-in codes are shown on screen in debug mode")
    with SessionLocal() as db:
        bare = db.scalars(select(User.phone).join(PlatformUser, PlatformUser.user_id == User.id)
                          .outerjoin(UserMfa, (UserMfa.user_id == User.id) & UserMfa.enabled_at.is_not(None))
                          .where(PlatformUser.role == "admin", PlatformUser.is_active, UserMfa.id.is_(None))).all()
    if bare:
        warn.append(f"Platform admins without two-step sign-in (they must turn it on at /platform): {', '.join(p or '?' for p in bare)}")
    if not get_settings().platform_admin_mfa:
        warn.append("ELIMU_PLATFORM_ADMIN_MFA is off: platform admins can sign in with a password alone")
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


def list_admins() -> int:
    with SessionLocal() as db:
        rows = db.execute(select(User.full_name, User.phone, User.email, PlatformUser.is_active, UserMfa.enabled_at)
                          .join(PlatformUser, PlatformUser.user_id == User.id)
                          .outerjoin(UserMfa, UserMfa.user_id == User.id)
                          .where(PlatformUser.role == "admin").order_by(User.full_name)).all()
    if not rows:
        print("No platform admins yet. Add one with: python -m app.manage create-admin --phone 07.. --name \"...\"")
        return 0
    for name, phone, email, active, mfa_on in rows:
        print(f"{phone or email or '?':16} {name:30} {'active' if active else 'removed':8} "
              f"{'two-step on' if mfa_on else 'TWO-STEP OFF'}")
    return 0


def remove_admin(phone_raw: str) -> int:
    phone = normalize_phone(phone_raw)
    with SessionLocal() as db:
        row = db.execute(select(PlatformUser, User).join(User, User.id == PlatformUser.user_id)
                         .where(User.phone == phone, PlatformUser.role == "admin")).first()
        if row is None:
            print(f"{phone_raw} is not a platform admin")
            return 1
        pu, user = row
        others = db.scalar(select(func.count()).select_from(PlatformUser)
                           .where(PlatformUser.role == "admin", PlatformUser.is_active, PlatformUser.id != pu.id))
        if not others:
            print("That is the last active admin: add another with create-admin first, so nobody is locked out")
            return 1
        pu.is_active = False
        user.session_version = User.session_version + 1  # signs them out of the portal everywhere, now
        db.commit()
    print(f"{phone} no longer has platform control and was signed out everywhere")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(prog="python -m app.manage")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    sub.add_parser("test-alert")
    sub.add_parser("list-admins")
    r = sub.add_parser("remove-admin")
    r.add_argument("--phone", required=True)
    a = sub.add_parser("create-admin")
    a.add_argument("--phone", required=True)
    a.add_argument("--name", required=True)
    args = p.parse_args()
    if args.cmd == "check":
        return check()
    if args.cmd == "create-admin":
        return create_admin(args.phone, args.name)
    if args.cmd == "list-admins":
        return list_admins()
    if args.cmd == "remove-admin":
        return remove_admin(args.phone)
    s = get_settings()
    if not s.alert_webhook_url and not s.alert_phones:
        print("Set ELIMU_ALERT_WEBHOOK_URL or ELIMU_ALERT_PHONES first")
        return 1
    ok = errors.notify("ElimuBora: this is a test alert. Alerts are working.")
    print("Sent." if ok else "It could not be sent; see the log.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
