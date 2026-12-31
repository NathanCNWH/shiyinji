"""Only synthetic timing, text and features. No audio model or server."""

import json
import sqlite3
from datetime import datetime

import pytest

from app import speakers, turn_groups
from app.store import TZ, schema

BASE = int(datetime(2020, 1, 1, 8, tzinfo=TZ).timestamp() * 1000)
VECTOR = speakers.VECTOR.pack(1, *([0] * 191))


@pytest.fixture
def db():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("PRAGMA foreign_keys=ON;" + schema())
    yield db
    db.close()


def add(db, cid, labels, *, start=BASE, vector=None, numbers=()):
    end = start + 2500 * len(labels)
    db.execute(
        """INSERT INTO recordings(id,name,start_ms,mode,state,created)
           VALUES(?, 'fixture', ?, 'clean','ready','')""",
        (cid, start),
    )
    db.execute("INSERT INTO incoming VALUES(?, 'test', 'MIC', 'continuous')", (cid,))
    db.execute(
        "INSERT INTO clips VALUES(?,?,?,?, '', 'audio.wav',1)", (cid, cid, start, end)
    )
    group = []
    for i, label in enumerate(labels):
        a = start + i * 2500
        b = a + (2200 if vector else 460)
        lid = db.execute(
            """INSERT INTO lines(clip,start_ms,end_ms,speaker,text)
               VALUES(?,?,?,'未确认','临时测试')""",
            (cid, a, b),
        ).lastrowid
        db.execute(
            "INSERT INTO speaker_features VALUES(?,?,?,?,?)",
            (
                lid,
                "test",
                2100 if vector else 0,
                vector,
                numbers[i] if numbers else None,
            ),
        )
        group.append((lid, a, b, label))
    return group


def numbers(db, group):
    return [
        db.execute(
            "SELECT number FROM speaker_features WHERE line_id=?", (line[0],)
        ).fetchone()[0]
        for line in group
    ]


def test_short_dialogue_keeps_group_numbers_across_reanalysis(db):
    group = add(db, "clip", [0, 1, None, 0, 1, 0])
    turn_groups.save(db, "clip", [group])
    for _ in range(2):
        speakers._regroup(db, "clip")
        assert numbers(db, group) == [1, 2, None, 1, 2, 1]
    assert not db.execute("SELECT 1 FROM member_matches").fetchone()
    assert not db.execute("SELECT 1 FROM speaker_manual").fetchone()
    assert not db.execute(
        "SELECT 1 FROM speaker_features WHERE embedding IS NOT NULL"
    ).fetchone()
    key, stamp = db.execute("SELECT day,stamp FROM recap_cursor").fetchone()
    assert "clip" in key and "临时测试" not in stamp
    assert json.loads(stamp) == [[list(row) for row in group]]


def test_local_labels_zero_and_one_have_no_cross_window_meaning(db):
    first = add(db, "first", [0, 1, 1, 0], vector=VECTOR)
    turn_groups.save(db, "first", [first[:2], first[2:]])
    speakers._regroup(db, "first")
    second = add(db, "second", [0, 1], start=BASE + 16000, vector=VECTOR)
    turn_groups.save(db, "second", [second])
    ordinary = add(db, "late", [None, None], start=BASE - 5000, vector=VECTOR)
    speakers._regroup(db, "late")
    assert numbers(db, first) == [1, 2, 3, 4]
    assert len(set(numbers(db, first + second + ordinary))) == 7
    assert numbers(db, ordinary)[0] == numbers(db, ordinary)[1]
    assert len(turn_groups.evidence(db, ["first", "second"])) == 6


def test_late_bridge_renumbers_duplicate_session_handles_only(db):
    a = add(db, "a", [5, 6])
    b = add(db, "b", [0, 8], start=BASE + 150000)
    for name, group in (("a", a), ("b", b)):
        turn_groups.save(db, name, [group])
        speakers._regroup(db, name)
        assert numbers(db, group) == [1, 2]
    add(db, "link", [None], start=BASE + 80000)
    for cid in ("link", "b", "a"):
        speakers._regroup(db, cid)
        assert numbers(db, a + b) == [1, 2, 3, 4]


def test_manual_sample_hidden_and_unknown_stay_independent(db):
    group = add(db, "a", [0, 1, 0, None], vector=VECTOR)
    turn_groups.save(db, "a", [group])
    db.execute("INSERT INTO family_members(id,name) VALUES(1,'甲')")
    db.execute(
        "INSERT INTO member_samples(line_id,member_id) VALUES(?,1)", (group[0][0],)
    )
    db.execute("INSERT INTO line_deletions VALUES(?,12345)", (group[1][0],))
    db.execute("INSERT INTO speaker_manual VALUES(?,'人工纠正')", (group[2][0],))
    speakers._regroup(db, "a")
    assert numbers(db, group) == [1, 2, 1, None]
    assert db.execute("SELECT COUNT(*) FROM member_samples").fetchone()[0] == 1
    assert len(turn_groups.evidence(db, "a")) == 4
    shown = [
        dict(row)
        for row in db.execute(
            """SELECT id,clip,start_ms FROM lines
               WHERE id NOT IN (SELECT line_id FROM line_deletions) ORDER BY id"""
        )
    ]
    speakers.annotate(db, shown)
    assert [r["speaker"] for r in shown] == ["甲", "人工纠正", speakers.UNKNOWN]
    assert not db.execute("SELECT 1 FROM member_matches").fetchone()


def test_legacy_history_reads_child_numbers_and_freezes_before_regroup(db):
    group = add(db, "history", [0, 1, None, 0], numbers=[8, 4, None, 8])
    undo = {
        "source_id": group[0][0],
        "child_ids": [x[0] for x in group],
        "number": 317,
        "start_ms": group[0][1],
        "end_ms": group[-1][2],
    }
    stamp = json.dumps({"undo": [undo]})
    db.execute("INSERT INTO recap_cursor VALUES('turns:20200101:history',?)", (stamp,))
    links = turn_groups.evidence(db, "history")
    assert [links[row[0]][2] for row in group] == [8, 4, None, 8]
    assert db.execute("SELECT COUNT(*) FROM recap_cursor").fetchone()[0] == 1
    speakers._regroup(db, "history")
    assert numbers(db, group) == [8, 4, None, 8]
    db.execute(
        "UPDATE speaker_features SET number=NULL WHERE line_id=?", (group[0][0],)
    )
    speakers._regroup(db, "history")
    assert numbers(db, group) == [8, 4, None, 8]
    assert (
        db.execute(
            "SELECT stamp FROM recap_cursor WHERE day LIKE 'turns:%'"
        ).fetchone()[0]
        == stamp
    )
    db.execute("UPDATE lines SET start_ms=start_ms+1 WHERE id=?", (group[1][0],))
    assert turn_groups.evidence(db, "history") == {}


def test_appended_history_keeps_separate_groups_and_session_numbers(db):
    rows = add(db, "old", [1, 0, 1, 0], numbers=[7, 6, 4, 5])
    for batch, group in enumerate((rows[:2], rows[2:]), 1):
        undo = {
            "source_id": group[0][0],
            "child_ids": [r[0] for r in group],
            "start_ms": group[0][1],
            "end_ms": group[-1][2],
        }
        db.execute(
            "INSERT INTO recap_cursor VALUES(?,?)",
            (f"turns:2020010{batch}:old", json.dumps({"undo": [undo]})),
        )
        if batch == 2:
            db.execute(
                "UPDATE speaker_features SET number=4 WHERE line_id=?", (rows[2][0],)
            )
            db.execute(
                "UPDATE speaker_features SET number=5 WHERE line_id=?", (rows[3][0],)
            )
        speakers._regroup(db, "old")
    assert numbers(db, rows) == [7, 6, 4, 5]
    assert len(turn_groups.evidence(db, "old")) == 4
    assert (
        db.execute(
            "SELECT COUNT(*) FROM recap_cursor WHERE day LIKE 'turns:%'"
        ).fetchone()[0]
        == 2
    )


def test_reused_ids_with_different_times_do_not_reuse_evidence(db):
    group = add(db, "a", [0, 1])
    turn_groups.save(db, "a", [group])
    db.execute("UPDATE lines SET start_ms=start_ms+1 WHERE id=?", (group[0][0],))
    assert not turn_groups.evidence(db, "a")
    speakers._regroup(db, "a")
    assert numbers(db, group) == [None, None]
    with pytest.raises(ValueError):
        turn_groups.save(db, "a", [group])


def test_invalid_and_empty_groups(db):
    group = add(db, "a", [0, 1])
    turn_groups.save(db, "a", [])
    assert not turn_groups.evidence(db, [])
    assert not db.execute("SELECT 1 FROM recap_cursor").fetchone()
    with pytest.raises(ValueError):
        turn_groups.save(db, "a", [group, group])
    for value in (True, -1, "1", 0.5):
        with pytest.raises(ValueError):
            turn_groups.save(db, "a", [[(*group[0][:3], value), group[1]]])
    with pytest.raises(ValueError):
        turn_groups.save(db, "b", [group])
