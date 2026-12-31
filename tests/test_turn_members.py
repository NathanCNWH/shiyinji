"""Role matching on synthetic separated turns, including non-adjacent IDs."""

from datetime import datetime

import pytest

from app import member_backfill, members, speakers, turn_groups
from app.store import TZ, Store

BASE = int(datetime(2026, 12, 30, 10, tzinfo=TZ).timestamp() * 1000)


def vector(index):
    return speakers.VECTOR.pack(*(float(i == index) for i in range(192)))


def add_clip(db, cid, rows, groups=(), start=BASE):
    db.execute(
        """INSERT INTO recordings(id,name,start_ms,mode,state,created)
           VALUES(?,?,?,'clean','ready','')""",
        (cid, cid, start),
    )
    db.execute(
        "INSERT INTO clips VALUES(?,?,?,?,'','sample.wav',1)",
        (cid, cid, start, start + len(rows) * 2500),
    )
    times = {}
    for i, (lid, voice) in enumerate(rows):
        a = start + i * 2500
        b = a + 2200
        times[lid] = a, b
        db.execute(
            "INSERT INTO lines VALUES(?,?,?,?,'未确认','原文')", (lid, cid, a, b)
        )
        if voice is not None:
            db.execute(
                "INSERT INTO speaker_features VALUES(?,'fixture',1900,?,?)",
                (lid, vector(voice), i + 1),
            )
    turn_groups.save(
        db, cid, [[(lid, *times[lid], label) for lid, label in g] for g in groups]
    )


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("DIARY_ACCESS_KEY", "test-only-member-key")
    result = Store(tmp_path / "synthetic")
    with result.db() as db:
        db.execute("INSERT INTO family_members(id,name) VALUES(1,'甲'),(2,'乙')")
        add_clip(db, "samples", [(1, 0), (2, 0), (3, 1), (4, 1)])
        db.executemany(
            "INSERT INTO member_samples(line_id,member_id) VALUES(?,?)",
            [(1, 1), (2, 1), (3, 2), (4, 2)],
        )
    return result


def matches(store):
    with store.db() as db:
        return dict(db.execute("SELECT line_id,member_id FROM member_matches"))


def finish(store, day=""):
    with store.db() as db:
        member_backfill.schedule(db, day)
    for _ in range(20):
        if not member_backfill.run_batch(store):
            break
    with store.db() as db:
        job = member_backfill.status(db)
        assert job["state"] == "done"
        return job


def test_new_and_rechecked_matches_respect_local_turns_and_unknown(store):
    with store.db() as db:
        add_clip(
            db,
            "a",
            [(10, 0), (11, 0), (12, 0), (13, 1), (14, 0), (15, 0), (16, 1)],
            [[(10, 0), (11, 1), (12, 0)], [(13, 0), (14, 1), (15, 1), (16, None)]],
        )
        db.execute("INSERT INTO member_matches VALUES(10,1),(16,2)")
    members.match_clip(store, "a")
    assert matches(store) == {13: 2, 14: 1, 15: 1}
    with store.db() as db:
        assert db.execute("SELECT COUNT(*) FROM speaker_features").fetchone()[0] == 11
        members.mark_rematch(db, "a")
    members.match_clip(store, "a")
    assert matches(store) == {13: 2, 14: 1, 15: 1}


@pytest.mark.parametrize("day", ["", "2026-12-30"])
def test_nonconsecutive_siblings_on_other_pages_veto_both_predictions(
    store, monkeypatch, day
):
    monkeypatch.setattr(member_backfill, "_BATCH", 1)
    with store.db() as db:
        add_clip(db, "a", [(10, 0), (70, 0)], [[(10, 0), (70, 1)]])
        add_clip(db, "b", [(20, 0), (30, 1)], [[(20, 1), (30, 0)]])
        db.execute("INSERT INTO member_matches VALUES(10,1),(70,1)")
    job = finish(store, day)
    assert job["scanned"] == job["total"] == 4
    assert job["matched"] == job["revoked"] == 2
    assert matches(store) == {20: 1, 30: 2}


def test_missing_features_across_page_use_same_source_for_comparison(
    store, monkeypatch
):
    monkeypatch.setattr(member_backfill, "_BATCH", 1)
    monkeypatch.setattr(speakers, "available", lambda: True)
    monkeypatch.setattr(speakers, "_files", lambda: (None, None))
    monkeypatch.setattr(
        speakers,
        "_snapshot",
        lambda *a: ("path", "v", [(10, 0, 2200), (20, 2500, 4700)]),
    )
    monkeypatch.setattr(
        speakers,
        "_extract",
        lambda *a: {i: (1900, vector(0)) for i, _, _ in a[-1]},
    )
    with store.db() as db:
        add_clip(db, "a", [(10, 0), (20, None)], [[(10, 0), (20, 1)]])
        member_backfill.schedule(db)
    assert member_backfill.run_batch(store)
    assert matches(store) == {}
    assert member_backfill.run_batch(store)
    assert matches(store) == {}
    with store.db() as db:
        assert member_backfill.status(db)["feature_added"] == 1


@pytest.mark.parametrize("automatic", [False, True])
def test_pinned_names_win_and_hidden_or_excluded_voices_do_not_vote(store, automatic):
    with store.db() as db:
        add_clip(
            db,
            "a",
            [(i, 0) for i in range(10, 18)],
            [[(i, 0), (i + 1, 1)] for i in range(10, 18, 2)],
        )
        db.execute("INSERT INTO speaker_manual VALUES(10,'甲')")
        db.execute("INSERT INTO manual_members VALUES(10,1)")
        db.execute("INSERT INTO member_samples(line_id,member_id) VALUES(12,1)")
        db.execute("INSERT INTO member_exclusions VALUES(14)")
        db.execute("INSERT INTO line_deletions VALUES(16,1)")
        db.execute("INSERT INTO member_matches VALUES(16,2)")
    if automatic:
        members.match_clip(store, "a")
    else:
        finish(store)
    assert matches(store) == {15: 1, 16: 2, 17: 1}
    with store.db() as db:
        assert dict(db.execute("SELECT * FROM manual_members")) == {10: 1}
        assert db.execute("SELECT COUNT(*) FROM member_samples").fetchone()[0] == 5
        assert db.execute("SELECT line_id FROM member_exclusions").fetchone()[0] == 14


def test_ordinary_legacy_lines_and_empty_evidence_keep_existing_rules(store):
    with store.db() as db:
        add_clip(db, "old", [(10, 0), (11, 0), (12, 1)])
        db.execute("UPDATE speaker_features SET voiced_ms=1799 WHERE line_id=12")
    members.match_clip(store, "old")
    assert matches(store) == {10: 1, 11: 1}
    finish(store)
    assert matches(store) == {10: 1, 11: 1}


def test_daily_scope_preserves_next_day_and_uses_its_saved_assignment(store):
    crossing = int(datetime(2026, 12, 31, tzinfo=TZ).timestamp() * 1000) - 2500
    with store.db() as db:
        add_clip(db, "a", [(10, 0), (11, 1)], [[(10, 0), (11, 1)]], start=crossing)
        db.execute("INSERT INTO member_matches VALUES(11,1)")
    job = finish(store, "2026-12-30")
    assert job["scanned"] == 1 and job["matched"] == 0
    assert matches(store) == {11: 1}
    finish(store)
    assert matches(store) == {10: 1, 11: 2}


def test_correction_on_sibling_during_scoring_rechecks_before_writing(
    store, monkeypatch
):
    monkeypatch.setattr(member_backfill, "_BATCH", 1)
    with store.db() as db:
        add_clip(db, "a", [(10, 0), (11, 1)], [[(10, 0), (11, 1)]])
        member_backfill.schedule(db)
    original = members._identify
    changed = False

    def correct(*args):
        nonlocal changed
        if not changed:
            changed = True
            speakers.correct(store, 11, "甲", member_id=1)
        return original(*args)

    monkeypatch.setattr(members, "_identify", correct)
    assert member_backfill.run_batch(store)
    assert matches(store) == {}
    assert member_backfill.run_batch(store)
    assert matches(store) == {}
    with store.db() as db:
        assert dict(db.execute("SELECT * FROM manual_members")) == {11: 1}
        assert member_backfill.status(db)["state"] == "done"
