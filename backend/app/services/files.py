"""Files on homework and notes. Types are an allow-list checked against the content, not just the name, and are
always served as a download with a fixed type, so an uploaded page or script can never run in a user's browser."""
import os
import re
from urllib.parse import quote

from fastapi import HTTPException, UploadFile
from fastapi.responses import Response
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from ..models import LearnerPhoto, LmsFile, Tenant
from . import antivirus, billing, storage

MAX_BYTES = 10 * 1024 * 1024
MAX_FILES = 5
ZIP, OLE = b"PK\x03\x04", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
OOXML = "application/vnd.openxmlformats-officedocument."
TYPES = {  # extension -> (content type, how the file must start)
    "pdf": ("application/pdf", b"%PDF-"), "jpg": ("image/jpeg", b"\xff\xd8\xff"),
    "jpeg": ("image/jpeg", b"\xff\xd8\xff"), "png": ("image/png", b"\x89PNG\r\n\x1a\n"),
    "webp": ("image/webp", b"RIFF"),
    "docx": (OOXML + "wordprocessingml.document", ZIP), "xlsx": (OOXML + "spreadsheetml.sheet", ZIP),
    "pptx": (OOXML + "presentationml.presentation", ZIP), "doc": ("application/msword", OLE),
    "xls": ("application/vnd.ms-excel", OLE), "ppt": ("application/vnd.ms-powerpoint", OLE),
    "txt": ("text/plain", b""),
}


def read_upload(up: UploadFile) -> dict:
    """Check an upload and return the LmsFile fields for it."""
    name = re.sub(r"[\x00-\x1f\x7f\"]", "", os.path.basename((up.filename or "").replace("\\", "/"))).strip() or "file"
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in TYPES:
        raise HTTPException(422, f"{name}: use a photo (JPG, PNG), PDF, Word, Excel, PowerPoint or text file")
    data = up.file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, f"{name} is too large ({MAX_BYTES // 1024 // 1024} MB at most)")
    if not data:
        raise HTTPException(422, f"{name} is empty")
    ctype, magic = TYPES[ext]
    if not data.startswith(magic) or (ext == "webp" and data[8:12] != b"WEBP") or (ext == "txt" and b"\x00" in data):
        raise HTTPException(422, f"{name} is not really a {ext.upper()} file")
    antivirus.check(name, data)
    stem = name[: -len(ext) - 1][:190]
    return {"filename": f"{stem}.{ext}", "content_type": ctype, "size": len(data), "data": data}


def photo_bytes(db: Session, tenant_id: int) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(LearnerPhoto.size), 0))
                         .where(LearnerPhoto.tenant_id == tenant_id)))


def used_bytes(db: Session, tenant_id: int) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(LmsFile.size), 0)).where(LmsFile.tenant_id == tenant_id))) \
        + photo_bytes(db, tenant_id)


PHOTO_MAX = 2 * 1024 * 1024
PHOTO_TYPES = {"image/jpeg": b"\xff\xd8\xff", "image/png": b"\x89PNG\r\n\x1a\n", "image/webp": b"RIFF"}


def read_photo(up: UploadFile) -> tuple[str, bytes]:
    """A passport photo: JPEG, PNG or WebP by its content, at most 2 MB. The page shrinks it before sending."""
    data = up.file.read(PHOTO_MAX + 1)
    if len(data) > PHOTO_MAX:
        raise HTTPException(413, "The photo is too large (2 MB at most)")
    for ctype, magic in PHOTO_TYPES.items():
        if data.startswith(magic) and (ctype != "image/webp" or data[8:12] == b"WEBP"):
            antivirus.check("The photo", data)
            return ctype, data
    raise HTTPException(422, "Use a JPG, PNG or WebP photo")


def as_image(ctype: str, data: bytes) -> Response:
    """Shown in the page, so only ever an image type, and never sniffed as anything else."""
    return Response(data, media_type=ctype, headers={"X-Content-Type-Options": "nosniff",
                                                     "Content-Security-Policy": "default-src 'none'",
                                                     "Cache-Control": "private, max-age=300"})


def _nice(n: int) -> str:
    return f"{n / 1024 ** 3:.1f} GB" if n >= 1024 ** 3 else f"{n / 1024 ** 2:.0f} MB"


def make_room(db: Session, tenant_id: int, more: int) -> None:
    """Refuse an upload that would take the school over its file space. Holds a lock until the transaction
    ends, so two uploads at once cannot both take the last of it."""
    db.execute(text("SELECT pg_advisory_xact_lock(60091, :t)"), {"t": tenant_id})
    limit, used = billing.storage_limit(db.get(Tenant, tenant_id)), used_bytes(db, tenant_id)
    if used + more > limit:
        raise HTTPException(413, f"The school's file space is full: {_nice(used)} of {_nice(limit)} is used and this "
                                 f"needs {_nice(max(more, 1024 ** 2))}. The school office can clear old work under "
                                 "Homework & quizzes, File space.")


def attach(db: Session, tenant_id: int, user_id: int, files: list[UploadFile], **owner) -> list[LmsFile]:
    """Attach uploads to one owner (assignment_id, resource_id or submission_id), up to MAX_FILES in all."""
    (col, owner_id), = owner.items()
    have = db.scalar(select(func.count()).select_from(LmsFile).where(getattr(LmsFile, col) == owner_id)) or 0
    if not files:
        raise HTTPException(422, "Choose a file")
    if have + len(files) > MAX_FILES:
        raise HTTPException(422, f"At most {MAX_FILES} files")
    checked = [read_upload(f) for f in files]
    rows = []
    for c in checked:
        data = c.pop("data")
        rows.append(LmsFile(tenant_id=tenant_id, uploaded_by=user_id, **owner, **c))
        rows[-1]._bytes = data
    make_room(db, tenant_id, sum(r.size for r in rows))
    for r in rows:
        keep(r, tenant_id, r._bytes)
    db.add_all(rows)
    db.flush()
    return rows


def file_out(f: LmsFile) -> dict:
    return {"id": f.id, "name": f.filename, "type": f.content_type, "size": f.size}


def by_owner(db: Session, col: str, ids) -> dict[int, list[dict]]:
    """{owner id: [files]} without loading the bytes."""
    out: dict[int, list[dict]] = {}
    for f in db.scalars(select(LmsFile).where(getattr(LmsFile, col).in_(list(ids) or [0])).order_by(LmsFile.id)):
        out.setdefault(getattr(f, col), []).append(file_out(f))
    return out


def keep(row: LmsFile | LearnerPhoto, tenant_id: int, data: bytes) -> None:
    """Put a file's bytes where this server keeps files: the bucket (ELIMU_FILE_STORAGE=s3) or the row itself.
    A bucket object whose transaction then fails is removed by the daily sweep (system.tidy)."""
    if storage.enabled():
        key = storage.new_key(tenant_id)
        try:
            storage.put(key, data, row.content_type)
        except storage.StorageError as exc:
            raise HTTPException(503, f"{exc}. Try again in a few minutes.") from exc
        row.storage_key, row.data = key, None
    else:
        row.storage_key, row.data = None, data


def contents(row: LmsFile | LearnerPhoto) -> bytes:
    """A file's bytes, wherever they are. Files from before a move to the bucket are still in the database."""
    if row.storage_key is None:
        return row.data or b""
    try:
        return storage.get(row.storage_key)
    except storage.StorageError as exc:
        raise HTTPException(503, f"{exc}. Try again in a few minutes.") from exc


def as_download(f: LmsFile) -> Response:
    return Response(contents(f), media_type=f.content_type, headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(f.filename)}",
        "X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600"})
