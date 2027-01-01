"""Synthetic excerpts only. Never call a live cloud or touch a real diary."""

import io
import json
import wave
from unittest.mock import Mock

import pytest
import test_workflow as flow

from app import cloud, highlight_voices, jobs
from app import highlight_asr as ha

api, client = flow.api, flow.client


def create(api, monkeypatch, *, auto=True):
    monkeypatch.setenv("DIARY_AUTO_HIGHLIGHT_ASR", "1" if auto else "0")
    monkeypatch.setenv("DIARY_BACKFILL_HIGHLIGHTS", "1")
    flow.configure(api, flow.ASR | flow.CHAT)
    flow.upload(api)
    flow.advance(api)
    (h,) = flow.organize(api)["highlights"]
    return api.app.state.store, h


def state(store, h):
    with store.db() as db:
        row = db.execute(
            "SELECT state FROM refinements WHERE kind='highlight' AND target=?",
            (h["id"],),
        ).fetchone()
        return row[0] if row else ""


def test_daily_queues_and_publishes_just_the_highlight(api, monkeypatch):
    store, h = create(api, monkeypatch)
    assert state(store, h) == ha.AUTO and h["refine"]["state"] == "queued"
    orig = flow.read(api)
    assert orig["auto_highlight_asr"]
    assert not cloud.transcribe.called
    assert ha.run_one(store) and state(store, h) == ha.LOCAL
    wav, key = cloud.transcribe.call_args.args
    assert key == flow.ASR["DASHSCOPE_API_KEY"] and isinstance(wav, bytes)
    with wave.open(io.BytesIO(wav)) as f:
        assert f.getnframes() == 16 * h["duration_ms"]
    assert ha.run_one(store) and state(store, h) == "done"
    assert not ha.run_one(store)
    now = flow.read(api)
    assert now["lines"] == orig["lines"]
    (after,) = now["highlights"]
    assert after["quote"] == h["quote"]
    assert after["original_dialogue"] == h["dialogue"]
    assert [x["speaker"] for x in after["dialogue"]] == ["讲话人 1", "讲话人 2"]
    assert after["refine"]["enhanced"]
    assert after["refine"]["lines"] == after["dialogue"]
    assert "voice_id" not in json.dumps(after)
    assert api.post(
        "/api/highlight/" + h["id"] + "/favorite", json={"favorite": True}
    ).is_success
    for path in ("/api/favorites", "/api/day?day=" + flow.DAY + "&view=summary"):
        (item,) = api.get(path).json()["highlights"]
        assert item["dialogue"] == after["dialogue"]
    flow.organize(api)
    ha.initialize(store)
    assert not ha.run_one(store)
    assert cloud.transcribe.call_count == 1


def test_off_and_backfill_and_paid_once_after_restart(api, monkeypatch):
    store, h = create(api, monkeypatch, auto=False)
    ha.initialize(store)
    assert not state(store, h)
    monkeypatch.setenv("DIARY_AUTO_HIGHLIGHT_ASR", "1")
    monkeypatch.setenv("DIARY_BACKFILL_HIGHLIGHTS", "0")
    ha.initialize(store)
    assert not state(store, h)
    monkeypatch.setenv("DIARY_BACKFILL_HIGHLIGHTS", "1")
    ha.initialize(store)
    ha.initialize(store)
    assert ha.run_one(store) and state(store, h) == ha.LOCAL
    with store.db() as db:
        db.execute("UPDATE refinements SET state='local_working'")
    ha.initialize(store)
    assert ha.run_one(store) and state(store, h) == "done"
    assert not ha.run_one(store) and cloud.transcribe.call_count == 1


def test_existing_manual_transcript_only_calls_local_model(api, monkeypatch):
    store, h = create(api, monkeypatch, auto=False)
    assert api.post(
        "/api/refine/highlight/" + h["id"], json={"confirm": True}
    ).is_success
    assert jobs.run_one(store) and cloud.transcribe.call_count == 1
    before = flow.read(api)["highlights"][0]["refine"]["lines"]
    monkeypatch.setenv("DIARY_AUTO_HIGHLIGHT_ASR", "1")
    ha.initialize(store)
    assert ha.run_one(store)
    after = flow.read(api)["highlights"][0]["refine"]
    assert after["enhanced"] and [r["text"] for r in after["lines"]] == [
        r["text"] for r in before
    ]
    assert cloud.transcribe.call_count == 1


@pytest.mark.parametrize(
    "case", ["deleted", "removed", "hidden", "missing", "bad-source", "interior"]
)
def test_recheck_before_payment(api, monkeypatch, case):
    store, h = create(api, monkeypatch)
    with store.db() as db:
        if case == "deleted":
            db.execute("INSERT INTO clip_deletions VALUES(?,123)", (h["clip"],))
        if case == "removed":
            db.execute("INSERT INTO recap_cursor VALUES(?,'1')", ("omit:" + h["id"],))
        if case == "hidden":
            db.execute("INSERT INTO line_deletions VALUES(?,0)", (h["first_line"],))
        if case == "missing":
            (store.root / "highlights" / h["day"] / (h["id"] + ".wav")).unlink()
        if case == "bad-source":
            db.execute("UPDATE highlights SET first_line=-1")
        if case == "interior":
            lid = db.execute(
                "INSERT INTO lines(clip,start_ms,end_ms,text,speaker) VALUES(?,?,?,'hidden','')",
                (h["clip"], h["start_ms"] + 3500, h["start_ms"] + 3550),
            ).lastrowid
            db.execute("INSERT INTO line_deletions VALUES(?,0)", (lid,))
    assert ha.run_one(store)
    assert state(store, h) == ha.BLOCKED
    cloud.transcribe.assert_not_called()


def test_trim_only_upload_hide_both_edges_shift_timestamps(api, monkeypatch):
    store, h = create(api, monkeypatch)
    file = store.root / "highlights" / h["day"] / (h["id"] + ".wav")
    head, end = h["start_ms"], h["end_ms"]
    with store.db() as db:
        for lo, hi in [(head + 100, head + 800), (end - 700, end - 50)]:
            lid = db.execute(
                "INSERT INTO lines(clip,start_ms,end_ms,text,speaker) VALUES(?,?,?,'hidden','')",
                (h["clip"], lo, hi),
            ).lastrowid
            db.execute("INSERT INTO line_deletions VALUES(?,0)", (lid,))
    with wave.open(str(file), "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", ""))
        f.writeframes(
            b"\x50\x30" * 16 * 800
            + b"\x20\x00" * 16 * (end - head - 1500)
            + b"\x50\x30" * 16 * 700
        )
    original = file.read_bytes()
    cloud.transcribe.return_value = [
        {"text": "精转", "speaker": "说话人 3", "start_ms": 320, "end_ms": 850}
    ]
    assert ha.run_one(store) and ha.run_one(store)
    with wave.open(io.BytesIO(cloud.transcribe.call_args.args[0])) as f:
        assert f.getnframes() == 16 * (end - head - 1500)
        assert f.readframes(f.getnframes()) == b"\x20\x00" * 16 * (end - head - 1500)
    assert file.read_bytes() == original
    line = flow.read(api)["highlights"][0]["dialogue"][0]
    assert line["start_ms"] == head + 1120 and line["audio_start_ms"] == 1120
    assert line["audio_end_ms"] == 1650


def test_local_failure_retries_without_upload(api, monkeypatch):
    store, h = create(api, monkeypatch)
    prep = Mock(side_effect=[ValueError("secret"), {}])
    monkeypatch.setattr(highlight_voices, "prepare", prep)
    assert ha.run_one(store) and ha.run_one(store)
    result = flow.read(api)["highlights"][0]["refine"]
    assert result["match_state"] == "error" and "secret" not in result["error"]
    assert state(store, h) == ha.MATCH_ERROR
    route = "/api/highlight/" + h["id"] + "/rematch"
    assert api.post(route, json={}).status_code == 400
    assert api.post(route, json={"confirm": True}).is_success
    assert ha.run_one(store) and state(store, h) == "done"
    assert cloud.transcribe.call_count == 1 and prep.call_count == 2


def test_payment_error_no_automatic_repeat(api, monkeypatch, caplog):
    store, h = create(api, monkeypatch)
    cloud.transcribe.side_effect = RuntimeError("sensitive-data")
    assert ha.run_one(store) and state(store, h) == "error"
    flow.organize(api)
    ha.initialize(store)
    assert not ha.run_one(store)
    assert cloud.transcribe.call_count == 1
    assert "sensitive-data" not in caplog.text
    assert flow.read(api)["highlights"][0]["quote"] == h["quote"]


def test_failure_during_processing_cannot_expose_removed_audio(api, monkeypatch):
    store, h = create(api, monkeypatch)

    def remove(*_):
        with store.db() as db:
            db.execute("INSERT INTO line_deletions VALUES(?,1)", (h["first_line"],))
        return flow.LINES

    cloud.transcribe.side_effect = remove
    assert ha.run_one(store) and state(store, h) == ha.BLOCKED
    assert not ha.run_one(store)
    assert "enhanced" not in flow.read(api)["highlights"][0]["refine"]


def test_timer_is_automatic_and_only_processes_the_day_once(api, monkeypatch):
    monkeypatch.setenv("DIARY_AUTO_HIGHLIGHT_ASR", "1")
    monkeypatch.setenv("DIARY_BACKFILL_HIGHLIGHTS", "0")
    flow.configure(api, flow.ASR | flow.CHAT)
    flow.upload(api)
    flow.advance(api)
    store = api.app.state.store
    monkeypatch.setattr(
        jobs, "now", lambda: flow.datetime(2026, 3, 1, 6, 59, 59, tzinfo=flow.TZ)
    )
    jobs.enqueue_due(store)
    assert not jobs.run_one(store) and not ha.run_one(store)
    monkeypatch.setattr(
        jobs, "now", lambda: flow.datetime(2026, 3, 1, 7, tzinfo=flow.TZ)
    )
    jobs.enqueue_due(store)
    jobs.enqueue_due(store)
    assert jobs.run_one(store, "daily")
    (h,) = flow.read(api)["highlights"]
    assert state(store, h) == ha.AUTO and not cloud.transcribe.called
    assert ha.run_one(store) and ha.run_one(store)
    jobs.enqueue_due(store)
    assert not jobs.run_one(store) and not ha.run_one(store)
    assert cloud.transcribe.call_count == 1
    assert flow.read(api)["highlights"][0]["refine"]["enhanced"]


@pytest.mark.parametrize("failure", [False, True])
def test_hiding_after_cloud_success_withholds_the_paid_transcript(
    api, monkeypatch, failure
):
    store, h = create(api, monkeypatch)
    if failure:
        monkeypatch.setattr(highlight_voices, "prepare", Mock(side_effect=ValueError()))
    assert ha.run_one(store) and ha.run_one(store)
    assert flow.read(api)["highlights"][0]["refine"]["text"]
    with store.db() as db:
        db.execute("INSERT INTO line_deletions VALUES(?,0)", (h["first_line"],))
    result = flow.read(api)["highlights"][0]["refine"]
    assert result["state"] == ha.BLOCKED and not result["text"] and not result["lines"]
    assert (
        api.post(
            "/api/highlight/" + h["id"] + "/rematch", json={"confirm": True}
        ).status_code
        == 409
    )
    assert not ha.run_one(store) and cloud.transcribe.call_count == 1


def test_old_waiting_manual_review_is_checked_after_upgrade(api, monkeypatch):
    store, h = create(api, monkeypatch, auto=False)
    endpoint = "/api/refine/highlight/" + h["id"]
    assert api.post(endpoint, json={"confirm": True}).is_success
    with store.db() as db:
        db.execute("INSERT INTO line_deletions VALUES(?,0)", (h["last_line"],))
    monkeypatch.setenv("DIARY_AUTO_HIGHLIGHT_ASR", "1")
    ha.initialize(store)
    assert state(store, h) == ha.AUTO and ha.run_one(store)
    assert state(store, h) == ha.BLOCKED
    with store.db() as db:
        db.execute("DELETE FROM line_deletions WHERE line_id=?", (h["last_line"],))
    assert api.post(endpoint, json={"confirm": True}).status_code == 409
    assert not ha.run_one(store)
    cloud.transcribe.assert_not_called()
