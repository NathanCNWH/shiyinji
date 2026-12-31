"""Synthetic clips only. Exercise data protection under real diary constraints."""

import json
import wave
from contextlib import contextmanager
from datetime import date
from unittest.mock import Mock

import pytest

from app import (
    external_db,
    members,
    remote_voice,
    speakers,
    turn_groups,
    turn_reprocess,
    turns,
)
from app.store import Store, bounds

LO, HI = bounds(date(2020, 2, 6))
BASE = HI - 8000
TEXT = "几点回家？\n一会儿。"
VOICE = speakers.VECTOR.pack(1, *([0] * 191))
CLIENT = object()


def prediction(pcm, *, client):
    assert client is CLIENT
    pad = (len(pcm) // 32 - 4000) // 2
    return [(pad, pad + 2000, 0, False), (pad + 2000, pad + 4000, 1, False)]


@pytest.fixture
def diary(tmp_path, monkeypatch):
    store = Store(tmp_path)
    folder = tmp_path / "audio" / "r"
    folder.mkdir()
    path = folder / "a.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(bytes(32 * 16000))
    monkeypatch.setattr(speakers, "_files", lambda: (path, path))
    monkeypatch.setattr(
        speakers, "_extract", lambda *args: {i: (0, None) for i, a, b in args[-1]}
    )
    monkeypatch.setattr(remote_voice, "diarize", Mock(side_effect=prediction))
    with store.db() as db:
        db.execute(
            """INSERT INTO recordings(id,name,start_ms,mode,state,created)
                   VALUES('r','synthetic',?,'clean','ready','')""",
            (BASE,),
        )
        db.execute(
            "INSERT INTO clips VALUES('a','r',?,?,'','a.wav',1)", (BASE, BASE + 16000)
        )
        db.execute(
            "INSERT INTO lines VALUES(50,'a',?,?,'未确认',?)", (BASE, BASE + 4000, TEXT)
        )
        db.execute("INSERT INTO speaker_features VALUES(50,'old',3000,?,3)", (VOICE,))
        db.execute("INSERT INTO family_members VALUES(1,'甲',1)")
        db.execute("INSERT INTO member_matches VALUES(50,1)")
    return store


def prepare(store):
    return turn_reprocess.prepare(store, "a", LO, HI, client=CLIENT)


def apply(store, plan):
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        return turn_reprocess.apply(db, plan)


def dump(store):
    with store.db() as db:
        return tuple(db.iterdump())


def test_lossless_split_keeps_untouched_day_and_skips_children(diary):
    with diary.db() as db:
        db.execute(
            "INSERT INTO lines VALUES(10,'a',?,?, '未确认',?)", (HI, HI + 4000, TEXT)
        )
        db.execute(
            "INSERT INTO lines VALUES(11,'a',?,?, '未确认',?)",
            (HI + 4000, HI + 8000, TEXT),
        )
        turn_groups.save(
            db, "a", [[(10, HI, HI + 4000, 0), (11, HI + 4000, HI + 8000, 1)]]
        )
        old = turn_groups.evidence(db, "a")
    original = dump(diary)
    plan = prepare(diary)
    assert original == dump(diary)
    stats = apply(diary, plan)
    assert stats["scanned"] == stats["splits"] == stats["added"] == 1
    assert remote_voice.diarize.call_count == 2
    with diary.db() as db:
        rows = db.execute("SELECT * FROM lines ORDER BY start_ms").fetchall()
        assert [r["id"] for r in rows] == [50, 51, 10, 11]
        assert "".join(r["text"] for r in rows) == TEXT * 3
        assert rows[0]["end_ms"] == rows[1]["start_ms"] == BASE + 2000
        assert not db.execute("SELECT 1 FROM member_matches").fetchone()
        groups = turn_groups.evidence(db, "a")
        assert old.items() <= groups.items() and len(groups) == 4
        assert (
            len({r[0] for r in db.execute("SELECT number FROM speaker_features")}) == 2
        )
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    frozen = dump(diary)
    assert apply(diary, prepare(diary))["skipped"] == 1
    assert dump(diary) == frozen
    assert remote_voice.diarize.call_count == 2


def test_multiple_warning_no_stale_features_then_upgrade(diary):
    def overlap(pcm, *, client):
        return [(*item[:3], True) for item in prediction(pcm, client=client)]

    remote_voice.diarize.side_effect = overlap
    stats = apply(diary, prepare(diary))
    assert stats["multiple"] == 1 and stats["splits"] == 0
    with diary.db() as db:
        row = dict(db.execute("SELECT * FROM lines").fetchone())
        speakers.annotate(db, [row])
        assert row["speaker"] == speakers.MULTIPLE
        assert row["text"] == TEXT and row["id"] == 50
        assert not db.execute("SELECT 1 FROM speaker_features").fetchone()
        assert not db.execute("SELECT 1 FROM member_matches").fetchone()
        assert turn_groups.evidence(db, "a")[50][2] is None
    before = dump(diary)
    assert apply(diary, prepare(diary))["multiple"] == 0
    assert dump(diary) == before
    remote_voice.diarize.side_effect = prediction
    assert apply(diary, prepare(diary))["splits"] == 1
    with diary.db() as db:
        assert len(turn_groups.evidence(db, "a")) == 2
        assert not db.execute(
            "SELECT 1 FROM lines WHERE speaker=?", (speakers.MULTIPLE,)
        ).fetchone()


def test_long_unpunctuated_original_warns_without_cut(diary):
    with diary.db() as db:
        db.execute("UPDATE lines SET text='今天吃什么吃面条'")
    assert apply(diary, prepare(diary))["multiple"] == 1
    with diary.db() as db:
        assert db.execute("SELECT text FROM lines").fetchone()[0] == "今天吃什么吃面条"


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO line_deletions VALUES(50,0)",
        "INSERT INTO line_deletions VALUES(50,1000)",
        "INSERT INTO clip_deletions VALUES('a',1000)",
        "INSERT INTO clip_deletions VALUES('a',0)",
        "INSERT INTO member_samples(line_id,member_id) VALUES(50,1)",
        "INSERT INTO speaker_manual VALUES(50,'甲')",
        "INSERT INTO member_exclusions VALUES(50)",
        "INSERT INTO line_text_versions(line_id,version,text) VALUES(50,1,'已修订')",
        "INSERT INTO refinements(kind,target,state) VALUES('line','50','done')",
        "INSERT INTO refinements(kind,target,state) VALUES('clip','a','working')",
        "INSERT INTO recap_cursor VALUES('mark:2020-02-06:50','1')",
        "UPDATE lines SET speaker='旧姓名'",
        "UPDATE lines SET end_ms=end_ms+4100",
        "INSERT INTO highlights VALUES('h','d','a',0,1,'h','c','r','q',1,50,50,0)",
    ],
)
def test_do_not_touch_protected(diary, sql):
    with diary.db() as db:
        db.execute(sql)
    before = dump(diary)
    assert apply(diary, prepare(diary))["skipped"] == 1
    assert dump(diary) == before and not remote_voice.diarize.called


def test_secondary_highlight_protects_interior_by_time(diary):
    with diary.db() as db:
        db.execute(
            "INSERT INTO clips VALUES('b','r',?,?,'','b.wav',1)", (LO, LO + 4000)
        )
        db.execute(
            "INSERT INTO lines VALUES(99,'a',?,?,'未确认','开始')", (BASE - 2000, BASE)
        )
        db.execute(
            "INSERT INTO lines VALUES(8,'a',?,?,'未确认','结束')",
            (BASE + 4000, BASE + 5000),
        )
        db.execute(
            "INSERT INTO highlights VALUES('h','d','b',0,1,'h','c','r','q',1,1,8,0)"
        )
        ranges = [
            {
                "clip": "b",
                "first_line": 1,
                "last_line": 1,
                "start_ms": LO,
                "end_ms": LO + 3000,
            },
            {
                "clip": "a",
                "first_line": 99,
                "last_line": 8,
                "start_ms": BASE - 2000,
                "end_ms": BASE + 5000,
            },
        ]
        db.execute(
            "INSERT INTO recap_cursor VALUES('sources:h',?)", (json.dumps(ranges),)
        )
    assert apply(diary, prepare(diary))["protected"] == 3
    assert not remote_voice.diarize.called


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE lines SET text='新初稿'",
        "INSERT INTO speaker_manual VALUES(50,'人工')",
        "INSERT INTO member_samples(line_id,member_id) VALUES(50,1)",
        "INSERT INTO line_deletions VALUES(50,111)",
        "INSERT INTO recap_cursor VALUES('mark:2020-02-06:50','1')",
        "INSERT INTO line_text_versions(line_id,version,text) VALUES(50,1,'新文稿')",
    ],
)
def test_concurrent_change_retries(diary, sql):
    plan = prepare(diary)
    with diary.db() as db:
        db.execute(sql)
    before = dump(diary)
    with pytest.raises(ValueError):
        apply(diary, plan)
    assert dump(diary) == before


def test_missing_input_and_service_failure(diary):
    before = dump(diary)
    remote_voice.diarize.side_effect = TimeoutError()
    with pytest.raises(TimeoutError):
        prepare(diary)
    (diary.root / "audio" / "r" / "a.wav").unlink()
    with pytest.raises(ValueError):
        prepare(diary)
    assert dump(diary) == before


def test_profile_matching_and_same_person_conflict(diary, monkeypatch):
    monkeypatch.setattr(members, "profiles", lambda db: {1: [(1.0,) * 192] * 2})
    monkeypatch.setattr(members, "_identify", lambda *_: 1)
    monkeypatch.setattr(
        speakers, "_extract", lambda *args: {i: (1900, VOICE) for i, a, b in args[-1]}
    )
    with diary.db() as db:
        db.execute(
            "INSERT INTO lines VALUES(51,'a',?,?,'未确认','收到。')",
            (BASE + 4100, BASE + 6500),
        )
    assert apply(diary, prepare(diary))["matched"] == 1
    with diary.db() as db:
        assert list(map(tuple, db.execute("SELECT * FROM member_matches"))) == [(51, 1)]


def test_partial_writer_failure_rolls_back(diary, monkeypatch):
    plan = prepare(diary)
    before = dump(diary)
    monkeypatch.setattr(turn_groups, "save", Mock(side_effect=RuntimeError("stop")))
    with pytest.raises(RuntimeError):
        apply(diary, plan)
    assert dump(diary) == before


def test_reject_mutated_text(diary, monkeypatch):
    before = dump(diary)
    monkeypatch.setattr(
        turns,
        "_split",
        lambda *_: [
            (BASE, BASE + 1800, "未确认", "改写", 0),
            (BASE + 1800, BASE + 4000, "未确认", "内容", 1),
        ],
    )
    with pytest.raises(ValueError):
        prepare(diary)
    assert dump(diary) == before


def test_day_only_preserves_previous_clip_history(diary):
    with diary.db() as db:
        db.execute(
            "INSERT INTO lines VALUES(12,'a',?,?,'未确认','第一句')",
            (BASE + 4000, BASE + 5300),
        )
        db.execute(
            "INSERT INTO lines VALUES(13,'a',?,?,'未确认','第二句')",
            (BASE + 5500, BASE + 7200),
        )
        db.execute(
            "INSERT INTO speaker_features VALUES(12,'f',0,NULL,6),(13,'f',0,NULL,7)"
        )
        archive = json.dumps(
            {
                "undo": [
                    {
                        "source_id": 12,
                        "child_ids": [12, 13],
                        "start_ms": BASE + 4000,
                        "end_ms": BASE + 7200,
                    }
                ]
            }
        )
        db.execute("INSERT INTO recap_cursor VALUES('turns:20200206:a',?)", (archive,))
    stats = apply(diary, prepare(diary))
    assert stats["protected"] == 2 and stats["scanned"] == 1
    with diary.db() as db:
        links = turn_groups.evidence(db, "a")
        assert len(links) == 4 and links[12][2] != links[13][2]
        assert (
            db.execute(
                "SELECT stamp FROM recap_cursor WHERE day LIKE 'turns:%'"
            ).fetchone()[0]
            == archive
        )
        assert [
            r[0]
            for r in db.execute(
                "SELECT number FROM speaker_features WHERE line_id IN (12,13) ORDER BY line_id"
            )
        ] == [6, 7]


def test_audio_replaced_after_inference(diary):
    plan = prepare(diary)
    before = dump(diary)
    with (diary.root / "audio" / "r" / "a.wav").open("ab") as wav:
        wav.write(b"extra")
    with pytest.raises(ValueError):
        apply(diary, plan)
    assert dump(diary) == before


def test_external_adapter_generated_ids_and_transaction_rollback(diary, monkeypatch):
    # Exercise the regular PG adapter on synthetic local rows without networking.
    class Local(external_db.Database):
        def raw(self, sql, params=()):
            if sql == "SELECT slot FROM diary_layout WHERE slot=1 FOR UPDATE":
                sql = "BEGIN IMMEDIATE"
            return self.connection.execute(
                sql.replace("%%", "%").replace("%s", "?"), params
            )

    original = diary.db

    @contextmanager
    def connect():
        with original() as db:
            yield Local(db, "postgresql")

    monkeypatch.setattr(diary, "db", connect)
    plan = prepare(diary)
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        assert turn_reprocess.apply(db, plan)["added"] == 1
        assert set(turn_groups.evidence(db, "a")) == {50, 51}
        db.connection.rollback()
    with connect() as db:
        assert not turn_groups.evidence(db, "a")
        assert db.execute("SELECT text FROM lines").fetchone()[0] == TEXT
