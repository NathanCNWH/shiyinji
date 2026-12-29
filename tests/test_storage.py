"""Temporary server state only. Never connect to addresses entered via the client."""

import shutil
from dataclasses import asdict
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app import external_db, main, storage, storage_admin
from app.store import Store, schema


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setenv("DIARY_ACCESS_KEY", "storage-test-access")
    monkeypatch.setenv("DIARY_LAN_HOST", "")
    for name in (
        "DIARY_STORAGE_APPROVED_SHA256",
        "DIARY_DB_PASSWORD",
        "DIARY_DB_SSL_CA",
        "DIARY_DB_LOOPBACK_PLAIN",
    ):
        monkeypatch.delenv(name, raising=False)


def login(api):
    assert api.post("/api/login", json={"key": "storage-test-access"}).is_success


def test_staging_never_connects_and_requires_approved_fingerprint(
    tmp_path, monkeypatch
):
    state = tmp_path / "state"
    target = tmp_path / "new"
    check = Mock()
    monkeypatch.setattr(external_db, "probe", check)
    plan = storage.Plan(
        "nas",
        str(target),
        engine="mysql",
        sqlite="",
        host="db.example",
        port=3306,
        database="diary",
        user="reader",
    )
    with TestClient(
        main.application(state, worker=False), headers={"x-diary": "1"}
    ) as api:
        assert api.get("/api/storage").status_code == 401
        login(api)
        active = api.get("/api/storage").json()["active"]
        assert active["engine"] == "sqlite"
        assert (
            api.post(
                "/api/storage", json={**asdict(plan), "password": "do-not-store"}
            ).status_code
            == 400
        )
        response = api.post("/api/storage", json=asdict(plan))
        assert response.is_success
        assert (
            response.json()["pending"] == asdict(plan)
            and response.json()["active"] == active
        )
        assert not target.exists() and not (state / storage.ACTIVE).exists()
        assert api.post("/api/storage/check", json={}).status_code == 403
        monkeypatch.setenv("DIARY_STORAGE_APPROVED_SHA256", plan.fingerprint())
        target.mkdir()
        assert api.post("/api/storage/check", json={}).is_success
        check.assert_called_once_with(plan)
        assert api.post(
            "/api/storage", json={**asdict(plan), "host": "elsewhere.example"}
        ).is_success
        assert api.post("/api/storage/check", json={}).status_code == 403
        assert check.call_count == 1
        assert api.get("/api/storage").json()["active"] == active
        assert "do-not-store" not in (state / storage.PENDING).read_text()
    assert Store(state).root == state.resolve()


@pytest.mark.parametrize(
    "change",
    [
        {"location": "unknown"},
        {"root": "relative"},
        {"root": "/mnt/../data"},
        {"root": "smb://user:pass@example/media"},
        {"engine": "bad"},
        {"port": True},
        {"sqlite": "../old.sqlite"},
        {"sqlite": "//server/path/db.sqlite"},
        {
            "engine": "postgresql",
            "port": 5432,
            "host": "host:pass@target",
            "database": "a",
            "user": "b",
        },
        {
            "engine": "mysql",
            "port": 0,
            "host": "db.example",
            "database": "a",
            "user": "b",
        },
        {
            "engine": "mysql",
            "port": 3306,
            "host": "db.example",
            "database": "a",
            "user": "root:pass",
        },
        {"secret": "not-allowed"},
    ],
)
def test_reject_invalid_configuration(change):
    with pytest.raises(storage.StorageError):
        storage.Plan.parse(
            {"location": "local", "root": "/media", "engine": "sqlite", **change}
        )


def seed(state):
    s = Store(state)
    (s.root / "audio" / "capture").mkdir()
    (s.root / "audio" / "capture" / "clean.wav").write_bytes(b"fixture")
    with s.db() as db:
        db.execute("""INSERT INTO recordings(id,name,start_ms,mode,state,created,fingerprint)
                      VALUES('capture','合成录音',1767225600000,'clean','ready','2026-01-01','unique')""")
        db.execute(
            "INSERT INTO clips VALUES('clip','capture',1767225600000,1767225605000,'','clean.wav',1)"
        )
        db.execute("""INSERT INTO lines(id,clip,start_ms,end_ms,speaker,text)
                    VALUES(1,'clip',1767225600000,1767225603000,'未确认','测试录音')""")
        db.execute(
            "INSERT INTO line_text_versions(line_id,version,text) VALUES(1,1,'测试文稿')"
        )
        db.execute("INSERT INTO family_members(name) VALUES('测试人')")
        db.execute(
            "INSERT INTO speaker_features VALUES(1,'mock',2300,?,1)",
            (bytes(range(256)),),
        )
        db.execute("INSERT INTO member_samples(line_id,member_id) VALUES(1,1)")
        db.execute(
            "INSERT OR IGNORE INTO daily(day,state) VALUES('2026-01-01','ready')"
        )
        db.execute(
            "INSERT INTO highlights VALUES('h','2026-01-01','clip',1767225600000,1767225603000,'标题','类别','理由','原话',1,1,1,1)"
        )
    return s


def test_explicit_sqlite_copy_activation_and_fail_closed(tmp_path):
    s = seed(tmp_path / "state")
    state = s.state_root
    target = tmp_path / "new"
    target.mkdir()
    plan = storage.Plan("nas", str(target), sqlite="new.sqlite")
    storage._save(state / storage.PENDING, plan)
    approval = storage_admin.execute("fingerprint", state)
    with pytest.raises(storage.StorageError):
        storage_admin.execute("prepare", state, "wrong")
    storage_admin.execute("prepare", state, approval)
    with pytest.raises(storage.StorageError, match="媒体"):
        storage_admin.execute("activate", state, approval)
    shutil.copytree(state / "audio", target / "audio", dirs_exist_ok=True)
    with pytest.raises(storage.StorageError, match="内容不一致"):
        storage_admin.execute("activate", state, approval)
    assert not (state / storage.ACTIVE).exists()
    storage_admin.execute("copy-db", state, approval)
    with pytest.raises(storage.StorageError, match="已有记录"):
        storage_admin.execute("copy-db", state, approval)
    storage_admin.execute("activate", state, approval)
    assert s.root == state  # The current service never hot switches under queued tasks.
    restored = Store(state)
    assert restored.root == target and restored.storage.engine == "sqlite"
    assert restored.state_root == state and (state / "diary.sqlite").is_file()
    assert not (target / "models.json").exists()
    with restored.db() as db:
        assert (
            db.execute("SELECT text FROM lines WHERE id=1").fetchone()[0] == "测试录音"
        )
    (state / "new.sqlite").rename(state / "db-offline.sqlite")
    with pytest.raises(storage.StorageError):
        Store(state)
    assert not (state / "new.sqlite").exists()


def test_readonly_check_never_creates_missing_file(tmp_path):
    plan = storage.Plan("local", str(tmp_path), sqlite="uncreated.sqlite")
    with pytest.raises(storage.StorageError):
        storage._check(plan, tmp_path)
    assert not (tmp_path / "uncreated.sqlite").exists()


def test_translated_queries_and_recovery_are_bounded():
    for engine in ("mysql", "postgresql"):
        q = external_db.sql_for(
            engine,
            "SELECT date(start_ms/1000,'unixepoch','+8 hours') FROM lines WHERE id=?",
        )
        assert "unixepoch" not in q and q.count("%s") == 1
        assert "BEGIN" not in external_db.sql_for(engine, "BEGIN IMMEDIATE")
        assert "FOR UPDATE" in external_db.sql_for(engine, "BEGIN IMMEDIATE")
    assert all(s.startswith("UPDATE ") for s in external_db.startup_updates(schema()))
    assert "ON DUPLICATE KEY UPDATE" in external_db.sql_for(
        "mysql", "INSERT OR IGNORE INTO daily(day,state) VALUES(?,'queued')"
    )
    assert "RETURNING id" in external_db.sql_for(
        "postgresql", "INSERT INTO family_members(name) VALUES(?)"
    )
