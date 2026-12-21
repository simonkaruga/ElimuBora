"""Set-up and rescue commands for whoever runs the server.

    python -m app.manage check                                   is the configuration ready to go live?
    python -m app.manage create-admin --phone 07.. --name "..."  an Avinaya admin for the partner portal
    python -m app.manage list-admins                             who controls the platform, and their two-step sign-in
    python -m app.manage remove-admin --phone 07..               take platform control away from an account

Only someone with access to this server can create or remove platform admins: there is no way to do it from
the website, so control of the platform stays with Avinaya.
    python -m app.manage test-alert                              send a test alert to the webhook and phones
    python -m app.manage test-storage                            write, read and delete a file in the bucket
    python -m app.manage move-files [--school ID]                move homework files and photos into the bucket
    python -m app.manage close-parent --phone 07.. [--undo]      delete a parent's app account when they ask
"""
import argparse
import getpass
import sys

from sqlalchemy import delete, func, select, text

from .config import get_settings, problems
from .db import SessionLocal
from .models import Guardian, Membership, PlatformUser, PushDevice, PushMessage, User, UserMfa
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


def test_mpesa(phone_raw: str | None) -> int:
    """Prove the Daraja keys work: get an access token, and with --phone send a KES 1 payment prompt to that
    phone from ElimuBora's paybill (ELIMU_PLATFORM_PAYBILL). The prompt is real: paying it moves KES 1."""
    from .services import mpesa
    s = get_settings()
    if s.mpesa_env == "simulate":
        print("ELIMU_MPESA_ENV is simulate: set it to sandbox or production first")
        return 1
    try:
        mpesa._token()
    except Exception as exc:  # noqa: BLE001 - report any failure in plain words
        print(f"FAILED: Safaricom refused the consumer key and secret ({exc.__class__.__name__}). Check "
              f"ELIMU_MPESA_CONSUMER_KEY, ELIMU_MPESA_CONSUMER_SECRET and that ELIMU_MPESA_ENV={s.mpesa_env} matches "
              f"the app they come from.")
        return 1
    print(f"OK: Daraja ({s.mpesa_env}) accepted the consumer key and secret")
    if not s.public_base_url.startswith("https://"):
        print("WARNING: ELIMU_PUBLIC_BASE_URL is not https, so Safaricom cannot tell the system about payments")
    if not phone_raw:
        print("Add --phone 07... to send a KES 1 payment prompt and test the whole path")
        return 0
    phone = normalize_phone(phone_raw)
    if not phone:
        print("Enter a valid Kenyan phone number")
        return 1
    try:
        _, checkout = mpesa.request_stk(s.platform_paybill, s.platform_mpesa_passkey or s.mpesa_passkey, phone, 1,
                                        "TEST", "ElimuBora test")
    except Exception as exc:  # noqa: BLE001
        print(f"FAILED: the payment prompt was refused: {exc}. Check ELIMU_PLATFORM_PAYBILL and the passkey.")
        return 1
    print(f"OK: a KES 1 prompt was sent to {phone} (request {checkout}). Enter the PIN on the phone; the result "
          f"arrives at {s.public_base_url}/api/mpesa/... and shows in the API log.")
    return 0


def test_sms(phone_raw: str) -> int:
    """Send one real SMS through the configured provider and say what happened."""
    from .services import messaging
    s = get_settings()
    if s.sms_provider != "africastalking" or not s.at_api_key:
        print("SMS are only written to the log: set ELIMU_SMS_PROVIDER=africastalking, ELIMU_AT_USERNAME and "
              "ELIMU_AT_API_KEY first")
        return 1
    with SessionLocal() as db:
        msg = messaging.send(db, None, phone_raw, "ElimuBora: this is a test message. SMS is working.", kind="test")
        if msg is None:
            print("Enter a valid Kenyan phone number")
            return 1
        db.commit()
        if msg.status == "sent":
            print(f"OK: Africa's Talking accepted it (id {msg.provider_ref}). It should arrive within a minute.")
            return 0
        print(f"FAILED: {msg.error}. Check the username, API key, sender ID and the account balance.")
        return 1


def test_storage() -> int:
    from .services import storage
    if not storage.enabled():
        print("Files are kept in the database: set ELIMU_FILE_STORAGE=s3 and the ELIMU_S3_* settings first")
        return 1
    try:
        storage.check()
    except storage.StorageError as exc:
        print(f"FAILED: {exc}. Check the endpoint, bucket name, region and keys.")
        return 1
    print("OK: the bucket can be written, read and cleaned up.")
    return 0


def move_files(school: int | None = None) -> int:
    """Copy each file still in the database to the bucket, read it back to compare, and only then empty the
    database copy. One file per transaction, so it can be stopped and started again at any time."""
    import hashlib
    from .models import LearnerPhoto, LmsFile
    from .services import storage
    if test_storage():
        return 1
    moved = 0
    for model in (LmsFile, LearnerPhoto):
        with SessionLocal() as db:
            q = select(model.id).where(model.storage_key.is_(None), model.data.is_not(None))
            ids = db.scalars((q.where(model.tenant_id == school) if school else q).order_by(model.id)).all()
        for fid in ids:
            with SessionLocal() as db:
                row = db.get(model, fid, with_for_update=True)
                if row is None or row.storage_key is not None or row.data is None:
                    continue
                key = storage.new_key(row.tenant_id)
                storage.put(key, row.data, row.content_type)
                if hashlib.sha256(storage.get(key)).digest() != hashlib.sha256(row.data).digest():
                    storage.delete(key)
                    print(f"FAILED: {model.__tablename__} {fid} came back different; left in the database")
                    return 1
                row.storage_key, row.data = key, None
                db.commit()
                moved += 1
                if moved % 100 == 0:
                    print(f"{moved} moved")
    print(f"Done: {moved} file(s) moved to the bucket. Run VACUUM FULL lms_files, learner_photos in a quiet hour "
          "to give the space back to the disk.")
    return 0


def close_parent(phone_raw: str, undo: bool = False) -> int:
    """A parent asked to delete their app account (the privacy page promises it within 30 days). Their sign-in to
    every school is switched off, their phones stop getting notifications and every open session ends. The
    school's records of the child stay: they are the school's, kept by law. Signing in again with a code does not
    bring the account back; --undo does, if the parent changes their mind."""
    phone = normalize_phone(phone_raw)
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.phone == phone))
        rows = db.scalars(select(Membership).where(Membership.user_id == user.id, Membership.role == "parent")
                          ).all() if user else []
        if not rows:
            print(f"{phone_raw} has no parent account")
            return 1
        for m in rows:
            m.is_active = undo
        if not undo:
            db.execute(delete(PushDevice).where(PushDevice.user_id == user.id))
            db.execute(delete(PushMessage).where(PushMessage.user_id == user.id))
            for g in db.scalars(select(Guardian).where(Guardian.user_id == user.id)):
                g.user_id = None
            user.session_version = User.session_version + 1
        db.commit()
        if undo:
            print(f"{phone}: parent account open again at {len(rows)} school(s)")
        else:
            print(f"{phone}: parent account closed at {len(rows)} school(s), notifications stopped, signed out "
                  "everywhere. The schools keep the children's records.")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(prog="python -m app.manage")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    sub.add_parser("test-alert")
    sub.add_parser("test-storage")
    mv = sub.add_parser("move-files")
    mv.add_argument("--school", type=int, help="only this school's files (its id in the partner portal)")
    sub.add_parser("list-admins")
    r = sub.add_parser("remove-admin")
    r.add_argument("--phone", required=True)
    a = sub.add_parser("create-admin")
    a.add_argument("--phone", required=True)
    a.add_argument("--name", required=True)
    cp = sub.add_parser("close-parent")
    cp.add_argument("--phone", required=True)
    cp.add_argument("--undo", action="store_true", help="open the account again")
    m = sub.add_parser("test-mpesa")
    m.add_argument("--phone", help="send a KES 1 payment prompt to this phone")
    t = sub.add_parser("test-sms")
    t.add_argument("--phone", required=True)
    args = p.parse_args()
    if args.cmd == "test-mpesa":
        return test_mpesa(args.phone)
    if args.cmd == "test-sms":
        return test_sms(args.phone)
    if args.cmd == "test-storage":
        return test_storage()
    if args.cmd == "move-files":
        return move_files(args.school)
    if args.cmd == "check":
        return check()
    if args.cmd == "create-admin":
        return create_admin(args.phone, args.name)
    if args.cmd == "list-admins":
        return list_admins()
    if args.cmd == "remove-admin":
        return remove_admin(args.phone)
    if args.cmd == "close-parent":
        return close_parent(args.phone, args.undo)
    s = get_settings()
    if not s.alert_webhook_url and not s.alert_phones:
        print("Set ELIMU_ALERT_WEBHOOK_URL or ELIMU_ALERT_PHONES first")
        return 1
    ok = errors.notify("ElimuBora: this is a test alert. Alerts are working.")
    print("Sent." if ok else "It could not be sent; see the log.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
