"""Exercise day reruns through the authenticated browser and handset routes."""

import contextlib
from unittest.mock import Mock

import pytest
import test_record_pages
from test_record_pages import BASE, DAY, PHONE, fill

from app import jobs, remote_voice, rerun, turn_reprocess
from app.store import Store

web = test_record_pages.web
ROUTE = f"/day/{DAY}/rerun"
START = {"confirm": True}


@pytest.fixture
def ready(web, monkeypatch):
    monkeypatch.setattr(rerun, "available", lambda: True)
    monkeypatch.setattr(
        remote_voice, "relay_client", lambda: contextlib.nullcontext(object())
    )
    monkeypatch.setattr(
        remote_voice, "transcribe", lambda *a, **kw: pytest.fail("unexpected ASR")
    )

    def prepare(store, cid, lo, hi, *, client):
        assert (lo, hi) == (BASE, BASE + 86400000)
        return cid

    monkeypatch.setattr(turn_reprocess, "prepare", prepare)
    fn = Mock(return_value={"splits": 1, "added": 2, "matched": 2, "scanned": 3})
    monkeypatch.setattr(turn_reprocess, "apply", fn)
    return fn


def status(web, day=DAY):
    result = web.get(PHONE + "/day/status", params={"day": day})
    assert result.is_success
    return result.json()["rerun"]


def test_rerun_requires_explicit_day_and_permissions(web, ready, monkeypatch):
    for body in (
        {},
        {"confirm": 1},
        {"confirm": "true"},
        {**START, "retry": 1},
        {**START, "scope": "all"},
    ):
        assert web.post("/api" + ROUTE, json=body).status_code == 400
    for invalid in ("20261230", "2026-02-29", "9999-12-31"):
        assert web.post("/api/day/" + invalid + "/rerun", json=START).status_code == 400
    assert (
        web.post(PHONE + ROUTE, json=START, headers={"Authorization": ""}).status_code
        == 401
    )
    assert (
        web.post(PHONE + ROUTE, json=START, headers={"X-Diary": ""}).status_code == 403
    )
    assert web.post("/api" + ROUTE, json=START).status_code == 409
    fill(web, 1, 1)
    monkeypatch.setattr(rerun, "available", lambda: False)
    assert web.post("/api" + ROUTE, json=START).status_code == 409
    assert not status(web)["available"]
    assert status(web)["state"] == "idle"


def test_frozen_batch_scope_duplicate_restart_and_priority(web, ready, monkeypatch):
    fill(web, 6, 1)
    store = web.app.state.store
    with store.db() as db:
        db.execute("INSERT INTO line_deletions VALUES(1,1)")
        db.execute("INSERT INTO clip_deletions VALUES(?,6)", (f"{1:024x}-0",))
        db.execute("UPDATE clips SET clean='' WHERE id=?", (f"{2:024x}-0",))
        db.execute(
            "UPDATE lines SET start_ms=?,end_ms=? WHERE id=4",
            (BASE + 86400000, BASE + 86402000),
        )
    start = web.post(PHONE + ROUTE, json=START).json()
    assert start["rerun"]["total"] == 2 and not start["existing"]
    assert "remaining" not in start["rerun"] and "failures" not in start["rerun"]
    assert web.post("/api" + ROUTE, json=START).json()["existing"]
    assert web.post("/api/day/2026-12-29/rerun", json=START).status_code == 409
    assert status(web, "2026-12-29")["day"] == DAY
    view = web.get(PHONE + "/timeline", params={"day": DAY}).json()
    assert view["busy"] and view["rerun"]["state"] == "queued"
    with store.db() as db:
        db.execute("DELETE FROM line_deletions WHERE line_id=1")
    with monkeypatch.context() as patch:
        patch.setattr(jobs.review, "run_one", lambda s: True)
        assert jobs.run_one(store, "review") and not ready.called
    assert jobs.run_one(store, "review")
    s = status(web)
    assert (s["processed"], s["state"]) == (1, "running")
    later = Store(store.root)
    assert jobs.run_one(later, "review")
    assert not jobs.run_one(later, "review")
    s = status(web)
    assert (s["state"], s["processed"], s["splits"], s["added"], s["failed"]) == (
        "done",
        2,
        2,
        4,
        0,
    )
    assert [call.args[1] for call in ready.call_args_list] == [
        f"{i:024x}-0" for i in (4, 5)
    ]
    assert status(web, "2026-12-29")["state"] == "idle"
    assert web.post("/api" + ROUTE, json={**START, "retry": True}).status_code == 409


def test_rollback_failure_retry_only_failed_and_preserve_totals(web, ready, caplog):
    fill(web, 2, 1)
    store = web.app.state.store
    bad = f"{0:024x}-0"

    def crash(db, cid):
        if cid == bad:
            db.execute("UPDATE lines SET text='discard' WHERE clip=?", (cid,))
            raise RuntimeError("sensitive-error-content")
        return {"multiple": 1}

    ready.side_effect = crash
    assert web.post("/api" + ROUTE, json=START).is_success
    assert rerun.run_one(store) and rerun.run_one(store)
    task = status(web)
    assert task["state"] == "error" and task["failed"] == 1 and task["processed"] == 2
    assert "sensitive-error-content" not in caplog.text
    with store.db() as db:
        assert not db.execute(
            "SELECT count(*) FROM lines WHERE text='discard'"
        ).fetchone()[0]
    ready.side_effect = None
    s = web.post(PHONE + ROUTE, json={**START, "retry": True}).json()["rerun"]
    assert s["processed"] == 1 and s["failed"] == 0
    assert rerun.run_one(store)
    s = status(web)
    assert s["state"] == "done" and s["multiple"] == 1 and s["splits"] == 1
    assert ready.call_count == 3 and ready.call_args.args[1] == bad
