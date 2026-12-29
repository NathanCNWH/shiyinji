"""Speaker grouping tests use generated unit vectors and temporary audio paths only."""

from datetime import datetime
from unittest.mock import Mock

import pytest

from app import speakers
from app.store import TZ, Store

BASE = int(datetime(2026, 1, 15, 8, tzinfo=TZ).timestamp() * 1000)
MIDNIGHT = int(datetime(2026, 1, 16, tzinfo=TZ).timestamp() * 1000)
A, B, UNKNOWN = "讲话人 1", "讲话人 2", "待确认"


def feature(*values, ms=2000):
    return ms, speakers.VECTOR.pack(*values, *([0.0] * (192 - len(values))))


@pytest.fixture
def store(monkeypatch, tmp_path):
    monkeypatch.setenv("DIARY_ACCESS_KEY", "test-key-not-credentials")
    monkeypatch.setenv("DIARY_LAN_HOST", "")
    exe, model = tmp_path / "testpython", tmp_path / "testmodel"
    exe.write_bytes(b"mock")
    model.write_bytes(b"mock")
    monkeypatch.setattr(speakers, "_files", lambda: (exe, model))
    mock = Mock(
        side_effect=lambda _exe, _model, _path, lines: {
            i: voices[i] for i, _, _ in lines
        }
    )
    monkeypatch.setattr(speakers, "_extract", mock)
    voices = {}
    s = Store(tmp_path / "test-db")
    s.voices = voices
    return s


def add(
    store,
    cid,
    offset,
    vectors,
    *,
    device="device-1",
    source="MIC",
    kind="continuous",
    parent=None,
):
    parent = parent or cid
    start = BASE + offset
    folder = store.root / "audio" / parent
    folder.mkdir(parents=True, exist_ok=True)
    name = cid + ".wav"
    (folder / name).write_bytes(b"fixture")
    with store.db() as db:
        db.execute(
            """INSERT OR IGNORE INTO recordings(id,name,start_ms,mode,state,created)
               VALUES(?,?,?,'clean','ready','')""",
            (parent, parent, start),
        )
        if device:
            db.execute(
                "INSERT OR IGNORE INTO incoming VALUES(?,?,?,?)",
                (parent, device, source, kind),
            )
        db.execute(
            """INSERT INTO clips(id,parent,start_ms,end_ms,original,clean,done)
                      VALUES(?,?,?,?,?,?,1)""",
            (cid, parent, start, start + len(vectors) * 2400, "", name),
        )
        ids = []
        for i, vector in enumerate(vectors):
            begin = start + i * 2400
            line_id = db.execute(
                """INSERT INTO lines(clip,start_ms,end_ms,speaker,text)
                                    VALUES(?,?,?,?,?)""",
                (cid, begin, begin + 2200, "说话人 9", "相同文字"),
            ).lastrowid
            store.voices[line_id] = vector
            ids.append(line_id)
    return ids


def annotations(s, alias="clip"):
    with s.db() as db:
        rows = [
            dict(x)
            for x in db.execute(
                f"SELECT id,start_ms,clip AS {alias},speaker FROM lines ORDER BY start_ms"
            )
        ]
        speakers.annotate(db, rows)
        return rows


def labels(s):
    return [x["speaker"] for x in annotations(s)]


def test_turn_order_changes_and_unrelated_legacy_labels(store):
    add(store, "first", 0, [feature(1), feature(0, 1)])
    add(store, "second", 5000, [feature(0.1, 0.99), feature(1, 0.01)])
    assert labels(store) == ["说话人 9"] * 4
    for cid in ("first", "second"):
        assert speakers.analyze(store, cid) == 2
    assert labels(store) == [A, B, B, A]
    daily = annotations(store, "recording_id")
    assert {x["speaker"] for x in daily} == {A, B}
    assert len({x["session_id"] for x in daily}) == 1
    assert all(set(x["speaker_options"]) == {A, B} for x in daily)
    assert all("embedding" not in x and "signature" not in x for x in daily)
    with store.db() as db:
        assert (
            db.execute("SELECT DISTINCT speaker FROM lines").fetchall()[0][0]
            == "说话人 9"
        )


@pytest.mark.parametrize(
    "other",
    [
        {"device": "device-2"},
        {"source": "UNPROCESSED"},
        {"kind": "manual"},
        {"device": None},
    ],
)
def test_different_capture_sources_stay_independent(store, other):
    add(store, "a", 0, [feature(1)])
    add(store, "b", 3000, [feature(0, 1)], **other)
    for cid in ("a", "b"):
        speakers.analyze(store, cid)
    assert labels(store) == [A, A]
    assert len({r["session_id"] for r in annotations(store)}) == 2


@pytest.mark.parametrize("device", ["device-1", None])
def test_manual_and_file_imports_only_link_within_original(store, device):
    for idx, cid in enumerate(("a", "b", "c")):
        add(
            store,
            cid,
            3000 * idx,
            [feature(1)],
            device=device,
            kind="manual",
            parent="same" if idx < 2 else "different",
        )
    with store.db() as db:
        assert speakers.session_clips(db, "b") == ["a", "b"]
        assert speakers.session_clips(db, "c") == ["c"]


def test_gap_and_late_bridge_reconcile_without_reassigning_known_voices(store):
    add(store, "a", 0, [feature(1), feature(0, 1)])
    add(store, "c", 180000, [feature(0, 1), feature(1)])
    speakers.analyze(store, "a")
    speakers.analyze(store, "c")
    with store.db() as db:
        assert speakers.session_clips(db, "a") == ["a"]
    add(store, "b", 90000, [feature(1)])
    speakers.analyze(store, "b")
    with store.db() as db:
        assert speakers.session_clips(db, "c") == ["a", "b", "c"]
    assert labels(store) == [A, B, A, B, A]
    add(store, "late", -8000, [feature(0, 0, 1)])
    speakers.analyze(store, "late")
    assert labels(store) == ["讲话人 3", A, B, A, B, A]
    assert speakers._extract.call_count == 4


def test_boundary_gap_of_exactly_90_seconds(store):
    add(store, "a", 0, [feature(1)])
    add(store, "b", 92400, [feature(1)])
    add(store, "c", 184801, [feature(1)])
    with store.db() as db:
        assert speakers.session_clips(db, "a") == ["a", "b"]
        assert speakers.session_clips(db, "c") == ["c"]


def test_midnight_resets_match_and_keeps_manual_names_in_own_day(store):
    ids = add(store, "cross", MIDNIGHT - BASE - 2400, [feature(1), feature(0, 1)])
    speakers.analyze(store, "cross")
    assert labels(store) == [A, A]
    speakers.correct(store, ids[0], "家长")
    one, two = annotations(store)
    assert one["session_id"] != two["session_id"]
    assert one["speaker_options"] == ["家长"] and two["speaker_options"] == [A]


def test_uncertain_and_short_samples_are_not_forced_into_a_cluster(store):
    add(
        store,
        "a",
        0,
        [
            feature(1),
            feature(0, 1),
            feature(1, ms=950),
            (0, None),
            feature(0.71, 0.70),
            feature(0.02, 0.99, ms=1420),
        ],
    )
    speakers.analyze(store, "a")
    assert labels(store) == [A, B, UNKNOWN, UNKNOWN, UNKNOWN, B]
    assert UNKNOWN not in annotations(store)[0]["speaker_options"]


def test_cache_restart_manual_override_and_changed_audio(store):
    first, second = add(store, "a", 0, [feature(1), feature(1)])
    speakers.analyze(store, "a")
    speakers.correct(store, first, " 家长 ")
    restarted = Store(store.root)
    speakers.analyze(restarted, "a")
    assert speakers._extract.call_count == 1
    rows = annotations(restarted)
    assert rows[0]["speaker"] == "家长" and rows[0]["speaker_manual"]
    assert not rows[1]["speaker_manual"] and rows[1]["speaker"] == A
    assert set(rows[1]["speaker_options"]) == {A, "家长"}
    (store.root / "audio" / "a" / "a.wav").write_bytes(b"updated fixture")
    speakers.analyze(restarted, "a")
    assert speakers._extract.call_count == 2
    assert labels(restarted) == ["家长", A]
    speakers.correct(restarted, first, "")
    assert labels(restarted) == [A, A]
    assert not annotations(restarted)[0]["speaker_manual"]
    assert annotations(restarted)[1]["id"] == second


def test_correction_during_extraction_wins_even_after_reanalysis(store):
    [line_id] = add(store, "a", 0, [feature(1)])

    def extract(*args):
        speakers.correct(store, line_id, "昵称")
        return store.voices

    speakers._extract.side_effect = extract
    speakers.analyze(store, "a")
    assert labels(store) == ["昵称"]
    speakers.correct(store, line_id, "")
    assert labels(store) == [A]


def test_replaced_line_during_inference_does_not_receive_stale_embedding(store):
    [line_id] = add(store, "a", 0, [feature(1)])

    def extract(*args):
        with store.db() as db:
            db.execute("UPDATE lines SET end_ms=end_ms-100 WHERE id=?", (line_id,))
        return store.voices

    speakers._extract.side_effect = extract
    with pytest.raises(ValueError, match="变化"):
        speakers.analyze(store, "a")
    assert labels(store) == ["说话人 9"]


def test_invalid_override_and_model_failure_preserve_original_data(store):
    [line_id] = add(store, "a", 0, [feature(1)])
    for invalid in ("坏\n名字", "长" * 17, 42):
        with pytest.raises(ValueError):
            speakers.correct(store, line_id, invalid)
    with pytest.raises(ValueError):
        speakers.correct(store, 999, "测试")
    speakers._files()[1].unlink()
    assert not speakers.available()
    with pytest.raises(ValueError, match="未就绪"):
        speakers.analyze(store, "a")
    assert labels(store) == ["说话人 9"]
