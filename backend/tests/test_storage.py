"""Homework files and photos in an S3-compatible bucket (ELIMU_FILE_STORAGE=s3). The bucket here is a dict standing in
for the real one; the signing code was checked against a real S3 server (see README, File storage)."""
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app import manage
from app.db import SessionLocal
from app.models import LearnerPhoto, LmsFile
from app.services import storage, system
from app.util import now

from tests.test_phase7 import PDF, up

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64


@pytest.fixture
def bucket(monkeypatch):
    objects: dict[str, tuple[bytes, object]] = {}
    monkeypatch.setattr(storage, "enabled", lambda: True)
    monkeypatch.setattr(storage, "put", lambda key, data, ctype: objects.__setitem__(key, (data, now())))
    monkeypatch.setattr(storage, "delete", lambda key: objects.pop(key, None))
    monkeypatch.setattr(storage, "keys", lambda prefix="": [(k, w) for k, (_, w) in objects.items() if k.startswith(prefix)])
    monkeypatch.setattr(storage, "check", lambda: "ok")

    def get(key):
        if key not in objects:
            raise storage.StorageError("File storage refused GET (404)")
        return objects[key][0]
    monkeypatch.setattr(storage, "get", get)
    return objects


def test_files_and_photos_go_to_the_bucket_and_come_back(school, client, bucket):
    a = school.post("/api/lms/assignments", {"grade_id": school.grade()["id"], "title": "Map work",
                                             "due_on": str(date.today() + timedelta(days=1)), "max_score": 10})
    f = up(school, f"/api/lms/assignments/{a['id']}/files", ("Map sheet.pdf", PDF))[0]
    with SessionLocal() as db:
        row = db.get(LmsFile, f["id"])
        assert row.data is None and row.storage_key.startswith(f"t{row.tenant_id}/") and "Map" not in row.storage_key
        assert bucket[row.storage_key][0] == PDF
    r = client.get(f"/api/lms/files/{f['id']}", headers=school.h)
    assert r.status_code == 200 and r.content == PDF

    l = school.learner("ST1")
    assert client.put(f"/api/learners/{l['id']}/photo", headers=school.h,
                      files={"file": ("p.jpg", JPEG, "image/jpeg")}).status_code == 200
    with SessionLocal() as db:
        p = db.scalar(select(LearnerPhoto).where(LearnerPhoto.learner_id == l["id"]))
        assert p.data is None and bucket[p.storage_key][0] == JPEG
    assert client.get(f"/api/learners/{l['id']}/photo", headers=school.h).content == JPEG

    # the bucket is down: a clear "try again", not a crash, and nothing half-saved
    def down(*a, **kw):
        raise storage.StorageError("File storage cannot be reached (ConnectError)")
    bucket_get, storage.get = storage.get, down
    try:
        r = client.get(f"/api/lms/files/{f['id']}", headers=school.h)
        assert r.status_code == 503 and "Try again" in r.json()["detail"]
    finally:
        storage.get = bucket_get


def test_moving_old_files_and_sweeping_unused_ones(school, client, bucket, monkeypatch):
    a = school.post("/api/lms/assignments", {"grade_id": school.grade()["id"], "title": "Old work",
                                             "due_on": str(date.today() + timedelta(days=1)), "max_score": 10})
    monkeypatch.setattr(storage, "enabled", lambda: False)  # uploaded while files were still in the database
    f = up(school, f"/api/lms/assignments/{a['id']}/files", ("Old.pdf", PDF))[0]
    with SessionLocal() as db:
        assert db.get(LmsFile, f["id"]).data == PDF
    monkeypatch.setattr(storage, "enabled", lambda: True)

    with SessionLocal() as db:
        tid = db.get(LmsFile, f["id"]).tenant_id
    assert manage.move_files(tid) == 0
    with SessionLocal() as db:
        row = db.get(LmsFile, f["id"])
        assert row.data is None and bucket[row.storage_key][0] == PDF
        key = row.storage_key
    assert client.get(f"/api/lms/files/{f['id']}", headers=school.h).content == PDF

    # the sweep: an unused object older than a day goes, a fresh one (an upload in progress) and used ones stay
    bucket["t999/stale"] = (b"x", now() - timedelta(days=2))
    bucket["t999/fresh"] = (b"x", now())
    bucket[key] = (PDF, now() - timedelta(days=5))
    with SessionLocal() as db:
        system.sweep_storage(db)
    assert "t999/stale" not in bucket and "t999/fresh" in bucket and key in bucket
