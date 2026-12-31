"""A mixed window remains intact and can never seed a single-member voiceprint."""

from datetime import date
from unittest.mock import Mock

import pytest
import test_voice_queue
from fastapi import HTTPException
from test_voice_queue import DAY, START, enqueue, values

from app import jobs, member_backfill, members, remote_voice, speakers, timeline, turns

store = test_voice_queue.store
WORDS = "大家到了吗？\n到了。"
MULTI = "多人待确认"


def capture(raw, text=WORDS, length=2300):
    with pytest.MonkeyPatch.context() as patch:
        request = Mock(side_effect=raw)
        patch.setattr(remote_voice, "diarize", request)
        out = turns._split(
            None, bytes(length * 32), 0, (0, length, "", text), turns._clauses(text)
        )
    return out


def result(pad=0, kind="base"):
    intervals = [(100, 1200, 1, False), (1300, 2100, 2, False)]
    if kind == "overlap":
        intervals = [(100, 1300, 0, True), (800, 1600, 1, True), (1640, 2200, 2, False)]
    elif kind == "drift":
        intervals = [(100, 850, 0, False), (930, 2100, 1, False)]
    elif kind == "short":
        intervals = [(100, 1200, 0, False), (1400, 1650, 2, False)]
    elif kind == "gap":
        intervals = [(100, 950, 0, False), (1600, 2100, 1, False)]
    return [(a + pad, b + pad, k, o) for a, b, k, o in intervals]


@pytest.mark.parametrize("kind", ["overlap", "drift", "gap"])
def test_two_independent_multi_results_need_not_agree_on_exact_count(kind):
    assert capture([result(3850, kind), result()]) == [(0, 2300, MULTI, WORDS, None)]


def test_one_pass_or_noise_is_not_enough():
    assert not capture([result(3850, "short")])
    assert not capture([result(3850, "overlap"), result(0, "short")])
    assert not capture([result(3850), [(0, 2200, 0, False)]])


def test_long_unpunctuated_can_only_be_marked(monkeypatch):
    monkeypatch.setenv("DIARY_SPEAKER_TURNS", "1")
    monkeypatch.setattr(remote_voice, "enabled", lambda: True)
    monkeypatch.setattr(remote_voice, "_settings", lambda: ("http://test", "mock"))
    monkeypatch.setattr(turns.local_asr, "read_pcm", lambda _: bytes(3200 * 32))
    monkeypatch.setattr(
        remote_voice, "diarize", Mock(side_effect=[result(3400), result()])
    )
    text = "怎么走，可以走这边吗"
    assert turns.refine(None, 0, [(0, 3200, "未确认", text)]) == {
        0: [(0, 3200, MULTI, text, None)]
    }


def test_pending_survives_rematching_and_allows_manual_override(store, monkeypatch):
    monkeypatch.setenv("DIARY_SPEAKER_TURNS", "1")
    remote_voice.transcribe.return_value = WORDS
    monkeypatch.setattr(
        remote_voice, "diarize", Mock(side_effect=[result(3850, "overlap"), result()])
    )
    enqueue(store)
    assert jobs.run_one(store)
    assert values(store, "SELECT state FROM recordings") == ["ready"]
    assert values(store, "SELECT state FROM speaker_jobs") == ["done"]
    assert values(store, "SELECT text FROM lines") == [WORDS]
    assert values(store, "SELECT speaker FROM lines") == [MULTI]
    assert not values(store, "SELECT line_id FROM speaker_features")
    assert not values(store, "SELECT line_id FROM member_matches")
    speakers._extract.assert_not_called()
    with store.db() as db:
        lid = db.execute("SELECT id FROM lines").fetchone()[0]
        db.execute("INSERT INTO family_members(id,name) VALUES(1,'家人')")
        assert not member_backfill.candidates(db, " AND l.id=?", (lid,), recheck=True)
        with pytest.raises(HTTPException, match="多人"):
            members._candidate(db, lid, 1)

    def read():
        with store.db() as db:
            rows = [dict(r) for r in db.execute("SELECT * FROM lines")]
            speakers.annotate(db, rows)
            clips = {"record-0": {"session_id": "test"}}
            raw, options, _, _ = timeline._day_index(
                db, date.fromisoformat(DAY), clips, True
            )
            assert raw[0][4] == rows[0]["speaker"]
            assert MULTI not in options["test"]
            return rows[0]

    row = read()
    assert row["start_ms"] == START + 100 and row["end_ms"] == START + 2400
    assert (
        row["speaker"] == MULTI
        and not row["speaker_linked"]
        and not row["speaker_manual"]
    )
    assert MULTI not in row["speaker_options"]
    speakers.correct(store, lid, "", member_id=1)
    speakers.analyze(store, "record-0")
    assert read()["speaker"] == "家人"
    speakers.correct(store, lid, "")
    assert read()["speaker"] == MULTI
