"""Offline handset/API checks with separate phone and web sessions.

Uploads are real PCM WAVs processed by FFmpeg. Model inference is mocked.
"""

import wave
from datetime import datetime
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app import cloud, compare, devices, jobs, local_asr, main, remote_voice, speakers
from app.store import Store

DAY = "2026-02-28"
START = int(datetime.fromisoformat(DAY + "T20:01:15+08:00").timestamp()) * 1000 + 123
QWEN = {"DASHSCOPE_API_KEY": "mock-dash-key"}
WORDS = [{"start_ms": 0, "end_ms": 76, "speaker": "说话人 1", "text": "看月亮！"}]
# A burst shorter than the server's normal 120 ms voice gate, with distinct endpoints.
PCM = b"\x0a\x00" + b"\x80\x03\x80\xfc" * 639 + b"\x0b\x00"


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("DIARY_ACCESS_KEY", "test-access-only")
    for k in (
        *QWEN,
        *(
            p + s
            for p in ("LLM_", "LLM_FALLBACK_")
            for s in ("BASE_URL", "MODEL", "API_KEY")
        ),
    ):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(cloud, "transcribe", Mock(return_value=WORDS))
    monkeypatch.setattr(remote_voice, "enabled", lambda: True)
    monkeypatch.setattr(remote_voice, "ready", lambda: True)
    monkeypatch.setattr(remote_voice, "configured", lambda: True)
    monkeypatch.setattr(local_asr, "transcribe", Mock(return_value=WORDS))
    monkeypatch.setattr(speakers, "analyze", Mock(return_value=1))
    with TestClient(
        main.application(tmp_path, worker=False), headers={"X-Diary": "1"}
    ) as web:
        assert web.post("/api/login", json={"key": "test-access-only"}).is_success
        yield web


@pytest.fixture
def phone(api):
    # No login cookie and no second app lifespan.
    client = TestClient(api.app, headers={"X-Diary": "1"})
    try:
        yield client
    finally:
        client.close()


def new_code(api):
    result = api.post("/api/recorders/new")
    assert result.is_success
    code = result.json()["code"]
    assert len(code) == 8 and code.isdigit()
    return code


def pair(api, phone):
    code = new_code(api)
    response = phone.post("/api/device/pair", json={"code": code, "name": "模拟采集器"})
    assert response.is_success and not phone.cookies
    token = response.json()["token"]
    phone.headers["Authorization"] = "Bearer " + token
    return code


def push(phone, start=START, source="MIC", kind="manual"):
    data = BytesIO()
    with wave.open(data, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(PCM)
    return phone.post(
        "/api/device/audio",
        data={"started_ms": start, "source": source, "kind": kind},
        files={"file": ("capture.wav", data.getvalue(), "audio/wav")},
    )


def day(api):
    return api.get("/api/day", params={"day": DAY}).json()


def advance(api):
    assert jobs.run_one(api.app.state.store)


def import_clip(api, phone, start=START, **kwargs):
    sent = push(phone, start, **kwargs)
    assert sent.is_success and sent.json()["accepted"]
    advance(api)
    with api.app.state.store.db() as db:
        row = db.execute(
            "SELECT id FROM clips WHERE parent=?", (sent.json()["id"],)
        ).fetchone()
    assert row is not None
    return "/api/compare/" + row["id"]


def test_pair_once_upload_only_status_and_revocation(api, phone):
    assert push(phone).status_code == 401
    code = pair(api, phone)
    assert phone.post("/api/device/pair", json={"code": code}).status_code == 401
    for path in (
        "/api/day",
        "/api/config",
        "/api/recorders",
        "/api/compare/clip",
        "/api/audio/clip/original",
    ):
        assert phone.get(path).status_code == 401
    for path in (
        "/api/recorders/new",
        "/api/config",
        "/api/compare/clip",
        "/api/import",
    ):
        assert phone.post(path, json={}).status_code == 401
    status = {
        "mode": "VOICE_RECOGNITION",
        "state": "listening",
        "pending": 2,
        "battery": 89,
    }
    assert phone.post("/api/device/status", json=status).is_success
    assert (
        phone.post("/api/device/status", json=status | {"battery": 105}).status_code
        == 400
    )
    listed = api.get("/api/recorders")
    (device,) = listed.json()["devices"]
    assert all(device[k] == value for k, value in status.items())
    paused = {**status, "state": "paused"}
    assert phone.post("/api/device/status", json=paused).is_success
    assert api.get("/api/recorders").json()["devices"][0]["state"]=="paused"
    assert (
        "digest" not in device and phone.headers["authorization"][7:] not in listed.text
    )
    assert push(phone).is_success
    path = "/api/recorders/" + device["id"] + "/revoke"
    assert phone.post(path).status_code == 401
    assert api.post(path).is_success
    assert not api.get("/api/recorders").json()["devices"]
    assert push(phone).status_code == 401
    assert phone.post("/api/device/status", json=status).status_code == 401
    assert len(day(api)["recordings"]) == 1


def test_expired_code_and_restarted_phone(api, phone, monkeypatch):
    clock = SimpleNamespace(time=lambda: 10000)
    monkeypatch.setattr(devices, "time", clock)
    expired = new_code(api)
    clock.time = lambda: 10601
    assert phone.post("/api/device/pair", json={"code": expired}).status_code == 401
    pair(api, phone)
    # Pairing survives a server restart; a pending one-time code does not.
    unused = new_code(api)
    with TestClient(
        main.application(api.app.state.store.root, worker=False), headers=phone.headers
    ) as resumed:
        assert (
            resumed.post("/api/device/pair", json={"code": unused}).status_code == 401
        )
        assert push(resumed).is_success
        assert resumed.get("/api/day").status_code == 401


def test_retries_are_idempotent_and_distinguish_source_kind_device(api, phone):
    pair(api, phone)
    assert push(phone, kind="bad").status_code == 400
    assert push(phone, source="unsupported").status_code == 400
    first = push(phone).json()
    assert first["accepted"] and not first["duplicate"]
    assert push(phone).json() == {**first, "duplicate": True}
    assert not push(phone, kind="continuous").json()["duplicate"]
    assert not push(phone, source="UNPROCESSED").json()["duplicate"]
    pair(api, phone)
    assert not push(phone).json()["duplicate"]
    with api.app.state.store.db() as db:
        rows = db.execute("SELECT * FROM incoming").fetchall()
    assert len(rows) == 4 and len({r["device"] for r in rows}) == 2
    assert len(list((api.app.state.store.root / "inbox").iterdir())) == 4


@pytest.mark.parametrize("kind", ("manual", "continuous"))
def test_device_keeps_clean_track_even_for_80ms_without_another_vad(api, phone, kind):
    pair(api, phone)
    import_clip(api, phone, kind=kind)
    result = day(api)
    (clip,) = result["clips"]
    assert (clip["start_ms"], clip["end_ms"]) == (START, START + 80)
    assert result["recordings"][0]["state"] == "ready"
    assert push(phone, kind=kind).json()["duplicate"]
    assert clip["engine"] == "local" and not clip["has_original"]
    assert api.get(f"/api/audio/{clip['id']}/original").status_code == 404
    response = api.get(f"/api/audio/{clip['id']}/clean")
    with wave.open(BytesIO(response.content), "rb") as wav:
        assert wav.getnframes() == 1280
    assert not list((api.app.state.store.root / "audio").rglob("original.wav"))
    cloud.transcribe.assert_not_called()
    local_asr.transcribe.assert_called_once()


def test_character_error_rate_handles_punctuation_insertions_and_empty_reference():
    assert compare.evaluate("看，月亮！ Ａ　", "看月亮a") == {
        "errors": 0,
        "total": 4,
        "cer": 0.0,
    }
    assert compare.evaluate("看月亮", "看月") == {"errors": 1, "total": 3, "cer": 33.33}
    assert compare.evaluate("看月亮", "看日亮")["errors"] == 1
    assert compare.evaluate("看月亮", "看小月亮")["errors"] == 1
    assert compare.evaluate("看月亮", "")["cer"] == 100
    assert compare.evaluate("？ ", "看月亮") is None


def test_readonly_archive_cannot_resubmit_or_mislabel_local_asr(api, phone):
    pair(api, phone)
    path = import_clip(api, phone)
    cid = path.split("/")[-1]
    assert api.post(path, json={"tests": ["qwen:clean"]}).status_code == 405
    assert api.get(path).json()["items"] == []
    st = api.app.state.store
    with st.db() as db:
        db.execute("INSERT INTO trial_refs VALUES(?,?)", (cid, "旧对照"))
        db.execute(
            "INSERT INTO trials(clip,engine,track,state,transcript) VALUES(?, 'ifly','clean','done','旧对照')",
            (cid,),
        )
        db.execute(
            "INSERT INTO trials(clip,engine,track,state) VALUES(?, 'tencent','original','queued')",
            (cid,),
        )
    Store(st.root)
    view = api.get(path).json()
    assert view["read_only"] and view["truth"] == "旧对照"
    assert {x["state"] for x in view["items"]} == {"done", "error"}
    assert not jobs.run_one(st)
    cloud.transcribe.assert_not_called()
