"""Isolated two-day member recognition tests, with distinct synthetic vectors."""

import json
from datetime import datetime
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app import jobs, main, members, review, speakers
from app.store import TZ, Store

FIRST = int(datetime(2026, 2, 1, 13, tzinfo=TZ).timestamp() * 1000)
DAY = 86_400_000


def data(*coords, ms=2800):
    return ms, speakers.VECTOR.pack(*coords, *([0] * (192 - len(coords))))


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("DIARY_ACCESS_KEY", "fixture-access-code")
    monkeypatch.setenv("DIARY_LAN_HOST", "")
    python, model = tmp_path / "fixture-python", tmp_path / "fixture-model"
    for file in (python, model):
        file.write_bytes(b"nonempty")
    monkeypatch.setattr(speakers, "_files", lambda: (python, model))
    vectors = {}

    def extract(_python, _model, _path, windows):
        return {i: vectors[i] for i, _, _ in windows}

    monkeypatch.setattr(speakers, "_extract", Mock(side_effect=extract))
    with TestClient(
        main.application(tmp_path / "test", worker=False), headers={"X-Diary": "1"}
    ) as client:
        client.app.state.store.test_vectors = vectors
        assert client.post("/api/login", json={"key": "fixture-access-code"}).is_success
        yield client


def clip(api, cid, features, day=0):
    s = api.app.state.store
    start = FIRST + DAY * day
    folder = s.root / "audio" / cid
    folder.mkdir()
    (folder / "clean.wav").write_bytes(b"generated")
    ids = []
    with s.db() as db:
        db.execute(
            """INSERT INTO recordings(id,name,start_ms,mode,state,created)
                    VALUES(?, 'fixture', ?, 'clean','ready','')""",
            (cid, start),
        )
        db.execute(
            """INSERT INTO clips(id,parent,start_ms,end_ms,original,clean,done)
                       VALUES(?,?,?,?,'','clean.wav',1)""",
            (cid, cid, start, start + len(features) * 4000),
        )
        for i, feature in enumerate(features):
            pos = start + i * 4000
            line_id = db.execute(
                """INSERT INTO lines(clip,start_ms,end_ms,speaker,text)
                       VALUES(?,?,?,'未确认','合成原话')""",
                (cid, pos, pos + 3500),
            ).lastrowid
            ids.append(line_id)
            s.test_vectors[line_id] = feature
    return ids


def create(api, name="测试小周"):
    reply = api.post("/api/members", json={"name": name})
    assert reply.status_code == 200, reply.text
    return reply.json()["id"]


def add(api, mid, line):
    return api.post(
        f"/api/members/{mid}/samples", json={"line_id": line, "confirm": True}
    )


def register(api):
    ids = clip(api, "reference", [data(1, 0), data(0.98, 0.12)])
    mid = create(api)
    for lid in ids:
        assert add(api, mid, lid).is_success
    return mid, ids


def entries(api, day=2):
    state = api.get("/api/day", params={"day": f"2026-02-{day:02d}"}).json()
    return state["lines"]


def test_requires_consent_and_valid_reference_only(api):
    mid = create(api)
    ids = clip(api, "old", [data(1), data(1, ms=1300), (0, None)])
    path = f"/api/members/{mid}/samples"
    for confirm in (None, False, "true", 1):
        assert (
            api.post(path, json={"line_id": ids[0], "confirm": confirm}).status_code
            == 400
        )
    speakers._extract.assert_not_called()
    assert add(api, mid, ids[0]).is_success
    assert [row[0] for row in speakers._extract.call_args.args[-1]] == [ids[0]]
    assert add(api, mid, ids[0]).is_success
    assert speakers._extract.call_count == 1
    assert add(api, mid, ids[1]).status_code == 400
    assert add(api, mid, ids[2]).status_code == 400
    assert add(api, mid, 9876543).status_code == 404
    result = api.get("/api/members").json()
    profile = result["members"][0]
    assert not profile["ready"] and profile["sample_count"] == 1
    assert set(profile["samples"][0]) == {
        "clip",
        "line_id",
        "start_ms",
        "end_ms",
        "clip_start_ms",
    }
    assert set(profile) == {"id", "name", "samples", "enabled", "sample_count", "ready"}
    assert "合成原话" not in json.dumps(result, ensure_ascii=False)
    clip(api, "new", [data(0.97, 0.1)], 1)
    speakers.analyze(api.app.state.store, "new")
    assert entries(api)[0]["member_id"] is None


def test_future_audio_only_cross_day_with_unseen_stranger_and_no_self_training(api):
    s = api.app.state.store
    (old_id,) = clip(api, "backlog", [data(0.95, 0.10)])
    mid, refs = register(api)
    speakers.analyze(s, "backlog")
    assert next(x for x in entries(api, 1) if x["id"] == old_id)["member_id"] is None
    controls = [data(0.9, 0.21), data(0, 0, 1), data(0.95, 0.08, ms=1400), (0, None)]
    clip(api, "today", controls, 1)
    speakers.analyze(s, "today")
    lines = entries(api)
    assert [x["member_id"] for x in lines] == [mid, None, None, None]
    assert lines[0]["speaker_source"] == "auto" and lines[0]["speaker"] == "测试小周"
    assert all(x["speaker_source"] == "session" for x in lines[1:])
    assert all("embedding" not in x and "signature" not in x for x in lines)
    assert api.get("/api/members").json()["members"][0]["sample_count"] == 2
    assert {x["id"] for x in entries(api, 1) if x["speaker_source"] == "sample"} == set(
        refs
    )
    assert api.post("/api/speakers/backlog", json={}).is_success
    assert review.run_one(s)
    assert next(x for x in entries(api, 1) if x["id"] == old_id)["member_id"] == mid


def test_manual_overrides_and_undo_never_revive_rejected_inference(api):
    s = api.app.state.store
    register(api)
    [lid] = clip(api, "current", [data(0.91, -0.2)], 1)
    speakers.analyze(s, "current")
    assert entries(api)[0]["speaker_source"] == "auto"
    speakers.correct(s, lid, "另一位")
    speakers.analyze(s, "current")
    line = entries(api)[0]
    assert (line["speaker"], line["speaker_source"], line["member_id"]) == (
        "另一位",
        "manual",
        None,
    )
    speakers.correct(s, lid, "")
    again = Store(s.root)
    with again.db() as db:
        members.mark_rematch(db, "current")
    speakers.analyze(again, "current")
    assert entries(api)[0]["member_id"] is None
    assert api.get("/api/members").json()["members"][0]["sample_count"] == 2


def test_ambiguous_evidence_and_duplicate_names(api):
    s = api.app.state.store
    first, ids = register(api)
    assert api.post("/api/members", json={"name": "   测试 小周　"}).status_code == 409
    second = create(api, "另一个名字")
    assert (
        api.post(f"/api/members/{second}", json={"name": "测试小周"}).status_code == 409
    )
    assert api.post(f"/api/members/{second}", json={"name": "另一个名字 "}).is_success
    assert first != second
    assert add(api, second, ids[0]).status_code == 409
    for lid in clip(api, "another", [data(0.99, 0.13), data(0.99, -0.10)]):
        assert add(api, second, lid).is_success
    clip(api, "tie", [data(0.97, 0.04)], 1)
    speakers.analyze(s, "tie")
    assert entries(api)[0]["member_id"] is None
    assert len(api.get("/api/members").json()["members"]) == 2


@pytest.mark.parametrize("action", ["disable", "delete", "remove", "replace"])
def test_invalidate_predictions_without_erasing_audio(api, action):
    s = api.app.state.store
    mid, refs = register(api)
    clip(api, "test", [data(0.95, 0.12)], 1)
    speakers.analyze(s, "test")
    assert entries(api)[0]["member_id"] == mid
    path = f"/api/members/{mid}"
    assert api.post(path, json={"name": "新名字"}).is_success
    assert entries(api)[0]["speaker"] == "新名字"
    if action == "disable":
        assert api.post(path, json={"enabled": False}).is_success
        assert not api.get("/api/members").json()["members"][0]["ready"]
        assert api.post(path, json={"enabled": True}).is_success
        speakers.analyze(s, "test")
    elif action == "replace":
        with s.db() as db:
            db.execute(
                "UPDATE speaker_features SET signature='changed' WHERE line_id=?",
                (refs[0],),
            )
    else:
        endpoint = path + (
            "/delete" if action == "delete" else f"/samples/{refs[0]}/remove"
        )
        assert api.post(endpoint, json={}).status_code == 400
        assert api.post(endpoint, json={"confirm": True}).is_success
        if action == "delete":
            assert api.get("/api/members").json()["members"] == []
    assert entries(api)[0]["member_id"] is None
    assert (s.root / "audio" / "reference" / "clean.wav").is_file()
    assert len(entries(api, 1)) == 2


def test_aliases_hide_manual_and_member_labels_from_model_rows(api):
    s = api.app.state.store
    mid, _ = register(api)
    [lid] = clip(api, "labels", [data(1)])
    speakers.correct(s, lid, "手改昵称")
    assert api.post(f"/api/members/{mid}", json={"enabled": False}).is_success
    with s.db() as db:
        aliases = members.aliases(db)
        assert set(aliases) == {"手改昵称", "测试小周"}
        rows = [
            dict(x)
            for x in db.execute(
                "SELECT id,clip AS recording_id,start_ms,end_ms,speaker,text FROM lines"
            )
        ]
        speakers.annotate(db, rows)
    rows[0]["text"] = "测试小周在喊手改昵称"
    sent = json.dumps(jobs._model_rows(rows, aliases), ensure_ascii=False)
    for token in (
        "手改昵称",
        "测试小周",
        "member_id",
        "speaker_options",
        "embedding",
        "signature",
    ):
        assert token not in sent


def test_validation_and_auth(api):
    for name in ("", "长" * 17, None, "a\nb"):
        assert api.post("/api/members", json={"name": name}).status_code == 400
    mid = create(api)
    assert api.post(f"/api/members/{mid}", json={"enabled": "true"}).status_code == 400
    assert (
        api.post(
            f"/api/members/{mid}", json={"enabled": False}, headers={"X-Diary": ""}
        ).status_code
        == 403
    )
    api.post("/api/logout", json={})
    assert api.get("/api/members").status_code == 401
    assert api.post("/api/members", json={"name": "不可见"}).status_code == 401


def test_sample_must_be_removed_before_changing_speaker(api):
    mid, refs = register(api)
    lid = refs[0]
    path = f"/api/line/{lid}/speaker"
    result = api.post(path, json={"label": "另一位"})
    assert result.status_code == 409 and "先移除" in result.json()["detail"]
    assert api.get("/api/members").json()["members"][0]["sample_count"] == 2
    assert entries(api, 1)[0]["speaker_source"] == "sample"
    assert api.post(
        f"/api/members/{mid}/samples/{lid}/remove", json={"confirm": True}
    ).is_success
    assert api.post(path, json={"label": "另一位"}).is_success
    assert api.get("/api/members").json()["members"][0]["sample_count"] == 1
    assert entries(api, 1)[0]["speaker"] == "另一位"


def test_enrollment_refreshes_stale_cached_vector(api):
    s = api.app.state.store
    [lid] = clip(api, "replaced", [data(1)])
    speakers.analyze(s, "replaced")
    assert speakers._extract.call_count == 1
    s.test_vectors[lid] = (0, None)
    (s.root / "audio" / "replaced" / "clean.wav").write_bytes(b"changed input")
    assert add(api, create(api), lid).status_code == 400
    assert speakers._extract.call_count == 2
    assert api.get("/api/members").json()["members"][0]["sample_count"] == 0


def test_conflicting_manual_correction_cannot_become_wrong_sample(api):
    mid = create(api)
    [lid] = clip(api, "manual-conflict", [data(1)])
    speakers.correct(api.app.state.store, lid, "另一个名字")
    assert add(api, mid, lid).status_code == 409
    speakers.correct(api.app.state.store, lid, "")
    assert add(api, mid, lid).is_success
