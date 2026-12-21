"""Where homework files and learner photos are kept.

ELIMU_FILE_STORAGE=database (the default): the bytes are in Postgres, covered by row-level security and backups.
ELIMU_FILE_STORAGE=s3: new files go to an S3-compatible bucket (Cloudflare R2, AWS S3, Backblaze B2, MinIO) and
the database keeps only the key. The database and its backups stay small however much homework is handed in.
Files already in the database are still read from there; `python -m app.manage move-files` moves them.

Requests are signed here with AWS Signature V4 (hashlib/hmac), so no AWS library is needed. Keys are
t<school>/<random>, never a file name, and the bucket must be private: files are only ever handed out by the API,
after its own checks.
"""
import hashlib
import hmac
import logging
import secrets
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit

import httpx

from ..config import get_settings

log = logging.getLogger(__name__)


class StorageError(Exception):
    pass


def enabled() -> bool:
    return get_settings().file_storage == "s3"


def new_key(tenant_id: int) -> str:
    return f"t{tenant_id}/{secrets.token_urlsafe(18)}"


def _sign(method: str, url: str, body: bytes = b"", query: dict | None = None) -> dict:
    """Signature V4 headers for one request."""
    s = get_settings()
    parts = urlsplit(url)
    t = datetime.now(timezone.utc)
    amz_date, day = t.strftime("%Y%m%dT%H%M%SZ"), t.strftime("%Y%m%d")
    payload = hashlib.sha256(body).hexdigest()
    q = "&".join(f"{quote(k, safe='-_.~')}={quote(str(v), safe='-_.~')}" for k, v in sorted((query or {}).items()))
    headers = {"host": parts.netloc, "x-amz-content-sha256": payload, "x-amz-date": amz_date}
    signed = ";".join(sorted(headers))
    canonical = "\n".join([method, quote(parts.path or "/", safe="/-_.~"), q,
                           "".join(f"{k}:{headers[k]}\n" for k in sorted(headers)), signed, payload])
    scope = f"{day}/{s.s3_region}/s3/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    key = f"AWS4{s.s3_secret_key}".encode()
    for part in (day, s.s3_region, "s3", "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    sig = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    headers["authorization"] = (f"AWS4-HMAC-SHA256 Credential={s.s3_access_key}/{scope}, SignedHeaders={signed}, "
                                f"Signature={sig}")
    del headers["host"]
    return headers


def _url(key: str = "") -> str:
    s = get_settings()
    return f"{s.s3_endpoint.rstrip('/')}/{s.s3_bucket}/{key}" if key else f"{s.s3_endpoint.rstrip('/')}/{s.s3_bucket}"


def _call(method: str, key: str = "", body: bytes = b"", query: dict | None = None,
          extra: dict | None = None) -> httpx.Response:
    url = _url(key)
    headers = {**_sign(method, url, body, query), **(extra or {})}
    try:
        r = httpx.request(method, url, params=query, content=body or None, headers=headers,
                          timeout=get_settings().s3_timeout)
    except httpx.HTTPError as exc:
        raise StorageError(f"File storage cannot be reached ({type(exc).__name__})") from exc
    if r.status_code >= 400 and not (method == "DELETE" and r.status_code == 404):
        raise StorageError(f"File storage refused {method} ({r.status_code})")
    return r


def put(key: str, data: bytes, content_type: str) -> None:
    _call("PUT", key, data, extra={"content-type": content_type})


def get(key: str) -> bytes:
    return _call("GET", key).content


def delete(key: str) -> None:
    _call("DELETE", key)


def keys(prefix: str = "") -> list[tuple[str, datetime]]:
    """Every object under a prefix, with when it was written (ListObjectsV2, 1000 at a time)."""
    out, token = [], None
    while True:
        q = {"list-type": "2", "prefix": prefix, **({"continuation-token": token} if token else {})}
        root = ET.fromstring(_call("GET", query=q).content)
        ns = {"s": root.tag.split("}")[0].strip("{")} if root.tag.startswith("{") else {}
        p = "s:" if ns else ""
        for c in root.findall(f"{p}Contents", ns):
            when = datetime.fromisoformat(c.findtext(f"{p}LastModified", "", ns).replace("Z", "+00:00"))
            out.append((c.findtext(f"{p}Key", "", ns), when))
        if (root.findtext(f"{p}IsTruncated", "false", ns) or "").lower() != "true":
            return out
        token = root.findtext(f"{p}NextContinuationToken", None, ns)


def check() -> str:
    """For the configuration check: write, read back and delete a small object."""
    key = f"health/{secrets.token_hex(6)}"
    put(key, b"ok", "text/plain")
    try:
        if get(key) != b"ok":
            raise StorageError("File storage gave back different bytes")
    finally:
        delete(key)
    return "ok"
