"""Synthetic voice vectors and empty test WAVs only."""

import json
import sqlite3
import wave
from unittest.mock import Mock

import pytest

from app import highlight_voices as voices
from app import speakers
from app.store import schema

HIGHLIGHT = {
    "sources": [
        {"clip": "a", "start_ms": 1000, "end_ms": 6000},
        {"clip": "b", "start_ms": 10000, "end_ms": 16000},
    ]
}


def vector(n):
    return speakers.VECTOR.pack(*(float(i == n) for i in range(192)))


def sentence(a, b, label=1):
    return {
        "audio_start_ms": a,
        "audio_end_ms": b,
        "speaker": f"说话人 {label}" if label is not None else "未确认",
        "text": "这样可以吗？",
    }


@pytest.fixture
def db():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("PRAGMA foreign_keys=ON;" + schema())
    db.executescript("""
        INSERT INTO recordings(id,name,start_ms,mode,state,created)
          VALUES('r','synthetic',0,'clean','ready','');
        INSERT INTO clips VALUES('a','r',0,6000,'','a.wav',1);
        INSERT INTO clips VALUES('b','r',10000,16000,'','b.wav',1);
        INSERT INTO clips VALUES('profiles','r',20000,50000,'','samples.wav',1);
        INSERT INTO lines VALUES(10,'a',1500,3800,'未确认','源一');
        INSERT INTO lines VALUES(11,'a',4100,4600,'未确认','源二');
        INSERT INTO lines VALUES(20,'b',11000,13500,'未确认','源三');
        INSERT INTO lines VALUES(21,'b',14000,14600,'未确认','源四');
        INSERT INTO family_members VALUES(1,'测试甲',1),(2,'测试乙',1);
        INSERT INTO member_roles VALUES(1,'孩子'),(2,'爸爸');
    """)
    for index in range(4):
        lid = 100 + index
        mid = 1 + index // 2
        a = 20000 + index * 2500
        db.execute(
            "INSERT INTO lines VALUES(?,'profiles',?,?,'未确认','声纹样例')",
            (lid, a, a + 2300),
        )
        db.execute(
            "INSERT INTO speaker_features VALUES(?,'synthetic',2000,?,NULL)",
            (lid, vector(mid)),
        )
        db.execute(
            "INSERT INTO member_samples(line_id,member_id) VALUES(?,?)", (lid, mid)
        )
    db.commit()
    yield db
    db.close()


def identify(db, segments, match):
    features = {i: (1900, vector(mid)) for i, mid in enumerate(match) if mid}
    return voices.resolve(db, HIGHLIGHT, segments, features)


def names(db, lines):
    return [s["speaker"] for s in voices.display(db, lines)]


def test_cross_clip_offsets_and_playback_boundaries(db):
    segments = [sentence(500, 2800), sentence(4600, 5600), sentence(6000, 8500)]
    result = voices.display(db, identify(db, segments, []))
    assert [(s["start_ms"], s["end_ms"], s["clip"]) for s in result] == [
        (1500, 3800, "a"),
        (5600, 10600, "a"),
        (11000, 13500, "b"),
    ]
    assert [s.get("id") for s in result] == [10, None, 20]
    assert [s["audio_start_ms"] for s in result] == [500, 4600, 6000]
    assert [s["audio_end_ms"] for s in result] == [2800, 5600, 8500]
    boundary = identify(db, [sentence(4900, 5000), sentence(5000, 5100)], [])
    assert boundary[0]["end_ms"] == 6000
    assert boundary[1]["start_ms"] == 10000


@pytest.mark.parametrize("a,b", [(-1, 100), (True, 100), (100, 100), (0, 11001)])
def test_invalid_audio_range_rejected(db, a, b):
    with pytest.raises(ValueError):
        identify(db, [sentence(a, b)], [])


def test_no_writes_no_names_and_short_answers_follow_registered_voice(db):
    db.execute("PRAGMA query_only=ON")
    segments = [
        sentence(500, 2800),
        sentence(3100, 3600),
        sentence(6000, 8500, 2),
        sentence(9000, 9600, 2),
        sentence(9800, 10200, None),
    ]
    saved = identify(db, segments, [1, None, 2])
    payload = json.dumps(saved, ensure_ascii=False)
    assert "测试" not in payload and "embedding" not in payload
    assert [r["member_id"] for r in saved] == [1, 1, 2, 2, None]
    shown = voices.display(db, json.loads(payload))
    assert [r["speaker"] for r in shown] == [
        "测试甲",
        "测试甲",
        "测试乙",
        "测试乙",
        speakers.UNKNOWN,
    ]
    assert [r["member_role"] for r in shown] == ["孩子", "孩子", "爸爸", "爸爸", ""]
    assert all("voice_id" not in r for r in shown)
    assert names(db, identify(db, [sentence(3100, 3600)], [])) == ["讲话人 1"]
    assert json.dumps(saved, ensure_ascii=False) == payload


def test_dynamic_names_roles_and_removed_profile(db):
    saved = identify(db, [sentence(500, 2800), sentence(3100, 3600)], [1])
    db.execute("UPDATE family_members SET name='新称呼' WHERE id=1")
    db.execute("UPDATE member_roles SET role_code='妈妈' WHERE member_id=1")
    assert [(s["speaker"], s["member_role"]) for s in voices.display(db, saved)] == [
        ("新称呼", "妈妈"),
        ("新称呼", "妈妈"),
    ]
    db.execute("DELETE FROM member_samples WHERE line_id=101")
    assert names(db, saved) == ["讲话人 1", "讲话人 1"]
    db.execute("DELETE FROM family_members WHERE id=1")
    assert names(db, saved) == ["讲话人 1", "讲话人 1"]


def test_one_cloud_speaker_cannot_claim_two_members(db):
    saved = identify(
        db,
        [sentence(500, 2800), sentence(3100, 3600), sentence(6000, 8500)],
        [1, None, 2],
    )
    assert names(db, saved) == ["讲话人 1"] * 3
    assert all(r["member_id"] is None for r in saved)


def test_two_cloud_speakers_cannot_claim_same_member(db):
    saved = identify(db, [sentence(500, 2800), sentence(6000, 8500, 2)], [1, 1])
    assert names(db, saved) == ["讲话人 1", "讲话人 2"]


def test_dynamic_manual_precedence_and_exclusion(db):
    saved = identify(
        db,
        [sentence(500, 2800), sentence(3100, 3600), sentence(6000, 8500, 2)],
        [1, None, 2],
    )
    db.execute("INSERT INTO speaker_manual VALUES(10,'测试乙')")
    db.execute("INSERT INTO manual_members VALUES(10,2)")
    db.execute("INSERT INTO member_exclusions VALUES(10)")
    assert names(db, saved) == ["测试乙", "讲话人 1", "讲话人 2"]
    db.execute("DELETE FROM manual_members")
    db.execute("UPDATE speaker_manual SET label='自定义称呼'")
    assert names(db, saved) == ["自定义称呼", "讲话人 1", "测试乙"]
    db.execute("DELETE FROM speaker_manual")
    assert names(db, saved) == ["讲话人 1", "讲话人 1", "测试乙"]


def test_sample_anchor_keeps_its_identity_only(db):
    db.execute("INSERT INTO speaker_features VALUES(10,'x',2000,?,1)", (vector(2),))
    db.execute("INSERT INTO member_samples(line_id,member_id) VALUES(10,2)")
    saved = identify(db, [sentence(500, 2800), sentence(3100, 3600)], [1])
    assert names(db, saved) == ["测试乙", "讲话人 1"]
    assert db.execute("SELECT count(*) FROM member_samples").fetchone()[0] == 5


def test_single_old_correction_does_not_name_two_cloud_speakers(db):
    db.execute("INSERT INTO speaker_manual VALUES(10,'自定义称呼')")
    saved = identify(db, [sentence(500, 1650), sentence(1650, 2800, 2)], [])
    assert all("id" not in line for line in saved)
    assert names(db, saved) == ["讲话人 1", "讲话人 2"]
    assert names(db, identify(db, [sentence(500, 2800)], [])) == ["自定义称呼"]


def test_reused_mixed_source_is_for_navigation_only(db):
    db.execute("UPDATE lines SET speaker=? WHERE id=10", (speakers.MULTIPLE,))
    saved = identify(db, [sentence(500, 1650), sentence(1650, 2800, 2)], [])
    assert [s["id"] for s in saved] == [10, 10]
    assert all(s.get("source_only") for s in saved)
    db.execute("INSERT INTO speaker_manual VALUES(10,'自定义称呼')")
    assert names(db, saved) == ["讲话人 1", "讲话人 2"]


def test_many_highlights_share_queries_but_never_names(db):
    first = identify(db, [sentence(500, 2800), sentence(3100, 3600)], [1])
    second = identify(db, [sentence(6000, 8500), sentence(9000, 9600)], [2])
    third = identify(db, [sentence(3100, 3600)], [])
    sql = []
    db.set_trace_callback(sql.append)
    result = voices.display_many(db, [first, second, third, []] * 50)
    db.set_trace_callback(None)
    assert len(sql) == 3
    assert len(result) == 200
    assert [[s["speaker"] for s in batch] for batch in result[:4]] == [
        ["测试甲", "测试甲"],
        ["测试乙", "测试乙"],
        ["讲话人 1"],
        [],
    ]
    assert voices.display_many(db, []) == []
    assert voices.display_many(db, [[], []]) == [[], []]


def test_overlapping_cloud_speakers_and_multi_source_intervals(db):
    saved = identify(db, [sentence(500, 2800), sentence(2500, 3600, 2)], [1, 2])
    assert names(db, saved) == [speakers.MULTIPLE] * 2
    db.execute("INSERT INTO speaker_manual VALUES(10,'测试甲'),(11,'测试乙')")
    assert names(db, identify(db, [sentence(500, 3600)], [1])) == [speakers.MULTIPLE]
    db.execute("UPDATE lines SET speaker=? WHERE id=20", (speakers.MULTIPLE,))
    assert names(db, identify(db, [sentence(6000, 8500)], [1])) == [speakers.MULTIPLE]


def test_extract_once_on_exported_wav_skips_short_and_overlapping(
    monkeypatch, tmp_path
):
    path = tmp_path / "synthetic.wav"
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(bytes(12000 * 32))
    monkeypatch.setattr(speakers, "available", lambda: True)
    monkeypatch.setattr(speakers, "_files", lambda: ("python", "model"))
    spy = Mock(return_value={0: (1900, vector(1))})
    monkeypatch.setattr(speakers, "_extract", spy)
    parts = [
        sentence(500, 2800),
        sentence(3100, 3600),
        sentence(6000, 8500, 2),
        sentence(8000, 10500, 1),
    ]
    assert voices.prepare(path, parts) == spy.return_value
    spy.assert_called_once_with("python", "model", path, [(0, 500, 2800)])
    assert voices.prepare(path, parts[1:]) == {}
    with pytest.raises(ValueError):
        voices.prepare(path, [sentence(0, 12001)])
    monkeypatch.setattr(speakers, "available", lambda: False)
    with pytest.raises(ValueError):
        voices.prepare(path, parts)


def test_short_turn_edge_is_never_sampled_and_does_not_move_playback(
    db, monkeypatch, tmp_path
):
    path = tmp_path / "edge.wav"
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(bytes(11000 * 32))
    parts = [sentence(2640, 4480), sentence(4400, 7600, 2), sentence(7520, 10000)]
    monkeypatch.setattr(speakers, "available", lambda: True)
    monkeypatch.setattr(speakers, "_files", lambda: ("py", "model"))
    spy = Mock(return_value={1: (2900, vector(2)), 2: (2120, vector(1))})
    monkeypatch.setattr(speakers, "_extract", spy)
    features = voices.prepare(path, parts)
    spy.assert_called_once_with(
        "py", "model", path, [(1, 4480, 7520), (2, 7600, 10000)]
    )
    # The first usable window is now too short. Only a corroborating turn
    # with the same label can supply its identity.
    before = voices.resolve(db, HIGHLIGHT, parts, {})
    assert names(db, before) == ["讲话人 1", "讲话人 2", "讲话人 1"]
    saved = voices.resolve(db, HIGHLIGHT, parts, features)
    assert names(db, saved) == ["测试甲", "测试乙", "测试甲"]
    assert [(x["audio_start_ms"], x["audio_end_ms"]) for x in saved] == [
        (2640, 4480),
        (4400, 7600),
        (7520, 10000),
    ]
    assert all("short_voice" not in x for x in voices.display(db, saved))


@pytest.mark.parametrize(
    "ranges",
    [
        [(0, 2100, 1), (2019, 4000, 2)],
        [(0, 2100, 1), (2020, 4000, None)],
        [(0, 2100, 1), (2020, 2100, 2)],
        [(0, 2100, 1), (2020, 2260, 2)],
        [(0, 2100, 1), (2020, 2080, 2)],
    ],
)
def test_true_overlap_and_ambiguous_edges_stay_mixed(ranges):
    _, mixed = voices._voice_windows(ranges)
    assert mixed == {0, 1}


def test_tiny_edge_does_not_steal_the_other_manual_identity(db):
    db.execute("UPDATE lines SET start_ms=3800 WHERE id=11")
    db.execute("INSERT INTO speaker_manual VALUES(10,'手工甲'),(11,'手工乙')")
    parts = [sentence(500, 2840), sentence(2760, 3600, 2)]
    saved = identify(db, parts, [])
    assert names(db, saved) == ["手工甲", "手工乙"]
    assert [(x["start_ms"], x["end_ms"]) for x in saved] == [(1500, 3840), (3760, 4600)]


def test_tiny_edge_limits_and_same_label():
    assert voices._voice_windows([(0, 320, 1), (240, 560, 2)]) == (
        [(0, 240), (320, 560)],
        set(),
    )
    assert voices._voice_windows([(0, 319, 1), (239, 559, 2)])[1] == {0, 1}
    assert voices._voice_windows([(0, 2000, 1), (1999, 3999, 2)]) == (
        [(0, 1999), (2000, 3999)],
        set(),
    )
    assert voices._voice_windows([(0, 2000, 1), (2000, 4000, 2)]) == (
        [(0, 2000), (2000, 4000)],
        set(),
    )
    assert voices._voice_windows([(0, 2000, 1), (1940, 4000, 1)]) == (
        [(0, 2000), (1940, 4000)],
        set(),
    )
    assert voices._voice_windows([(0, 2000, 1), (300, 600, 2), (1940, 4000, 3)])[1] == {
        0,
        1,
        2,
    }
