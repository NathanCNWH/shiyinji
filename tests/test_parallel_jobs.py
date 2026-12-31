"""Exercise the real background lanes with isolated storage and synthetic data."""

import json
import threading
import time
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from app import cloud, jobs, local_asr, main, remote_voice, speakers
from app.store import Store, bounds

DAY = "2026-02-08"
START, END = bounds(date.fromisoformat(DAY))


def test_failed_backup_does_not_repeat_for_inflight_primary_batches(monkeypatch):
    monkeypatch.setattr(cloud, "_BATCH_CHARS", 1)
    backup_ids = []

    def dispatch(req):
        if req.url.host == "backup.test":
            rows = json.loads(json.loads(req.content)["messages"][1]["content"])
            backup_ids.append(rows[0][1])
        return httpx.Response(503)

    client = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kw: client(transport=httpx.MockTransport(dispatch), **kw),
    )
    rows = [
        {
            "id": i,
            "recording_id": str(i),
            "start_ms": i * 1000,
            "end_ms": i * 1000 + 800,
            "speaker": "待确认",
            "text": "测试句",
        }
        for i in range(12)
    ]
    with pytest.raises(cloud.CloudError, match="503"):
        cloud.pick(
            rows,
            ("http://relay.test", "fake", "qwen4"),
            ("http://backup.test", "fake", "other"),
        )
    assert backup_ids == [0]


def test_qwen_uses_ten_connections_and_ranks_in_source_order(monkeypatch):
    monkeypatch.setattr(cloud, "_BATCH_CHARS", 1)
    first_wave = threading.Barrier(10, timeout=8)
    last_entered = threading.Event()
    lock = threading.Lock()
    active = peak = 0
    finished = []
    expected = list(range(12))

    def dispatch(req):
        nonlocal active, peak
        prompt, content = json.loads(req.content)["messages"]
        rows = json.loads(content["content"])
        if prompt["content"] == cloud._RANK:
            assert [int(r[1]) for r in rows] == expected
            reply = {"chosen": [11, 0]}
        else:
            sid = rows[0][1]
            with lock:
                active += 1
                peak = max(peak, active)
            if sid < 10:
                first_wave.wait()
            if sid == 0:
                assert last_entered.wait(5)
            with lock:
                finished.append(sid)
                active -= 1
            if sid == 9:
                last_entered.set()
            reply = {
                "highlights": [
                    {
                        "start_id": sid,
                        "end_id": sid,
                        "title": str(sid),
                        "category": "测试",
                        "reason": "测试",
                    }
                ]
            }
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps(reply)}}]}
        )

    client = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kw: client(transport=httpx.MockTransport(dispatch), **kw),
    )
    rows = [
        {
            "id": i,
            "recording_id": str(i),
            "start_ms": i * 1000,
            "end_ms": i * 1000 + 800,
            "speaker": "待确认",
            "text": "独立句",
        }
        for i in expected
    ]
    selected = cloud.pick(rows, ("http://relay.test/v1", "fake", "qwen4"), ("", "", ""))
    assert peak == 10 and sorted(finished) == expected
    assert finished.index(9) < finished.index(0)
    assert [r["start_id"] for r in selected] == [11, 0]


@pytest.fixture
def diary(tmp_path, monkeypatch):
    monkeypatch.setenv("DIARY_ACCESS_KEY", "test-local-secret")
    monkeypatch.setenv("LLM_BASE_URL", "http://relay.test/v1")
    monkeypatch.setenv("LLM_MODEL", "qwen4")
    monkeypatch.setenv("LLM_API_KEY", "fixture")
    monkeypatch.setattr(remote_voice, "enabled", lambda: True)
    monkeypatch.setattr(remote_voice, "ready", lambda: True)
    store = Store(tmp_path / "diary")
    with store.db() as db:
        db.execute(
            """INSERT INTO recordings(id,name,start_ms,mode,state,created)
               VALUES('record','test',?,'clean','queued','')""",
            (START,),
        )
        for i in (0, 1):
            db.execute(
                "INSERT INTO clips VALUES(?,'record',?,?,'',?,?)",
                (
                    f"clip{i}",
                    START + i * 3000,
                    START + i * 3000 + 3000,
                    f"{i}.wav",
                    1 - i,
                ),
            )
        db.execute(
            "INSERT INTO lines VALUES(1,'clip0',?,?,'未确认','第一段')",
            (START, START + 2500),
        )
        db.execute("INSERT INTO speaker_jobs(clip,state) VALUES('clip0','queued')")
        jobs._stamp(db, DAY, {"until": END})
        jobs.plan_day(db, DAY)
    return store


def _state(store, sql):
    with store.db() as db:
        return db.execute(sql).fetchone()[0]


def _wait_until(condition):
    deadline = time.monotonic() + 8
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.03)


def test_independent_workers_and_late_transcript_during_recap(diary, monkeypatch):
    started = {k: threading.Event() for k in ("voice", "review", "daily")}
    resume = {k: threading.Event() for k in started}
    matched, sent = [], []

    def pause(lane):
        started[lane].set()
        assert resume[lane].wait(20)

    def asr(path):
        pause("voice")
        return [{"start_ms": 0, "end_ms": 2400, "text": "第二段", "speaker": "未确认"}]

    def analyze(store, cid):
        matched.append(cid)
        pause("review")

    def pick(rows, *_args):
        sent.append([x["text"] for x in rows])
        pause("daily")
        return []

    monkeypatch.setattr(local_asr, "transcribe", asr)
    monkeypatch.setattr(speakers, "analyze", analyze)
    monkeypatch.setattr(cloud, "pick", pick)
    with TestClient(main.application(diary.root)):
        try:
            assert all(signal.wait(6) for signal in started.values())
            resume["voice"].set()
            _wait_until(
                lambda: _state(diary, "SELECT state FROM recordings") == "ready"
            )
            assert (
                _state(diary, "SELECT state FROM speaker_jobs WHERE clip='clip1'")
                == "queued"
            )
            resume["daily"].set()
            _wait_until(lambda: _state(diary, "SELECT state FROM daily") == "empty")
            assert sent == [["第一段"], ["第二段"]]
            resume["review"].set()
            _wait_until(
                lambda: (
                    _state(
                        diary, "SELECT COUNT(*) FROM speaker_jobs WHERE state='done'"
                    )
                    == 2
                )
            )
            assert matched == ["clip0", "clip1"]
        finally:
            for event in resume.values():
                event.set()


def test_correction_during_pick_cannot_publish_stale_content(diary, monkeypatch):
    def edit(*_args):
        with diary.db() as db:
            db.execute(
                "INSERT INTO line_text_versions(line_id,version,text) VALUES(1,1,'人工修改')"
            )
        return []

    monkeypatch.setattr(cloud, "pick", edit)
    assert jobs.run_one(diary, "daily")
    assert _state(diary, "SELECT state FROM daily") == "error"
    assert _state(diary, "SELECT state FROM recordings") == "queued"
    with diary.db() as db:
        assert jobs._cursor(db, DAY) == {"until": END}
        jobs.plan_day(db, DAY, force=True)
    sent = []
    monkeypatch.setattr(
        cloud, "pick", lambda rows, *_: sent.append(rows[0]["text"]) or []
    )
    assert jobs.run_one(diary, "daily")
    assert sent == ["人工修改"]
    assert _state(diary, "SELECT state FROM daily") == "partial"


@pytest.mark.parametrize("manual", [False, True])
def test_backlog_keeps_interval_and_only_sends_new_clip(diary, monkeypatch, manual):
    sent = []

    def collect(rows, *_):
        sent.append([r["text"] for r in rows])
        return []

    monkeypatch.setattr(cloud, "pick", collect)
    if manual:
        with diary.db() as db:
            jobs.plan_day(db, DAY, force=True)
    assert jobs.run_one(diary, "daily")
    assert _state(diary, "SELECT state FROM daily") == "partial"
    restarted = Store(diary.root)
    monkeypatch.setattr(
        local_asr,
        "transcribe",
        lambda *_: [
            {"start_ms": 0, "end_ms": 2100, "text": "后来的一句", "speaker": "未确认"}
        ],
    )
    assert jobs.run_one(restarted, "voice")
    assert jobs.run_one(restarted, "daily")
    assert sent == [["第一段"], ["后来的一句"]]
    assert not jobs.run_one(restarted, "daily")
    with restarted.db() as db:
        jobs.plan_day(db, DAY, force=True)
    assert jobs.run_one(restarted, "daily")
    assert sent[-1] == ["第一段", "后来的一句"]
