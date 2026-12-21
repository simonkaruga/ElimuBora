"""Virus scanning of uploaded files with ClamAV's clamd, over its INSTREAM protocol (no extra library).

Set ELIMU_CLAMAV_HOST (and ELIMU_CLAMAV_PORT, 3310 by default) to turn it on; the compose file has a clamav
service under the `antivirus` profile. With it on, a file is refused when clamd finds something, and also when
clamd cannot be reached (ELIMU_CLAMAV_REQUIRED, on by default), so nothing unscanned slips in."""
import logging
import socket
import struct

from fastapi import HTTPException

from ..config import get_settings

log = logging.getLogger("elimubora.antivirus")
CHUNK = 64 * 1024


def enabled() -> bool:
    return bool(get_settings().clamav_host)


def scan(data: bytes) -> str | None:
    """The name of what clamd found, or None when the file is clean. Raises OSError when clamd cannot answer."""
    s = get_settings()
    with socket.create_connection((s.clamav_host, s.clamav_port), timeout=s.clamav_timeout) as sock:
        sock.sendall(b"zINSTREAM\0")
        for i in range(0, len(data), CHUNK):
            part = data[i:i + CHUNK]
            sock.sendall(struct.pack(">I", len(part)) + part)
        sock.sendall(struct.pack(">I", 0))
        reply = b""
        while not reply.endswith(b"\0"):
            got = sock.recv(4096)
            if not got:
                break
            reply += got
    answer = reply.rstrip(b"\0").decode(errors="replace").strip()  # "stream: OK" or "stream: Eicar-Sig FOUND"
    if answer.endswith("OK"):
        return None
    if answer.endswith("FOUND"):
        return answer.split(":", 1)[-1].rsplit(" ", 1)[0].strip() or "a virus"
    raise OSError(f"clamd said: {answer[:200]}")


def check(name: str, data: bytes) -> None:
    """Refuse an infected upload (422), or any upload while the scanner is required but down (503)."""
    if not enabled():
        return
    try:
        found = scan(data)
    except OSError as exc:
        log.warning("virus scan unavailable: %s", exc)
        if get_settings().clamav_required:
            raise HTTPException(503, "Files cannot be checked for viruses right now, so uploads are paused. "
                                     "Try again in a few minutes.")
        return
    if found:
        log.warning("refused an infected upload (%s): %s", name, found)
        raise HTTPException(422, f"{name} was refused: the virus scanner found {found} in it")
