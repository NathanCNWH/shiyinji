"""Local fixtures for event selection and joining original, visible dialogue."""

import hashlib
import json
import wave
from datetime import date

import httpx
import pytest

from app import cloud, highlights, jobs
from app.store import Store, bounds

DAY = "2026-12-30"
START, END = bounds(date.fromisoformat(DAY))


def event(first, last=None):
    return {
        "start_id": first,
        "end_id": first if last is None else last,
        "title": f"故事{first}",
        "category": "故事",
        "reason": "孩子的回答",
    }


@pytest.mark.parametrize("count", [8, 85, 260])
def test_no_daily_quota_masked_role_and_source_based_review(monkeypatch, count):
    source = [
        {
            "id": i,
            "recording_id": f"secret-clip-{i}",
            "start_ms": i * 5000,
            "end_ms": i * 5000 + 2000,
            "session_id": "secret-session",
            "speaker_linked": True,
            "member_id": 321,
            "member_role": "孩子",
            "speaker": "王小明",
            "text": f"王小明的原话{i}",
        }
        for i in range(1, count + 1)
    ]
    sent = jobs._model_rows(source, ["王小明"])
    calls = []

    def reply(req):
        prompt, data = json.loads(req.content)["messages"]
        assert "王小明" not in data["content"] and "secret" not in data["content"]
        assert "member_id" not in data["content"]
        rows = json.loads(data["content"])
        if prompt["content"] == cloud._PICK:
            assert all("孩子" in row[4] for row in rows)
            result = {"highlights": [event(row[1]) for row in rows]}
        elif prompt["content"] == cloud._EVENTS:
            assert all(isinstance(r[4], int) for r in rows)
            labels = {row[1] for row in rows}
            # The first and last item represent a single event retold later.
            same = {"故事1", f"故事{count}"} <= labels
            result = {"chosen": [r[0] for r in rows if not same or r[1] != "故事1"]}
        else:
            calls.append(len(rows))
            assert all("原话" in item[4][0][-1] for item in rows)
            assert all("孩子" in item[4][0][4] for item in rows)
            result = {"chosen": [r[0] for r in rows if r[1] != "故事3"]}
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps(result)}}]}
        )

    client = httpx.Client
    monkeypatch.setattr(
        httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(reply), **kw)
    )
    picked = cloud.pick(sent, ("http://test.invalid", "test", "mock"), ("", "", ""))
    dropped = {3} if count == 8 else {1, 3}
    assert picked == [event(i) for i in range(1, count + 1) if i not in dropped]
    assert calls and max(calls) <= 40 and len(calls) < 10


def test_incremental_keeps_prior_event_and_drops_only_new_duplicate(monkeypatch):
    def reply(req):
        prompt, data = json.loads(req.content)["messages"]
        if prompt["content"] == cloud._PICK:
            result = {"highlights": [event(10)]}
        else:
            assert prompt["content"] == cloud._EVENTS
            rows = json.loads(data["content"])
            assert [r[-1] for r in rows] == ["新增", "已保留"]
            assert "旧高光" in data["content"] and "新原句" not in data["content"]
            result = {"chosen": [1]}
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps(result)}}]}
        )

    client = httpx.Client
    monkeypatch.setattr(
        httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(reply), **kw)
    )
    new = [
        {
            "id": 10,
            "recording_id": "x",
            "start_ms": 55000,
            "end_ms": 58000,
            "speaker": "待确认",
            "text": "新原句",
        }
    ]
    known = [
        {"title": "旧高光", "category": "互动", "reason": "同一件事", "start_ms": 5000}
    ]
    assert (
        cloud.pick(new, ("http://test.invalid", "test", "mock"), ("", "", ""), known)
        == []
    )


def test_failed_batch_removes_only_new_audio(diary, monkeypatch):
    for i in range(1, 4):
        upload(diary, i, i * 5000)
    assert run(diary, monkeypatch, [event(1)])[0] == "ready"
    old = current(diary)
    assert run(diary, monkeypatch, [event(1), event(2), event(99)])[0] == "error"
    assert current(diary) == old
    files = list((diary.root / "highlights" / DAY).glob("*.wav"))
    assert [p.stem for p in files] == [old[0]["id"]]


@pytest.fixture
def diary(tmp_path, monkeypatch):
    monkeypatch.setenv("DIARY_ACCESS_KEY", "fixture-access-code")
    monkeypatch.setattr(jobs, "providers", lambda _: (["fake"], []))
    return Store(tmp_path / "data")


def upload(store, n, offset, *, device="phone", kind="continuous", source="MIC"):
    cid, rid, begin = f"clip{n}", f"rec{n}", START + offset
    folder = store.root / "audio" / rid
    folder.mkdir()
    with wave.open(str(folder / "clean.wav"), "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(bytes([n, 0]) * 80000)
    with store.db() as db:
        db.execute(
            """INSERT INTO recordings(id,name,start_ms,mode,state,created)
               VALUES(?,?,?,'clean','ready','')""",
            (rid, "test", begin),
        )
        db.execute("INSERT INTO incoming VALUES(?,?,?,?)", (rid, device, source, kind))
        db.execute(
            "INSERT INTO clips VALUES(?,?,?,?,'','clean.wav',1)",
            (cid, rid, begin, begin + 5000),
        )
        db.execute(
            "INSERT INTO lines VALUES(?,?,?,?,'未确认',?)",
            (n, cid, begin + 3000, begin + 4000, f"原句{n}"),
        )


def current(store):
    with store.db() as db:
        items = [
            dict(row)
            for row in db.execute(
                "SELECT * FROM highlights WHERE active=1 OR favorite=1 ORDER BY start_ms"
            )
        ]
        highlights.decorate(db, items)
    return items


def run(store, monkeypatch, picks, *, full=True):
    seen = []

    def select(rows, *_):
        seen.extend(r["id"] for r in rows)
        return picks

    monkeypatch.setattr(cloud, "pick", select)
    with store.db() as db:
        if not full:
            jobs._stamp(db, DAY, dict(jobs._cursor(db, DAY), until=END))
        jobs.plan_day(db, DAY, force=True, scheduled=not full)
    assert jobs.run_one(store, "daily")
    with store.db() as db:
        state = db.execute("SELECT state FROM daily WHERE day=?", (DAY,)).fetchone()[0]
    return state, seen


def test_original_single_key_then_incremental_join_hide_and_favorite(
    diary, monkeypatch
):
    upload(diary, 1, 0)
    assert run(diary, monkeypatch, [event(1)]) == ("ready", [1])
    (old,) = current(diary)
    assert old["id"] == hashlib.sha256(b"clip1-1-1").hexdigest()[:24]
    assert old["duration_ms"] == 4500 and len(old["sources"]) == 1
    upload(diary, 2, 5300)
    assert run(diary, monkeypatch, [event(1, 2)], full=False) == ("ready", [1, 2])
    (joined,) = current(diary)
    assert joined["clip"] == "clip1" and joined["quote"] == "原句1\n原句2"
    assert joined["duration_ms"] == 9500
    assert joined["end_ms"] - joined["start_ms"] == 9800
    assert [s["clip"] for s in joined["sources"]] == ["clip1", "clip2"]
    path = diary.root / "highlights" / DAY / (joined["id"] + ".wav")
    with wave.open(str(path), "rb") as wav:
        assert wav.readframes(200000) == b"\x01\0" * 72000 + b"\x02\0" * 80000
    with diary.db() as db:
        db.execute("UPDATE highlights SET favorite=1 WHERE id=?", (joined["id"],))
        db.execute("INSERT INTO clip_deletions VALUES('clip2',1)")
    assert run(diary, monkeypatch, [], full=False) == ("empty", [1])
    (saved,) = current(diary)
    assert saved["active"] == 0 and saved["favorite"] == 1
    assert saved["sources"] == joined["sources"] and path.is_file()
    assert run(diary, monkeypatch, []) == ("empty", [1])
    assert current(diary) == [saved]


@pytest.mark.parametrize(
    "offset,kw",
    [
        (4999, {}),
        (5000, {"device": "other"}),
        (5000, {"kind": "manual"}),
        (5000, {"source": "VOICE_RECOGNITION"}),
        (95000, {}),
    ],
)
def test_prohibit_unsafe_joins(diary, monkeypatch, offset, kw):
    upload(diary, 1, 0)
    upload(diary, 2, offset, **kw)
    assert run(diary, monkeypatch, [event(1, 2)])[0] == "error"
    assert not current(diary)


def test_hidden_clip_breaks_continuity_and_missing_audio_preserves_results(
    diary, monkeypatch
):
    upload(diary, 1, 0)
    upload(diary, 2, 5000)
    upload(diary, 3, 10000)
    assert run(diary, monkeypatch, [event(1)])[0] == "ready"
    old = current(diary)
    with diary.db() as db:
        db.execute("INSERT INTO line_deletions VALUES(2,1)")
    assert run(diary, monkeypatch, [event(1, 3)]) == ("error", [1, 3])
    with diary.db() as db:
        db.execute("DELETE FROM line_deletions")
    (diary.root / "audio/rec2/clean.wav").write_bytes(b"broken")
    assert run(diary, monkeypatch, [event(1, 3)])[0] == "error"
    assert current(diary) == old
    assert len(list((diary.root / "highlights" / DAY).glob("*.wav"))) == 1


def test_export_more_than_five_keeps_all_when_empty_run_clears_active(
    diary, monkeypatch
):
    for i in range(1, 9):
        upload(diary, i, i * 5000)
    assert run(diary, monkeypatch, [event(i) for i in range(1, 9)])[0] == "ready"
    assert len(current(diary)) == 8
    with diary.db() as db:
        db.execute("INSERT INTO line_deletions SELECT id,1 FROM lines")
    assert run(diary, monkeypatch, []) == ("empty", [])
    assert current(diary) == []
