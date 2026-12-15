"""Files on homework and notes. Types are an allow-list checked against the content, not just the name, and are
always served as a download with a fixed type, so an uploaded page or script can never run in a user's browser."""
import os
import re
from urllib.parse import quote

from fastapi import HTTPException, UploadFile
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import LmsFile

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
    stem = name[: -len(ext) - 1][:190]
    return {"filename": f"{stem}.{ext}", "content_type": ctype, "size": len(data), "data": data}


def attach(db: Session, tenant_id: int, user_id: int, files: list[UploadFile], **owner) -> list[LmsFile]:
    """Attach uploads to one owner (assignment_id, resource_id or submission_id), up to MAX_FILES in all."""
    (col, owner_id), = owner.items()
    have = db.scalar(select(func.count()).select_from(LmsFile).where(getattr(LmsFile, col) == owner_id)) or 0
    if not files:
        raise HTTPException(422, "Choose a file")
    if have + len(files) > MAX_FILES:
        raise HTTPException(422, f"At most {MAX_FILES} files")
    rows = [LmsFile(tenant_id=tenant_id, uploaded_by=user_id, **owner, **read_upload(f)) for f in files]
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


def as_download(f: LmsFile) -> Response:
    return Response(f.data, media_type=f.content_type, headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(f.filename)}",
        "X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600"})
