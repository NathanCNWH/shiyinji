"""Isolated two-day member recognition tests, with distinct synthetic vectors."""

import json
from contextlib import contextmanager
from datetime import datetime
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app import external_db, jobs, main, member_backfill, members, review, speakers
from app.store import TZ, Store, schema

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
    assert set(profile) == {
        "id",
        "name",
        "role",
        "samples",
        "enabled",
        "sample_count",
        "valid_samples",
        "ready",
    }
    assert (
        profile["valid_samples"] == 1 and result["backfill"]["state"] == "insufficient"
    )
    assert "合成原话" not in json.dumps(result, ensure_ascii=False)
    clip(api, "new", [data(0.97, 0.1)], 1)
    speakers.analyze(api.app.state.store, "new")
    assert entries(api)[0]["member_id"] is None


def test_old_upload_finishing_after_registration_uses_current_profiles(api):
    s = api.app.state.store
    (old_id,) = clip(api, "backlog", [data(0.95, 0.10)])
    mid, refs = register(api)
    speakers.analyze(s, "backlog")
    assert next(x for x in entries(api, 1) if x["id"] == old_id)["member_id"] == mid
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
        assert entries(api)[0]["member_id"] is None
        assert api.post(path, json={"enabled": True}).is_success
        assert entries(api)[0]["member_id"] is None
        assert jobs.run_one(s)
        assert entries(api)[0]["member_id"] == mid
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
    if action != "disable":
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


def test_explicit_binding_is_not_training_and_follows_only_its_own_identity(api):
    store = api.app.state.store
    lid, other = clip(api, "test", [data(1), data(1)], 1)
    child = api.post("/api/members", json={"name": "小甲", "role": "孩子"}).json()["id"]
    parent = create(api, "小乙")
    line = f"/api/line/{lid}/speaker"
    assert api.post(line, json={"member_id": child}).is_success
    assert api.post(f"/api/line/{other}/speaker", json={"label": "小甲"}).is_success
    first, second = entries(api)
    assert first["member_options"] == [
        {"id": child, "name": "小甲", "role": "孩子"},
        {"id": parent, "name": "小乙", "role": ""},
    ]
    assert (
        first["speaker_manual"]
        and first["member_id"] == child
        and first["member_role"] == "孩子"
    )
    assert (
        second["speaker_manual"]
        and second["member_id"] is None
        and second["member_role"] == ""
    )
    speakers._extract.assert_not_called()
    with store.db() as db:
        assert not db.execute("SELECT 1 FROM member_samples").fetchone()
    assert add(api, parent, lid).status_code == 409
    assert api.post(
        f"/api/members/{child}", json={"name": "改名", "role": "其他家人"}
    ).is_success
    first, second = entries(api)
    assert first["speaker"] == "改名" and first["member_role"] == "其他家人"
    assert second["speaker"] == "小甲" and second["member_id"] is None
    assert api.post(f"/api/members/{child}", json={"enabled": False}).is_success
    assert api.post(line, json={"member_id": child}).status_code == 409
    first = entries(api)[0]
    assert [m["id"] for m in first["member_options"]] == [parent]
    assert first["member_id"] == child
    assert api.post(f"/api/members/{child}/delete", json={"confirm": True}).is_success
    first = entries(api)[0]
    assert (
        first["speaker"] == "改名"
        and first["speaker_manual"]
        and first["member_id"] is None
    )
    assert first["member_role"] == ""
    assert api.post(line, json={"member_id": parent}).is_success
    assert api.post(line, json={"label": ""}).is_success
    assert not entries(api)[0]["speaker_manual"]
    with store.db() as db:
        assert not db.execute("SELECT 1 FROM manual_members").fetchone()
        assert db.execute(
            "SELECT 1 FROM member_exclusions WHERE line_id=?", (lid,)
        ).fetchone()


def test_invalid_role_ambiguous_request_and_sample_conflict(api):
    mid, samples = register(api)
    second = create(api, "家人乙")
    endpoint = f"/api/line/{samples[0]}/speaker"
    for invalid in ["小名", 42, None, [], {}]:
        assert (
            api.post("/api/members", json={"name": "错", "role": invalid}).status_code
            == 400
        )
        assert (
            api.post(f"/api/members/{mid}", json={"role": invalid}).status_code == 400
        )
    for data_ in [
        {},
        {"member_id": mid, "label": "同名"},
        {"member_id": True},
        {"member_id": None},
        {"member_id": "1"},
        {"member_id": 0},
        {"member_id": 2**63},
    ]:
        assert api.post(endpoint, json=data_).status_code == 400
    assert api.post(endpoint, json={"member_id": second}).status_code == 409
    assert api.post(endpoint, json={"member_id": 999999}).status_code == 404
    assert api.post(f"/api/members/{mid}", json={"role": "爸爸"}).is_success
    assert entries(api, 1)[0]["member_role"] == "爸爸"
    assert api.post(f"/api/members/{mid}", json={"role": ""}).is_success
    assert entries(api, 1)[0]["member_role"] == ""


def test_scoped_request_idempotence_and_full_scan_precedence(api):
    endpoint = "/api/members/rematch"
    first = {"scope": "day", "day": "2026-02-01"}
    second = {"scope": "day", "day": "2026-02-02"}
    all_days = {"scope": "all"}
    for wrong in [
        {},
        {"scope": "day"},
        {"scope": "day", "day": "2026-02-31"},
        {"scope": "day", "day": False},
        {"scope": "day", "day": "20260201"},
        {"scope": "all", "day": "2026-02-01"},
        {"scope": "unknown"},
    ]:
        assert api.post(endpoint, json=wrong).status_code == 400
    mid, _ = register(api)
    store = api.app.state.store
    assert jobs.run_one(store)
    initial = api.post(endpoint, json=first).json()
    assert not initial["existing"] and initial["backfill"]["scope"] == "day"
    assert api.post(endpoint, json=first).json() == {**initial, "existing": True}
    assert api.post(endpoint, json=second).status_code == 409
    full = api.post(endpoint, json=all_days).json()
    assert not full["existing"] and full["backfill"]["scope"] == "all"
    assert api.post(endpoint, json=second).json() == {**full, "existing": True}
    assert jobs.run_one(store)
    assert not api.post(endpoint, json=second).json()["existing"]
    [lid] = clip(api, "reference-third", [data(1)])
    assert add(api, mid, lid).is_success
    assert progress(api)["scope"] == "all"


def test_day_recheck_leaves_other_day_and_hidden_automatic_matches_untouched(api):
    store = api.app.state.store
    mid, _ = register(api)
    assert jobs.run_one(store)
    another = create(api, "其他")
    assert api.post(f"/api/members/{mid}", json={"role": "妈妈"}).is_success
    [yesterday] = clip(api, "first", [data(1)])
    today, hidden, uncertain = clip(api, "second", [data(1), data(1), data(0, 1)], 1)
    speakers.analyze(store, "first")
    speakers.analyze(store, "second")
    with store.db() as db:
        db.execute("UPDATE member_matches SET member_id=?", (another,))
        db.execute("INSERT INTO member_matches VALUES(?,?)", (uncertain, another))
        db.execute("INSERT INTO line_deletions VALUES(?,1)", (hidden,))
    assert api.post(
        "/api/members/rematch", json={"scope": "day", "day": "2026-02-02"}
    ).is_success
    assert jobs.run_one(store, "review")
    with store.db() as db:
        assert dict(db.execute("SELECT line_id,member_id FROM member_matches")) == {
            yesterday: another,
            today: mid,
            hidden: another,
        }
    detail = api.get(
        "/api/records/lines", params={"day": "2026-02-02", "clip": "second"}
    )
    assert detail.is_success
    assert [r["member_role"] for r in detail.json()["lines"]] == ["妈妈", ""]
    report = progress(api)
    assert report["total"] == 2 and report["corrected"] == 1 and report["revoked"] == 1


def test_midnight_missing_features_extract_only_visible_eligible_day_targets(api):
    store = api.app.state.store
    mid, _ = register(api)
    assert jobs.run_one(store)
    ids = clip(api, "midnight", [data(1)] * 6)
    before, after, manual, excluded, hidden, short = ids
    midnight = FIRST + 11 * 3600000
    with store.db() as db:
        delta = midnight - 4000 - FIRST
        for table in ("clips", "lines"):
            field = "id" if table == "clips" else "clip"
            db.execute(
                f"UPDATE {table} SET start_ms=start_ms+?,end_ms=end_ms+? WHERE {field}='midnight'",
                (delta, delta),
            )
        db.execute("UPDATE lines SET end_ms=start_ms+800 WHERE id=?", (short,))
        db.execute("INSERT INTO line_deletions VALUES(?,1)", (hidden,))
        db.execute("INSERT INTO member_exclusions VALUES(?)", (excluded,))
    speakers.correct(store, manual, "手动")
    request = {"scope": "day", "day": "2026-02-02"}
    speakers._extract.reset_mock()
    assert api.post("/api/members/rematch", json=request).is_success
    assert jobs.run_one(store, "review")
    assert not jobs.run_one(store, "review")
    assert [w[0] for w in speakers._extract.call_args.args[-1]] == [after]
    result = progress(api)
    assert (
        result["feature_added"] == 1 and result["matched"] == 1 and result["total"] == 2
    )
    assert result["insufficient_voice"] == 1 and result["day"] == request["day"]
    with store.db() as db:
        assert dict(db.execute("SELECT line_id,member_id FROM member_matches")) == {
            after: mid
        }
        assert not db.execute(
            "SELECT 1 FROM speaker_features WHERE line_id=?", (before,)
        ).fetchone()
        assert db.execute("SELECT COUNT(*) FROM member_samples").fetchone()[0] == 2
    assert api.post("/api/members/rematch", json={"scope": "all"}).is_success
    assert jobs.run_one(store, "review")
    assert [w[0] for w in speakers._extract.call_args.args[-1]] == [before]
    assert progress(api)["unchanged"] == 1


def test_source_missing_does_not_abort_later_clips_and_hidden_during_extraction_wins(
    api, monkeypatch
):
    store = api.app.state.store
    mid, _ = register(api)
    [gone] = clip(api, "gone", [data(1)], 1)
    [hidden, good] = clip(api, "old", [data(1)] * 2, 1)
    with store.db() as db:
        db.execute("UPDATE clips SET clean='missing.wav' WHERE id='gone'")
    original = speakers._extract

    def extract(*args):
        with store.db() as db:
            db.execute("INSERT INTO line_deletions VALUES(?,1)", (hidden,))
        return original(*args)

    monkeypatch.setattr(speakers, "_extract", extract)
    assert jobs.run_one(store, "review")
    assert progress(api)["unavailable"] == 1 and progress(api)["state"] == "running"
    assert jobs.run_one(Store(store.root), "review")
    assert progress(api)["feature_added"] == 1 and progress(api)["state"] == "done"
    with store.db() as db:
        assert not db.execute(
            "SELECT 1 FROM speaker_features WHERE line_id IN (?,?)", (gone, hidden)
        ).fetchone()
        assert dict(db.execute("SELECT line_id,member_id FROM member_matches")) == {
            good: mid
        }


def progress(api):
    response = api.get("/api/members")
    assert response.is_success
    result = response.json()["backfill"]
    assert set(result) == {
        "state",
        "scope",
        "day",
        "unchanged",
        "corrected",
        "revoked",
        "feature_added",
        "unavailable",
        "total",
        "scanned",
        "pending",
        "matched",
        "skipped",
        "revision",
        "insufficient_voice",
        "uncertain",
    }
    assert "embedding" not in response.text and "signature" not in response.text
    assert result["scanned"] == result["matched"] + result["skipped"]
    assert result["scanned"] + result["pending"] == result["total"]
    return result


def test_retroactive_one_by_one_not_by_number_or_day(api, monkeypatch):
    store = api.app.state.store
    assert progress(api)["state"] == "idle"
    ids = clip(
        api, "old", [data(1), data(0, 1), data(0.95, 0.01), data(1, ms=1500), (0, None)]
    )
    speakers.analyze(store, "old")
    with store.db() as db:
        db.execute(
            "UPDATE speaker_features SET number=2 WHERE line_id IN (?,?)", ids[:2]
        )
        db.execute("UPDATE speaker_features SET number=NULL WHERE line_id=?", (ids[2],))
    refs = clip(api, "reference", [data(1), data(0.98, 0.1)], 1)
    mid = create(api)
    assert add(api, mid, refs[0]).is_success
    assert progress(api)["state"] == "insufficient"
    assert not jobs.run_one(store)
    assert add(api, mid, refs[1]).is_success
    queued = progress(api)
    assert queued["state"] == "queued"
    status = api.get("/api/day/status?day=2026-02-01").json()
    assert status["backfill"] == queued and status["busy"]
    assert add(api, mid, refs[1]).is_success
    assert progress(api) == queued
    monkeypatch.setattr(
        speakers, "analyze", lambda *_: pytest.fail("unexpected speaker extraction")
    )
    monkeypatch.setattr(
        speakers, "_regroup", lambda *_: pytest.fail("unexpected regroup")
    )
    monkeypatch.setattr(
        jobs.local_asr, "transcribe", lambda *_: pytest.fail("unexpected ASR")
    )
    assert jobs.run_one(store)
    assert not jobs.run_one(store)
    done = progress(api)
    assert done["state"] == "done" and done["total"] == 5 and done["matched"] == 2
    assert done["insufficient_voice"] == 2 and done["uncertain"] == 1
    assert done["revision"] != queued["revision"]
    updated = api.get("/api/day/status?day=2026-02-01").json()
    assert updated["backfill"] == done and not updated["busy"]
    assert updated["revision"] != status["revision"]
    lines = entries(api, 1)
    assert [l["member_id"] for l in lines] == [mid, None, mid, None, None]
    assert lines[1]["speaker"] == "讲话人 2"
    assert api.get("/api/members").json()["members"][0]["valid_samples"] == 2


def test_correct_old_automatic_without_overwriting_manual_sample_or_hidden(api):
    store = api.app.state.store
    ids = clip(api, "old", [data(1)] * 6)
    speakers.analyze(store, "old")
    [deleted] = clip(api, "gone", [data(1)])
    speakers.analyze(store, "gone")
    manual, excluded, hidden, automatic, pending, short = ids
    speakers.correct(store, manual, "亲友")
    speakers.correct(store, excluded, "撤销")
    speakers.correct(store, excluded, "")
    mid, refs = register(api)
    another = create(api, "其他")
    with store.db() as db:
        db.execute("INSERT INTO line_deletions VALUES(?,1)", (hidden,))
        db.execute("INSERT INTO clip_deletions VALUES('gone',1)")
        db.execute("INSERT INTO member_matches VALUES(?,?)", (automatic, another))
        db.execute(
            "UPDATE speaker_features SET voiced_ms=1799 WHERE line_id=?", (short,)
        )
    assert jobs.run_one(store)
    with store.db() as db:
        matches = dict(db.execute("SELECT line_id,member_id FROM member_matches"))
        assert matches == {automatic: mid, pending: mid}
        assert not set(matches) & {*refs, manual, excluded, hidden, deleted}
        assert (
            db.execute(
                "SELECT label FROM speaker_manual WHERE line_id=?", (manual,)
            ).fetchone()[0]
            == "亲友"
        )
    assert progress(api)["total"] == 3 and progress(api)["corrected"] == 1


def test_removal_revokes_old_links_and_never_auto_names_removed_sample(api):
    store = api.app.state.store
    [old] = clip(api, "old", [data(1)], 1)
    speakers.analyze(store, "old")
    mid, refs = register(api)
    assert jobs.run_one(store)
    [new] = clip(api, "extra", [data(0.99, 0.1)])
    assert add(api, mid, new).is_success
    before = progress(api)
    assert api.post(
        f"/api/members/{mid}/samples/{refs[0]}/remove", json={"confirm": True}
    ).is_success
    assert progress(api)["revision"] != before["revision"]
    assert entries(api)[0]["member_id"] is None
    assert jobs.run_one(store)
    assert entries(api)[0]["member_id"] == mid
    with store.db() as db:
        assert dict(db.execute("SELECT line_id,member_id FROM member_matches")) == {
            old: mid
        }
    assert api.post(
        f"/api/members/{mid}/samples/{refs[1]}/remove", json={"confirm": True}
    ).is_success
    assert not jobs.run_one(store) and progress(api)["state"] == "insufficient"
    assert entries(api)[0]["member_id"] is None
    assert add(api, mid, refs[1]).is_success
    assert jobs.run_one(store)
    assert entries(api)[0]["member_id"] == mid


def test_sample_change_while_scoring_discards_stale_results(api, monkeypatch):
    store = api.app.state.store
    clip(api, "old", [data(1)], 1)
    speakers.analyze(store, "old")
    mid, refs = register(api)
    real = members._identify

    def remove_sample(*args):
        assert api.post(
            f"/api/members/{mid}/samples/{refs[0]}/remove", json={"confirm": True}
        ).is_success
        return real(*args)

    monkeypatch.setattr(members, "_identify", remove_sample)
    assert member_backfill.run_batch(store)
    assert progress(api)["state"] == "insufficient"
    assert entries(api)[0]["member_id"] is None


def test_user_correction_during_comparison_wins(api, monkeypatch):
    store = api.app.state.store
    [old] = clip(api, "old", [data(1)], 1)
    speakers.analyze(store, "old")
    register(api)
    real = members._identify

    def correct(*args):
        speakers.correct(store, old, "人工")
        return real(*args)

    monkeypatch.setattr(members, "_identify", correct)
    assert member_backfill.run_batch(store)
    assert entries(api)[0]["speaker_source"] == "manual"
    assert progress(api)["matched"] == 0 and progress(api)["skipped"] == 1


def test_bounded_scan_upgrade_and_restart_yield_to_new_recording(api, monkeypatch):
    store = api.app.state.store
    monkeypatch.setattr(member_backfill, "_BATCH", 2)
    clip(api, "old", [data(1)] * 5, 1)
    speakers.analyze(store, "old")
    mid, _ = register(api)
    # Simulate upgrade from a populated pre-backfill diary.
    with store.db() as db:
        db.execute("DELETE FROM recap_cursor WHERE day='members1'")
        db.execute("INSERT INTO recap_cursor VALUES('2026-02-01','{}')")
    member_backfill.initialize(store)
    assert jobs.run_one(store)
    first = progress(api)
    assert (
        first["state"] == "running" and first["pending"] == 3 and first["matched"] == 2
    )
    restarted = Store(store.root)
    member_backfill.initialize(restarted)
    assert progress(api) == first
    with restarted.db() as db:
        db.execute(
            "INSERT INTO recordings(id,name,start_ms,state,mode,created) VALUES('new','fixture',0,'queued','clean','')"
        )

    def foreground(st, rec):
        assert rec["id"] == "new"
        with st.db() as db:
            db.execute("UPDATE recordings SET state='silent' WHERE id='new'")

    monkeypatch.setattr(jobs, "process_recording", foreground)
    assert jobs.run_one(restarted)
    assert progress(api) == first
    assert jobs.run_one(restarted)
    assert progress(api)["matched"] == 4
    assert jobs.run_one(restarted)
    assert progress(api)["matched"] == 5
    assert all(x["member_id"] == mid for x in entries(api))
    assert not jobs.run_one(restarted)
    final = progress(api)
    member_backfill.initialize(restarted)
    assert progress(api) == final
    with restarted.db() as db:
        assert (
            db.execute(
                "SELECT stamp FROM recap_cursor WHERE day='2026-02-01'"
            ).fetchone()[0]
            == "{}"
        )


def test_valid_samples_check_rejects_unusable_and_overlap(api):
    store = api.app.state.store
    mid, refs = register(api)
    assert api.get("/api/members").json()["members"][0]["valid_samples"] == 2
    with store.db() as db:
        db.execute(
            "UPDATE lines SET start_ms=?,end_ms=? WHERE id=?",
            (FIRST + 100, FIRST + 3200, refs[1]),
        )
    profile = api.get("/api/members").json()["members"][0]
    assert (
        not profile["ready"]
        and profile["valid_samples"] == 1
        and profile["sample_count"] == 2
    )
    assert jobs.run_one(store)
    assert progress(api)["state"] == "insufficient"
    with store.db() as db:
        # An older imported sample row may point at an unusable voice.
        db.execute(
            "INSERT INTO speaker_features VALUES(?, 'mock', 2000, ?, 1)",
            (clip_invalid := add_legacy(db), b"bad"),
        )
        db.execute(
            "INSERT INTO member_samples(line_id,member_id) VALUES(?,?)",
            (clip_invalid, mid),
        )
    assert api.get("/api/members").json()["members"][0]["valid_samples"] == 1


def add_legacy(db):
    return db.execute(
        "INSERT INTO lines(clip,start_ms,end_ms,speaker,text) VALUES('reference',?,?, '未确认','synthetic')",
        (FIRST + 12000, FIRST + 15000),
    ).lastrowid


def test_error_recovery_resumes_last_committed_cursor(api, monkeypatch):
    store = api.app.state.store
    monkeypatch.setattr(member_backfill, "_BATCH", 1)
    clip(api, "old", [data(1)] * 2, 1)
    speakers.analyze(store, "old")
    register(api)
    assert jobs.run_one(store)
    with monkeypatch.context() as patcher:
        patcher.setattr(members, "_identify", Mock(side_effect=ValueError("private")))
        assert not jobs.run_one(store)
        failed = progress(api)
        assert failed["state"] == "error" and failed["scanned"] == 1
    member_backfill.initialize(store)
    assert jobs.run_one(store)
    assert progress(api)["state"] == "done" and progress(api)["matched"] == 2


def test_new_conflicting_samples_revoke_old_automatic_assignment(api):
    store = api.app.state.store
    [old] = clip(api, "before", [data(1)], 1)
    speakers.analyze(store, "before")
    mid, refs = register(api)
    assert jobs.run_one(store)
    assert entries(api)[0]["member_id"] == mid
    other = create(api, "家人乙")
    examples = clip(api, "other", [data(1, 0.01), data(1, -0.01)])
    token = progress(api)["revision"]
    for x in examples:
        assert add(api, other, x).is_success
        assert progress(api)["revision"] != token
        token = progress(api)["revision"]
    assert jobs.run_one(store) and not jobs.run_one(store)
    assert entries(api)[0]["member_id"] is None
    assert progress(api)["total"] == 1 and progress(api)["revoked"] == 1
    assert api.post(f"/api/members/{mid}/delete", json={"confirm": True}).is_success
    assert entries(api)[0]["member_id"] is None
    assert jobs.run_one(store)
    with store.db() as db:
        assert {
            r[0] for r in db.execute("SELECT line_id FROM member_exclusions")
        } == set(refs)
        assert dict(db.execute("SELECT line_id,member_id FROM member_matches")) == {
            old: other
        }


def test_do_not_write_stale_assignment_to_hidden_or_updated_recording(api, monkeypatch):
    s = api.app.state.store
    first, second = clip(api, "old", [data(1), data(1)], 1)
    speakers.analyze(s, "old")
    register(api)
    score = members._identify
    once = [False]

    def changed(*args):
        if not once[0]:
            with s.db() as db:
                db.execute("INSERT INTO line_deletions VALUES(?,0)", (first,))
                db.execute(
                    "UPDATE speaker_features SET signature='replaced' WHERE line_id=?",
                    (second,),
                )
            once[0] = True
        return score(*args)

    monkeypatch.setattr(members, "_identify", changed)
    assert jobs.run_one(s)
    assert progress(api)["matched"] == 0
    with s.db() as db:
        assert not db.execute("SELECT 1 FROM member_matches").fetchone()


def test_postgres_adapter_batch_without_schema_migration(monkeypatch):
    monkeypatch.setattr(speakers, "available", lambda: False)

    class Pg(external_db.Database):
        def raw(self, sql, params=()):
            assert "?" not in sql
            if sql == "SELECT slot FROM diary_layout WHERE slot=1 FOR UPDATE":
                sql = "SELECT 1"
            return self.connection.execute(sql.replace("%s", "?"), params)

    with external_db.schema_model(schema()) as con:
        con.execute(
            "INSERT INTO recordings VALUES('r','fixture',0,'clean','ready','','',NULL,0)"
        )
        con.execute("INSERT INTO clips VALUES('a','r',0,18000,'','audio.wav',1)")
        con.execute("INSERT INTO family_members(id,name) VALUES(1,'fixture')")
        for i in range(6):
            con.execute(
                "INSERT INTO lines VALUES(?,'a',?,?,'未确认','x')",
                (i + 1, i * 3000, i * 3000 + 2800),
            )
            if i == 5:
                continue
            ms, vector = data(1, ms=1800 if i != 4 else 1799)
            con.execute(
                "INSERT INTO speaker_features VALUES(?,'mock',?,?,?)",
                (i + 1, ms, vector, None if i == 2 else 7),
            )
        con.execute("INSERT INTO member_samples(line_id,member_id) VALUES(1,1),(2,1)")
        con.commit()

        class Fixture:
            @contextmanager
            def db(self):
                with con:
                    yield Pg(con, "postgresql")

        s = Fixture()
        monkeypatch.setattr(member_backfill, "_BATCH", 2)
        member_backfill.initialize(s)
        assert member_backfill.run_batch(s)
        member_backfill.initialize(s)
        assert member_backfill.run_batch(s)
        assert not member_backfill.run_batch(s)
        with s.db() as db:
            state = member_backfill.status(db)
            assert state["state"] == "done"
            assert state["total"] == 4 and state["matched"] == 2
            assert (
                state["insufficient_voice"] == 1
                and state["unavailable"] == 1
                and state["skipped"] == 2
            )
            assert dict(db.execute("SELECT line_id,member_id FROM member_matches")) == {
                3: 1,
                4: 1,
            }
            assert db.execute("SELECT COUNT(*) FROM member_samples").fetchone()[0] == 2
            assert (
                db.execute(
                    "SELECT number FROM speaker_features WHERE line_id=4"
                ).fetchone()[0]
                == 7
            )
            assert db.execute("SELECT COUNT(*) FROM speaker_jobs").fetchone()[0] == 0
