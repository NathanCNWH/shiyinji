"""Qwen relay outages and local speaker matching against a temporary diary, without any network."""

import wave
from datetime import datetime
from unittest.mock import Mock

import pytest

from app import audio, cloud, jobs, local_asr, members, remote_voice, review, speakers
from app.store import TZ, Store

START = int(datetime(2026, 1, 8, 9, tzinfo=TZ).timestamp() * 1000)
DAY = "2026-01-08"
LINES = [{"text": "测试短句。", "start_ms": 100, "end_ms": 2400, "speaker": "未确认"}]
PRIVATE = "private-reply-not-for-user"


def split(source, folder, **_kwargs):
    count = int(source.read_bytes())
    folder.mkdir(exist_ok=True)
    parts = []
    for n in range(count):
        name = f"{n}.wav"
        with wave.open(str(folder / name), "wb") as out:
            out.setparams((1, 2, 16000, 0, "NONE", ""))
            # Distinct first bytes at normal speech level, so the quiet-clip boost stays off.
            out.writeframes(bytes([n + 1, 12, n + 1, 244]) * 24000)
        parts.append(
            {
                "start_ms": n * 3000,
                "end_ms": n * 3000 + 3000,
                "original": "",
                "clean": name,
            }
        )
    return parts


def features(_python, _model, _path, lines):
    vector = speakers.VECTOR.pack(1, *([0.0] * 191))
    return {lid: (2100, vector) for lid, _, _ in lines}


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("DIARY_ACCESS_KEY", "fixture-access-code")
    monkeypatch.setenv("DIARY_LAN_HOST", "")
    for name in (
        "DASHSCOPE_API_KEY",
        "LLM_MODEL",
        "LLM_API_KEY",
        "LLM_BASE_URL",
        "LLM_FALLBACK_MODEL",
        "LLM_FALLBACK_API_KEY",
        "LLM_FALLBACK_BASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    # Fake local CAMPPlus installation, bounded speech window and relay response.
    fake = tmp_path / "local-worker-fixture"
    fake.write_bytes(b"dummy")
    monkeypatch.setattr(speakers, "_files", lambda: (fake, fake))
    monkeypatch.setattr(
        local_asr, "_windows", lambda pcm, floor: [(100 * 32, 2400 * 32)]
    )
    monkeypatch.setattr(audio, "duration_ms", lambda p: int(p.read_bytes()) * 3000)
    monkeypatch.setattr(audio, "process", Mock(side_effect=split))
    monkeypatch.setattr(remote_voice, "enabled", lambda: True)
    monkeypatch.setattr(remote_voice, "ready", Mock(return_value=True))
    monkeypatch.setattr(
        remote_voice, "_settings", lambda: ("http://100.64.0.8:18778", "mock")
    )
    monkeypatch.setattr(remote_voice, "transcribe", Mock(return_value=LINES[0]["text"]))
    monkeypatch.setattr(speakers, "_extract", Mock(side_effect=features))
    monkeypatch.setattr(cloud, "transcribe", Mock(return_value=LINES))
    monkeypatch.setattr(cloud, "pick", Mock(return_value=[]))
    return Store(tmp_path / "test")


def enqueue(s, rid="record", count=1):
    (s.root / "inbox" / rid).write_text(str(count), encoding="ascii")
    with s.db() as db:
        db.execute(
            """INSERT INTO recordings(id,name,start_ms,mode,state,created)
            VALUES(?, 'fixture', ?, 'clean','queued','')""",
            (rid, START),
        )
    return s.root / "inbox" / rid


def values(s, query):
    with s.db() as db:
        return [r[0] for r in db.execute(query)]


def test_no_health_probes_for_idle_worker_or_daily_only(store):
    assert not jobs.run_one(store)
    with store.db() as db:
        jobs.plan_day(db, DAY)
    assert jobs.run_one(store)
    remote_voice.ready.assert_not_called()


def test_offline_before_processing_keeps_inbox_and_survives_restart(store):
    remote_voice.ready.return_value = False
    source = enqueue(store)
    for _ in range(2):
        assert not jobs.run_one(store)
    assert source.is_file()
    assert values(store, "SELECT state FROM recordings") == ["queued"]
    audio.process.assert_not_called()
    remote_voice.transcribe.assert_not_called()
    cloud.transcribe.assert_not_called()
    restarted = Store(store.root)
    remote_voice.ready.return_value = True
    assert jobs.run_one(restarted)
    assert not source.exists() and not jobs.run_one(restarted)
    assert values(restarted, "SELECT state FROM recordings") == ["ready"]
    assert values(restarted, "SELECT state FROM speaker_jobs") == ["done"]
    assert values(restarted, "SELECT COUNT(*) FROM lines") == [1]
    assert audio.process.call_count == remote_voice.transcribe.call_count == 1
    assert speakers._extract.call_count == 1


def test_mid_asr_disconnect_preserves_committed_clips_and_resumes_next_only(
    store, caplog
):
    source = enqueue(store, count=2)
    remote_voice.transcribe.side_effect = [
        LINES[0]["text"],
        remote_voice.Unavailable(PRIVATE),
        LINES[0]["text"],
    ]
    assert not jobs.run_one(store)
    assert not source.exists()  # durable clean copies are already stored
    assert values(store, "SELECT done FROM clips ORDER BY start_ms") == [1, 0]
    assert values(store, "SELECT state FROM recordings") == ["queued"]
    assert PRIVATE not in values(store, "SELECT error FROM recordings")[0] + caplog.text
    assert (store.root / "audio" / "record" / "1.wav").is_file()
    restarted = Store(store.root)
    assert jobs.run_one(restarted)
    assert not jobs.run_one(restarted)
    assert [c.args[0][0] for c in remote_voice.transcribe.call_args_list] == [1, 2, 2]
    assert values(store, "SELECT COUNT(*) FROM lines") == [2]
    assert audio.process.call_count == 1 and speakers._extract.call_count == 2
    cloud.transcribe.assert_not_called()


def test_interrupted_matching_resumes_without_repeating_asr_or_needing_relay(store):
    enqueue(store)
    assert jobs.run_one(store)
    with store.db() as db:
        db.execute("DELETE FROM speaker_features")
        db.execute("UPDATE speaker_jobs SET state='working'")
    remote_voice.ready.reset_mock()
    remote_voice.ready.return_value = False
    restarted = Store(store.root)
    assert jobs.run_one(restarted)
    assert not jobs.run_one(restarted)
    assert remote_voice.transcribe.call_count == 1
    assert speakers._extract.call_count == 2
    assert values(store, "SELECT state FROM speaker_jobs") == ["done"]
    assert values(store, "SELECT COUNT(*) FROM lines") == [1]
    assert values(store, "SELECT state FROM recordings") == ["ready"]
    assert review.match(store, "record-0")
    assert speakers._extract.call_count == 2
    remote_voice.ready.assert_not_called()
    cloud.transcribe.assert_not_called()


def test_speaker_backlog_does_not_block_confirmed_review_or_highlights(store):
    enqueue(store)
    assert jobs.run_one(store)
    enqueue(store, "next")
    store.save_config(
        {
            "DASHSCOPE_API_KEY": "fixture",
            "LLM_BASE_URL": "https://example.test",
            "LLM_API_KEY": "fixture",
            "LLM_MODEL": "fixture",
        }
    )
    with store.db() as db:
        db.execute("UPDATE speaker_jobs SET state='queued'")
        jobs.plan_day(db, DAY)
        # A user has already explicitly confirmed this expensive operation.
        db.execute(
            "INSERT INTO refinements(kind,target,state) VALUES('clip','record-0','queued')"
        )
    remote_voice.ready.reset_mock()
    remote_voice.ready.return_value = False
    assert jobs.run_one(store)
    assert values(store, "SELECT state FROM refinements") == ["done"]
    assert cloud.transcribe.call_count == 1
    remote_voice.ready.assert_not_called()
    assert jobs.run_one(store)
    assert values(store, "SELECT state FROM speaker_jobs") == ["done"]
    remote_voice.ready.assert_not_called()
    assert jobs.run_one(store)
    assert cloud.pick.call_count == 1
    assert not jobs.run_one(store)
    assert audio.process.call_count == 1
    assert remote_voice.transcribe.call_count == 1
    assert cloud.transcribe.call_count == 1


def test_offline_job_allows_worker_loop_to_sleep(store):
    enqueue(store)
    remote_voice.ready.return_value = False
    stop = Mock()
    stop.is_set.side_effect = [False, True]
    jobs.loop(store, stop)
    stop.wait.assert_called_once_with(0.8)
    assert values(store, "SELECT state FROM recordings") == ["queued"]


def test_bad_audio_or_invalid_window_is_not_retried_automatically(store):
    enqueue(store)
    remote_voice.transcribe.side_effect = cloud.CloudError("录音格式错误")
    assert jobs.run_one(store)
    assert values(store, "SELECT state FROM recordings") == ["error"]
    assert not jobs.run_one(store)
    enqueue(store, "bad-speaker")
    remote_voice.transcribe.side_effect = None
    speakers._extract.side_effect = ValueError(PRIVATE)
    assert jobs.run_one(store)
    assert values(store, "SELECT state FROM speaker_jobs") == ["error"]
    assert not jobs.run_one(store)
    cloud.transcribe.assert_not_called()


def test_enrollment_uses_only_local_features_when_relay_down(store):
    enqueue(store)
    assert jobs.run_one(store)
    remote_voice.ready.reset_mock()
    remote_voice.ready.return_value = False
    with store.db() as db:
        mid = db.execute(
            "INSERT INTO family_members(name) VALUES('测试成员')"
        ).lastrowid
        lid = db.execute("SELECT id FROM lines").fetchone()[0]
        db.execute("DELETE FROM speaker_features")
    members._enroll(store, mid, lid)
    assert values(store, "SELECT line_id FROM member_samples") == [lid]
    assert speakers._extract.call_count == 2
    remote_voice.ready.assert_not_called()
    assert remote_voice.transcribe.call_count == 1
    assert not jobs.run_one(store)


def test_member_samples_and_overrides_survive_reanalysis_after_switch(store):
    enqueue(store)
    assert jobs.run_one(store)
    with store.db() as db:
        mid = db.execute(
            "INSERT INTO family_members(name) VALUES('家人')"
        ).lastrowid
        lid = db.execute("SELECT id FROM lines").fetchone()[0]
        before = db.execute("SELECT signature FROM speaker_features").fetchone()[0]
    members._enroll(store, mid, lid)
    with store.db() as db:
        db.execute("INSERT INTO speaker_manual(line_id,label) VALUES(?,?)", (lid, "家人"))
        db.execute("UPDATE speaker_jobs SET state='queued'")
    remote_voice.ready.reset_mock()
    remote_voice.ready.return_value = False
    assert jobs.run_one(Store(store.root))
    assert values(store, "SELECT signature FROM speaker_features") == [before]
    assert values(store, "SELECT line_id FROM member_samples") == [lid]
    assert values(store, "SELECT label FROM speaker_manual") == ["家人"]
    assert speakers._extract.call_count == 1
    remote_voice.ready.assert_not_called()
