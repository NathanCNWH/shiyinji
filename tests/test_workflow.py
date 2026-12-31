"""HTTP and persistent-job acceptance tests. No personal files, models or network."""

import wave
from datetime import datetime
from io import BytesIO
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app import audio, cloud, jobs, local_asr, main, remote_voice, speakers
from app.store import TZ

ACCESS = "test-only-diary-key"
ASR = {"DASHSCOPE_API_KEY": "mock-speech-key"}
CHAT = {
    "LLM_BASE_URL": "https://chat.example/v1",
    "LLM_MODEL": "mock",
    "LLM_API_KEY": "mock-chat-key",
}
DAY = "2026-02-28"
START = DAY + "T19:35:00"
LINES = [
    {"start_ms": 3000, "end_ms": 3900, "speaker": "说话人 1", "text": "你在画么事呀？"},
    {"start_ms": 4100, "end_ms": 5200, "speaker": "说话人 2", "text": "月亮和我。"},
]


def fake_process(source, folder):
    """Produce deterministic 10 s clean WAVs with nonzero source offsets."""
    data = source.read_bytes()
    if data == b"silent":
        return []
    parts = []
    for i in range(2 if data == b"two" else 1):
        offset = i * 16000 + 500
        part = {"original": "", "start_ms": offset, "end_ms": offset + 10000}
        directory = folder / str(i)
        directory.mkdir(parents=True, exist_ok=True)
        for mode, frame in (("clean", b"\x10\x00"),):
            file = directory / (mode + ".wav")
            with wave.open(str(file), "wb") as stream:
                stream.setparams((1, 2, 16000, 0, "NONE", ""))
                stream.writeframes(frame * 160000)
            part[mode] = file.relative_to(folder).as_posix()
        parts.append(part)
    return parts


def choose(rows, *_):
    return [
        {
            "start_id": rows[0]["id"],
            "end_id": rows[-1]["id"],
            "title": "和月亮画张画",
            "category": "童言",
            "reason": "一次亲子问答",
            "quote": "不可采用的模型引文",
        }
    ]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DIARY_ACCESS_KEY", ACCESS)
    for name in (*ASR, *CHAT, *(k.replace("LLM_", "LLM_FALLBACK_") for k in CHAT)):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(audio, "duration_ms", lambda _: 30000)
    monkeypatch.setattr(audio, "process", Mock(side_effect=fake_process))
    monkeypatch.setattr(remote_voice, "enabled", Mock(return_value=True))
    monkeypatch.setattr(remote_voice, "ready", lambda: True)
    monkeypatch.setattr(remote_voice, "configured", remote_voice.enabled)
    monkeypatch.setattr(local_asr, "available", lambda: False)
    monkeypatch.setattr(local_asr, "transcribe", Mock(return_value=LINES))
    monkeypatch.setattr(cloud, "transcribe", Mock(return_value=LINES))
    monkeypatch.setattr(speakers, "analyze", Mock(return_value=2))
    monkeypatch.setattr(speakers, "available", lambda: True)
    monkeypatch.setattr(cloud, "pick", Mock(side_effect=choose))
    with TestClient(
        main.application(tmp_path, worker=False), headers={"X-Diary": "1"}
    ) as test:
        yield test


@pytest.fixture
def api(client):
    assert client.post("/api/login", json={"key": ACCESS}).status_code == 200
    return client


def configure(api, values):
    result = api.post("/api/config", json=values)
    assert result.status_code == 200, result.text


def upload(api, data=b"one", started=START, mode="clean", name="sample.wav"):
    return api.post(
        "/api/import",
        files={"file": (name, data, "audio/wav")},
        data={"started": started, "mode": mode},
    )


def read(api, day=DAY):
    result = api.get("/api/day", params={"day": day})
    assert result.status_code == 200
    return result.json()


def advance(api):
    assert jobs.run_one(api.app.state.store)


def organize(api, day=DAY):
    assert api.post(f"/api/day/{day}/run").status_code == 200
    advance(api)
    return read(api, day)


def test_private_api_requires_login_and_logout_invalidates_session(client):
    assert client.get("/api/day").status_code == 401
    assert client.get("/api/audio/fake/original").status_code == 401
    assert client.post("/api/login", json={"key": "incorrect"}).status_code == 401
    assert (
        client.post(
            "/api/login", json={"key": ACCESS}, headers={"X-Diary": ""}
        ).status_code
        == 403
    )
    response = client.post("/api/login", json={"key": ACCESS})
    assert "httponly" in response.headers["set-cookie"].lower()
    assert "no-store" in client.get("/api/day").headers["cache-control"]
    assert (
        client.post(
            "/api/config", json={}, headers={"Origin": "https://other.example"}
        ).status_code
        == 403
    )
    assert client.post("/api/logout").status_code == 200
    assert client.get("/api/config").status_code == 401


def test_config_hides_secrets_and_requires_complete_provider(api):
    assert api.post("/api/config", json={"LLM_MODEL": "incomplete"}).status_code == 400
    configure(api, ASR | CHAT)
    result = api.get("/api/config")
    for name in ("DASHSCOPE_API_KEY", "LLM_API_KEY"):
        assert result.json()["values"][name] is True
        assert (ASR | CHAT)[name] not in result.text
    assert (
        api.post(
            "/api/config", json={"LLM_BASE_URL": "https://other.example/v1"}
        ).status_code
        == 400
    )


def test_deduplication_uses_content_start_not_filename(api):
    first = upload(api).json()
    same = upload(api, name="renamed.wav", started=DAY + "T11:35:00Z").json()
    assert same == {**first, "duplicate": True}
    assert not upload(api, started=DAY + "T19:35:01").json()["duplicate"]
    assert upload(api, mode="original").status_code == 400
    assert len(read(api)["recordings"]) == 2
    assert len(list((api.app.state.store.root / "inbox").iterdir())) == 2


def test_invalid_and_empty_upload_leave_no_inbox_file(api):
    assert upload(api, data=b"").status_code == 400
    assert upload(api, started="bad").status_code == 400
    assert upload(api, mode="bad").status_code == 400
    assert not list((api.app.state.store.root / "inbox").iterdir())
    assert read(api)["recordings"] == []


def test_silence_uses_no_cloud(api):
    configure(api, ASR | CHAT)
    upload(api, data=b"silent")
    advance(api)
    state = organize(api)
    assert state["recordings"][0]["state"] == "silent"
    assert state["daily"]["state"] == "empty" and not state["clips"]
    cloud.transcribe.assert_not_called()
    cloud.pick.assert_not_called()


def test_missing_relay_config_still_keeps_playback_no_cloud_fallback(api):
    configure(api, ASR)
    remote_voice.enabled.return_value = False
    rid = upload(api).json()["id"]
    advance(api)
    state = read(api)
    assert state["recordings"][0]["state"] == "waiting"
    cid = state["clips"][0]["id"]
    assert api.get(f"/api/audio/{cid}/original").status_code == 404
    for variant in ("clean",):
        stream = api.get(f"/api/audio/{cid}/{variant}", headers={"range": "bytes=0-3"})
        assert stream.status_code == 206 and stream.content == b"RIFF"
    assert organize(api)["daily"]["state"] == "pending"
    cloud.transcribe.assert_not_called()
    remote_voice.enabled.return_value = True
    assert api.post(f"/api/retry/{rid}").status_code == 200
    assert api.post(f"/api/retry/{rid}").status_code == 409
    advance(api)
    assert local_asr.transcribe.call_args.args[0].name == "clean.wav"
    assert audio.process.call_count == 1
    assert organize(api)["daily"]["state"] == "waiting"
    cloud.pick.assert_not_called()


def test_transcription_error_keeps_first_clip_and_retries_only_remaining_audio(api):
    configure(api, ASR)
    rid = upload(api, data=b"two").json()["id"]
    local_asr.transcribe.side_effect = [
        LINES,
        cloud.CloudError("语音服务暂不可用"),
        LINES,
    ]
    advance(api)
    failed = read(api)
    assert failed["recordings"][0]["state"] == "error"
    assert [part["done"] for part in failed["clips"]] == [1, 0]
    assert len(failed["lines"]) == len(LINES)
    api.post(f"/api/retry/{rid}")
    advance(api)
    final = read(api)
    assert [row["state"] for row in final["recordings"]] == ["ready"]
    assert len(final["lines"]) == 2 * len(LINES)
    assert [
        call.args[0].parent.name for call in local_asr.transcribe.call_args_list
    ] == [
        "0",
        "1",
        "1",
    ]
    assert audio.process.call_count == 1 and not jobs.run_one(api.app.state.store)


def test_export_uses_original_time_and_text_favorite_survives_regeneration(api):
    configure(api, ASR | CHAT)
    upload(api)
    advance(api)
    state = organize(api)
    assert state["daily"]["state"] == "ready"
    assert local_asr.transcribe.call_args.args[0].name == "clean.wav"
    base = int(datetime.fromisoformat(START).replace(tzinfo=TZ).timestamp() * 1000)
    assert [row["start_ms"] - base for row in state["lines"]] == [3500, 4600]
    (highlight,) = state["highlights"]
    assert highlight["quote"] == "\n".join(row["text"] for row in LINES)
    assert (highlight["start_ms"] - base, highlight["end_ms"] - base) == (1000, 8900)
    hid = highlight["id"]
    with wave.open(BytesIO(api.get(f"/api/audio/{hid}/highlight").content)) as clip:
        assert clip.getnframes() == 7900 * 16 and clip.readframes(1) == b"\x10\x00"
    fav = f"/api/highlight/{hid}/favorite"
    assert api.post(fav, json={"favorite": "true"}).status_code == 400
    assert api.post(fav, json={"favorite": True}).status_code == 200
    (rerun,) = organize(api)["highlights"]
    assert rerun["id"] == hid and rerun["favorite"]
    assert len(list(api.app.state.store.root.glob("highlights/*/*.wav"))) == 1
    cloud.pick.side_effect = lambda *_: []
    assert organize(api)["highlights"][0]["favorite"]
    api.post(fav, json={"favorite": False})
    assert not read(api)["highlights"]


def test_invalid_model_id_does_not_replace_existing_highlight(api):
    configure(api, ASR | CHAT)
    upload(api)
    advance(api)
    before = organize(api)["highlights"]
    cloud.pick.side_effect = lambda *args: [dict(choose(*args)[0], end_id=-1)]
    failed = organize(api)
    assert failed["daily"]["state"] == "error" and failed["highlights"] == before
    cloud.pick.side_effect = choose
    assert organize(api)["highlights"] == before


def test_midnight_and_scheduled_run_use_china_time_and_no_duplicate_job(
    api, monkeypatch
):
    configure(api, ASR | CHAT)
    upload(api, started=DAY + "T23:59:56")
    advance(api)
    next_day = "2026-03-01"
    today, tomorrow = read(api), read(api, next_day)
    assert [row["text"] for row in today["lines"]] == [LINES[0]["text"]]
    assert [row["text"] for row in tomorrow["lines"]] == [LINES[1]["text"]]
    # The same audio crosses midnight but speaker sessions are scoped to the selected day.
    for d in (today, tomorrow):
        assert d["clips"][0]["session_id"] == d["lines"][0]["session_id"]
        assert d["clips"][0]["line_count"] == 2
    assert today["clips"][0]["session_id"] != tomorrow["clips"][0]["session_id"]

    def stable(items):
        return [{k: v for k, v in x.items() if k != "session_id"} for x in items]

    assert stable(today["clips"]) == stable(tomorrow["clips"]) and set(
        today["days"]
    ) == {DAY, next_day}
    store = api.app.state.store
    monkeypatch.setattr(jobs, "now", lambda: datetime(2026, 3, 1, 6, 59, 59, tzinfo=TZ))
    jobs.enqueue_due(store)
    assert not jobs.run_one(store)
    monkeypatch.setattr(jobs, "now", lambda: datetime(2026, 3, 1, 7, tzinfo=TZ))
    jobs.enqueue_due(store)
    jobs.enqueue_due(store)
    advance(api)
    assert read(api)["daily"]["state"] == "ready" and not read(api, next_day)["daily"]
    jobs.enqueue_due(store)
    assert not jobs.run_one(store) and cloud.pick.call_count == 1


def test_no_words_on_final_retry_clear_pending_day(api):
    remote_voice.enabled.return_value = False
    rid = upload(api).json()["id"]
    advance(api)
    assert organize(api)["daily"]["state"] == "pending"
    configure(api, ASR | CHAT)
    remote_voice.enabled.return_value = True
    local_asr.transcribe.return_value = []
    assert api.post(f"/api/retry/{rid}").is_success
    advance(api)
    jobs.enqueue_due(api.app.state.store)
    jobs.run_one(api.app.state.store)
    state = read(api)
    assert not state["clips"] and not state["lines"]
    with api.app.state.store.db() as db:
        assert db.execute("SELECT done FROM clips").fetchone()[0]
        assert db.execute("SELECT state FROM recordings").fetchone()[0] == "silent"
    assert upload(api).json()["duplicate"]
    assert state["daily"].get("state") not in {"pending", "partial", "working"}
    cloud.pick.assert_not_called()


def test_restart_requeues_interrupted_work_without_reusing_login(api):
    configure(api, ASR | CHAT)
    store = api.app.state.store
    rid = upload(api).json()["id"]
    with store.db() as db:
        db.execute("UPDATE recordings SET state='working' WHERE id=?", (rid,))
        db.execute("INSERT INTO daily(day,state) VALUES(?, 'working')", (DAY,))
    stale = store.root / "inbox" / "cancelled.part"
    stale.write_bytes(b"partial upload")
    with TestClient(
        main.application(store.root, worker=False), headers={"X-Diary": "1"}
    ) as resumed:
        assert not stale.exists()
        assert resumed.get("/api/day").status_code == 401
        assert resumed.post("/api/login", json={"key": ACCESS}).is_success
        assert read(resumed)["recordings"][0]["state"] == "queued"
        assert read(resumed)["daily"]["state"] == "queued"
        advance(resumed)
        advance(resumed)
        assert read(resumed)["daily"]["state"] == "ready"
        assert local_asr.transcribe.call_count == 1 and cloud.pick.call_count == 1


def test_unexpected_service_error_is_redacted_and_retryable(api, caplog):
    configure(api, ASR | CHAT)
    rid = upload(api).json()["id"]
    local_asr.transcribe.side_effect = RuntimeError("private audio metadata")
    advance(api)
    result = read(api)["recordings"][0]
    assert result["state"] == "error" and result["error"]
    assert "private audio metadata" not in result["error"] + caplog.text
    local_asr.transcribe.side_effect = None
    assert api.post(f"/api/retry/{rid}").is_success
    advance(api)
    assert read(api)["recordings"][0]["state"] == "ready"


def test_late_recording_after_scheduled_recap_refreshes_only_its_day(api, monkeypatch):
    configure(api, ASR | CHAT)
    monkeypatch.setattr(jobs, "now", lambda: datetime(2026, 3, 1, 8, tzinfo=TZ))
    store = api.app.state.store
    upload(api)
    advance(api)
    jobs.enqueue_due(store)
    advance(api)
    assert read(api)["daily"]["state"] == "ready"
    assert cloud.pick.call_count == 1
    cloud.pick.side_effect = lambda rows, *_: choose(rows[-2:])
    upload(api, started=DAY + "T21:00:00")
    advance(api)
    jobs.enqueue_due(store)
    advance(api)
    assert cloud.pick.call_count == 2
    latest = read(api)
    assert len(latest["lines"]) == 4 and len(latest["highlights"]) == 1
    assert latest["highlights"][0]["first_line"] == latest["lines"][2]["id"]
    assert not jobs.run_one(store)


def test_temporarily_unavailable_audio_processing_reuses_original_import(api):
    rid = upload(api).json()["id"]
    source = api.app.state.store.root / "inbox" / rid
    audio.process.side_effect = audio.AudioError("音频处理失败")
    advance(api)
    assert read(api)["recordings"][0]["state"] == "error"
    assert source.read_bytes() == b"one"
    audio.process.side_effect = fake_process
    api.post(f"/api/retry/{rid}")
    advance(api)
    assert not source.exists()
    assert read(api)["recordings"][0]["state"] == "ready"
    cloud.transcribe.assert_not_called()


def test_local_first_review_requires_explicit_confirmation_and_reuses_result(api):
    upload(api)
    advance(api)
    data = read(api)
    (clip,) = data["clips"]
    assert data["asr"] and not data["cloud_asr"]
    assert clip["engine"] == "local" and clip["refine"] == {}
    assert clip["speaker_state"] == "done" and not clip["has_original"]
    cloud.transcribe.assert_not_called()
    route = "/api/refine/clip/" + clip["id"]
    assert api.post(route, json={"confirm": True}).status_code == 409
    configure(api, ASR)
    for bad in ({}, {"confirm": 1}, {"confirm": "yes"}, {"confirm": False}):
        assert api.post(route, json=bad).status_code == 400
    for _ in range(2):
        assert api.post(route, json={"confirm": True}).is_success
    cloud.transcribe.return_value = [dict(LINES[0], text="一份新的精转稿")]
    advance(api)
    assert api.post(route, json={"confirm": True}).is_success
    assert not jobs.run_one(api.app.state.store)
    assert cloud.transcribe.call_count == 1
    assert cloud.transcribe.call_args.args[0].name == "clean.wav"
    result = read(api)
    assert result["lines"] == data["lines"]
    review = result["clips"][0]["refine"]
    assert review["state"] == "done" and review["text"] == "一份新的精转稿"
    assert review["lines"][0]["start_ms"] == clip["start_ms"] + 3000
    assert not result["highlights"]


def test_favorite_review_uses_exact_exported_wav_and_keeps_quote(api):
    configure(api, ASR | CHAT)
    upload(api)
    advance(api)
    state = organize(api)
    (h,) = state["highlights"]
    path = f"/api/refine/highlight/{h['id']}"
    assert not h["has_original"] and h["refine"] == {}
    assert api.post(
        f"/api/highlight/{h['id']}/favorite", json={"favorite": True}
    ).is_success
    sent = []

    def only_export(wav, key):
        sent.append(wav)
        return [
            {"text": "高光复转", "start_ms": 0, "end_ms": 200, "speaker": "说话人 2"}
        ]

    cloud.transcribe.side_effect = only_export
    assert api.post(path, json={"confirm": True}).is_success
    advance(api)
    assert len(sent) == 1
    assert sent[0].read_bytes() == api.get(f"/api/audio/{h['id']}/highlight").content
    assert sent[0].name == h["id"] + ".wav"
    with wave.open(str(sent[0])) as clip:
        assert clip.getnframes() == (h["end_ms"] - h["start_ms"]) * 16
    done = organize(api)
    (updated,) = done["highlights"]
    assert updated["favorite"] and updated["quote"] == h["quote"]
    assert updated["refine"]["lines"] == [
        {"start_ms": h["start_ms"], "end_ms": h["start_ms"] + 200, "text": "高光复转"}
    ]
    assert done["clips"][0]["refine"] == {}
    assert len(sent) == 1


def test_refinement_interruption_never_resubmits_or_discloses_audio(api, caplog):
    configure(api, ASR)
    upload(api)
    advance(api)
    st = api.app.state.store
    cid = read(api)["clips"][0]["id"]
    route = f"/api/refine/clip/{cid}"
    assert api.post(route, json={"confirm": True}).is_success
    with st.db() as db:
        db.execute("UPDATE refinements SET state='working'")
    type(st)(st.root)
    assert not jobs.run_one(st)
    assert read(api)["clips"][0]["refine"]["state"] == "error"
    cloud.transcribe.assert_not_called()
    cloud.transcribe.side_effect = RuntimeError("private details")
    assert api.post(route, json={"confirm": True}).is_success
    advance(api)
    result = read(api)
    assert "private details" not in str(result) + caplog.text
    assert not jobs.run_one(st)
    assert result["clips"][0]["refine"]["state"] == "error"
    assert len(result["lines"]) == 2
    cloud.transcribe.side_effect = None
    api.post(route, json={"confirm": True})
    advance(api)
    assert read(api)["clips"][0]["refine"]["state"] == "done"


def test_speaker_manual_wins_rematch_does_not_retranscribe(api):
    upload(api)
    advance(api)
    data = read(api)
    line = data["lines"][0]
    path = f"/api/line/{line['id']}/speaker"
    assert api.post(path, json={"label": "x" * 17}).status_code == 400
    assert api.post(path, json={"label": "家人甲"}).is_success
    assert api.post(f"/api/speakers/{line['clip']}", json={}).is_success
    advance(api)
    corrected = read(api)["lines"][0]
    assert corrected["speaker"] == "家人甲" and corrected["speaker_manual"]
    assert api.post(path, json={"label": ""}).is_success
    assert read(api)["lines"][0]["speaker"] == line["speaker"]
    assert local_asr.transcribe.call_count == 1
    cloud.transcribe.assert_not_called()


def test_speaker_failure_does_not_discard_transcript_or_leak(api):
    speakers.analyze.side_effect = ValueError("private path")
    upload(api)
    advance(api)
    data = read(api)
    assert data["clips"][0]["speaker_state"] == "error"
    assert len(data["lines"]) == 2 and data["recordings"][0]["state"] == "ready"
    assert "private path" not in str(data)
    cloud.transcribe.assert_not_called()


def test_retired_model_configs_are_inert_and_old_audio_survives(api):
    st = api.app.state.store
    st.save_config({"DOUBAO_SPEECH_API_KEY": "sensitive", "IFLY_APP_ID": "old-id"})
    configure(api, CHAT)
    response = api.get("/api/config").text
    assert (
        "sensitive" not in response
        and "DOUBAO" not in response
        and "IFLY" not in response
    )
    assert "sensitive" in (st.root / "models.json").read_text("utf8")
    upload(api)
    advance(api)
    (c,) = read(api)["clips"]
    with st.db() as db:
        db.execute("DELETE FROM local_transcripts")
        db.execute("UPDATE clips SET original='0/original.wav'")
    raw = st.root / "audio" / c["parent"] / "0" / "original.wav"
    raw.write_bytes(b"historical-only")
    type(st)(st.root)
    old = read(api)["clips"][0]
    assert old["has_original"] and old["engine"] == "qwen"
    assert api.get(f"/api/audio/{c['id']}/original").content == raw.read_bytes()
    assert (
        api.post(
            "/api/compare/" + c["id"], json={"tests": ["ifly:original"]}
        ).status_code
        == 405
    )


def test_legacy_phone_conversation_gets_one_local_pass_on_upgrade(api):
    from app import review as migration

    upload(api)
    advance(api)
    st = api.app.state.store
    data = read(api)
    (clip,) = data["clips"]
    with st.db() as db:
        db.execute("UPDATE clips SET original='first/original.wav'")
        db.execute("DELETE FROM local_transcripts")
        db.execute("DELETE FROM speaker_jobs")
        db.execute(
            "INSERT INTO incoming VALUES(?,?,?,?)",
            (clip["parent"], "simulated", "MIC", "continuous"),
        )
        migration.queue_previous_conversations(db)
        migration.queue_previous_conversations(db)
    assert read(api)["clips"][0]["speaker_state"] == "queued"
    advance(api)
    with st.db() as db:
        migration.queue_previous_conversations(db)
    assert not jobs.run_one(st)
    assert [l["text"] for l in data["lines"]] == [l["text"] for l in read(api)["lines"]]
    cloud.transcribe.assert_not_called()
    cloud.pick.assert_not_called()
    assert local_asr.transcribe.call_count == 1
