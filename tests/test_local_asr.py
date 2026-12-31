"""Synthetic PCM and in-memory worker doubles only; no model download or network."""

import io
import math
import random
import struct
import threading
import wave
from array import array
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from app import asr_worker, jobs, main, remote_voice
from app import local_asr as local
from app.cloud import CloudError


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    local.shutdown()
    monkeypatch.delenv("DIARY_VOICE_CONFIG", raising=False)
    monkeypatch.setenv("DIARY_LOCAL_ASR_ROOT", str(tmp_path))
    monkeypatch.setattr(
        httpx.HTTPTransport, "handle_request", lambda *_: pytest.fail("network access")
    )
    monkeypatch.setattr(
        local.subprocess, "Popen", lambda *a, **kw: pytest.fail("unexpected process")
    )
    yield
    local.shutdown()


@pytest.fixture
def installed():
    root = local._root()
    model = root / "models" / asr_worker.MODEL_NAME
    for asset in (
        local._python(root),
        model / "conv_frontend.onnx",
        model / "decoder.int8.onnx",
        model / "encoder.int8.onnx",
        model / "tokenizer/vocab.json",
        model / "tokenizer/merges.txt",
        model / "tokenizer/tokenizer_config.json",
    ):
        asset.parent.mkdir(exist_ok=True, parents=True)
        asset.write_bytes(b"fixture")
    assert local.available()
    return root


class Process:
    def __init__(self, reply):
        self.stdin = io.BytesIO()
        self.stdout = io.BytesIO(reply)
        self.killed = threading.Event()

    def poll(self):
        return 0 if self.killed.is_set() else None

    def kill(self):
        self.killed.set()

    def wait(self, timeout):
        assert self.killed.wait(timeout)


def wav(folder, data, rate=16000):
    path = folder / "private-filename.wav"
    with wave.open(str(path), "wb") as file:
        file.setparams((1, 2, rate, 0, "NONE", ""))
        file.writeframes(data)
    return path


def signal(ms):
    return b"".join(
        struct.pack(
            "<h",
            round(
                (
                    6100 * math.sin(i * 0.085 + math.sin(i * 0.002) * 2.3)
                    + 3900 * math.sin(i * 0.18)
                    + 1750 * math.sin(i * 0.48)
                )
                * (0.55 + 0.4 * math.cos(i * 0.002))
            ),
        )
        for i in range(16 * ms)
    )


def test_missing_assets_are_visible_without_cloud_fallback(tmp_path, installed):
    (installed / "models" / asr_worker.MODEL_NAME / "encoder.int8.onnx").unlink()
    assert not local.available()
    with pytest.raises(CloudError, match="本地千问"):
        local.transcribe(wav(tmp_path, signal(100)))


def test_self_hosted_queue_and_record_views_do_not_require_a_relay(
    tmp_path, installed, monkeypatch
):
    monkeypatch.setenv("DIARY_LAN_HOST", "127.0.0.1")
    monkeypatch.setattr(remote_voice, "ready", lambda: pytest.fail("unexpected relay probe"))
    monkeypatch.setattr(local, "_spawn", lambda _: Process(b'"offline"\n'))
    with TestClient(
        main.application(tmp_path / "diary", worker=False),
        base_url="http://127.0.0.1",
    ) as client:
        store = client.app.state.store
        folder = store.root / "audio" / "fixture"
        folder.mkdir()
        path = wav(folder, signal(250))
        with store.db() as db:
            db.execute(
                """INSERT INTO recordings(id,name,start_ms,mode,state,created)
                   VALUES('fixture','fixture',0,'clean','queued','')"""
            )
            db.execute(
                "INSERT INTO clips VALUES('audio','fixture',0,250,'',?,0)", (path.name,)
            )
        assert jobs.run_one(store, "voice")
        assert client.get("/api/health").json()["voice_route"] == "local"
        for route in ("day", "day/status", "records", "timeline"):
            view = client.get("/api/" + route, params={"day": "1970-01-01"}).json()
            assert view["voice_route"] == view["voice_compute"] == "local"
        assert view["asr"] and [r["text"] for r in view["lines"]] == ["offline"]


def test_explicit_invalid_relay_never_switches_to_an_installed_local_model(
    tmp_path, installed, monkeypatch
):
    monkeypatch.setenv("DIARY_VOICE_CONFIG", str(tmp_path / "absent.json"))
    monkeypatch.setattr(remote_voice, "_retry_at", 0)
    assert local.route() == "relay" and local.status() == "waiting"
    assert not local.configured()
    with pytest.raises(remote_voice.Unavailable):
        local.transcribe(wav(tmp_path, signal(250)))


def test_silence_dc_and_stationary_noise_do_not_load_model(tmp_path, installed):
    rng = random.Random(1)
    background = b"".join(
        struct.pack("<h", int((rng.random() - 0.5) * 1000)) for _ in range(48000)
    )
    for frames in (b"", bytes(64000), b"\x07\x00" * 32000, background):
        assert local.transcribe(wav(tmp_path, frames)) == []


def test_unsupported_and_truncated_audio_are_safe_errors(tmp_path, installed):
    path = wav(tmp_path, signal(100), rate=8000)
    with pytest.raises(CloudError, match="16 kHz"):
        local.transcribe(path)
    path = wav(tmp_path, signal(100))
    path.write_bytes(path.read_bytes()[:-2])
    with pytest.raises(CloudError) as caught:
        local.transcribe(path)
    assert path.name not in str(caught.value)


def test_real_pauses_and_source_relative_ms_with_reuse(
    tmp_path, installed, monkeypatch, capsys
):
    child = Process(b'"one"\n"two"\n"next"\n')
    launch = Mock(return_value=child)
    monkeypatch.setattr(local, "_spawn", launch)
    a, b = signal(80), signal(255) + b"\x3a\x05"
    data = bytes(720 * 32) + a + bytes(700 * 32) + b
    assert local.transcribe(wav(tmp_path, data)) == [
        {"start_ms": 720, "end_ms": 800, "speaker": "未确认", "text": "one"},
        {"start_ms": 1500, "end_ms": 1756, "speaker": "未确认", "text": "two"},
    ]
    assert local.transcribe(wav(tmp_path, a))[0]["text"] == "next"
    launch.assert_called_once_with(installed)
    assert child.stdin.getvalue() == b"".join(
        struct.pack("<I", len(x)) + x for x in (a, b, a)
    )
    local.shutdown()
    assert child.killed.is_set() and child.stdin.closed and child.stdout.closed
    assert capsys.readouterr() == ("", "")


def test_long_windows_follow_quiet_points_without_losing_audio(monkeypatch):
    monkeypatch.setattr(
        local.webrtcvad, "Vad", lambda _: Mock(is_speech=lambda *_: True)
    )
    strong = b"\x00\x10\x00\xf0" * 8
    weak = b"\x10\x00\xf0\xff" * 8
    data = strong * 14200 + weak * 120 + strong * 28000 + b"\x68\x01"
    windows = list(local._windows(data))
    assert 14200 <= windows[0][1] // 32 <= 14320
    assert all(
        0 < end - start <= 32000 * asr_worker.MAX_SECONDS for start, end in windows
    )
    assert b"".join(data[start:end] for start, end in windows) == data


def test_worker_launch_uses_only_local_environment(tmp_path, installed, monkeypatch):
    monkeypatch.setenv("DIARY_ACCESS_KEY", "private")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "private")
    monkeypatch.setenv("HTTPS_PROXY", "private")
    launch = Mock()
    monkeypatch.setattr(local.subprocess, "Popen", launch)
    local._spawn(installed)
    args, kwargs = launch.call_args
    assert args[0][0] == str(local._python(installed))
    assert args[0][-1].endswith("asr_worker.py")
    assert kwargs["cwd"] == installed
    env = kwargs["env"]
    assert not ({"DASHSCOPE_API_KEY", "DIARY_ACCESS_KEY", "HTTPS_PROXY"} & env.keys())
    assert env["HF_HUB_OFFLINE"] == env["TRANSFORMERS_OFFLINE"] == "1"
    assert env["OMP_NUM_THREADS"] == "4"


@pytest.mark.parametrize(
    "reply", [b"", b'{"text":"private"}\n', b"private invalid\n", b'"partial"']
)
def test_bad_response_stops_worker_and_hides_content(
    tmp_path, installed, monkeypatch, reply
):
    child = Process(reply)
    monkeypatch.setattr(local, "_spawn", lambda _: child)
    with pytest.raises(CloudError) as error:
        local.transcribe(wav(tmp_path, signal(150)))
    assert "private" not in str(error.value)
    assert child.killed.is_set()


def test_worker_idle_timer_releases_model(tmp_path, installed, monkeypatch):
    child = Process(b'"ok"\n')
    monkeypatch.setattr(local, "_spawn", lambda _: child)
    monkeypatch.setattr(local, "_IDLE_S", 0.02)
    assert local.transcribe(wav(tmp_path, signal(200)))
    assert child.killed.wait(3)


def test_stalled_worker_times_out_then_next_call_can_recover(
    tmp_path, installed, monkeypatch
):
    bad = Process(b"")
    good = Process(b'"ok"\n')

    def stall(_limit):
        assert bad.killed.wait(3)
        return b""

    bad.stdout.readline = stall
    launch = Mock(side_effect=[bad, good])
    monkeypatch.setattr(local, "_spawn", launch)
    monkeypatch.setattr(local, "_TIMEOUT_S", 0.05)
    path = wav(tmp_path, signal(200))
    with pytest.raises(CloudError):
        local.transcribe(path)
    assert launch.call_count == 1
    assert local.transcribe(path)[0]["text"] == "ok"
    assert launch.call_count == 2


def test_faint_speech_boosts_only_in_memory_and_rejects_fan(
    tmp_path, installed, monkeypatch
):
    rng = random.Random(7)
    samples = memoryview(bytes(1600 * 32) + signal(900) + bytes(3600 * 32)).cast("h")
    # Approximate a steady fan with two harmonics and low broadband noise.
    fan = array(
        "h",
        (
            int(
                6 * math.sin(2 * math.pi * 100 * i / 16000)
                + 1.7 * math.sin(2 * math.pi * 200 * i / 16000)
                + rng.gauss(0, 2.4)
            )
            for i in range(len(samples))
        ),
    )
    assert local.transcribe(wav(tmp_path, fan.tobytes())) == []
    faint = array(
        "h", (round(v / 230) + noise for v, noise in zip(samples, fan, strict=True))
    ).tobytes()
    levels = sorted(
        local._power(memoryview(faint)[n : n + 640].cast("h")) ** 0.5
        for n in range(0, len(faint), 640)
    )
    assert 4 < levels[len(levels) // 2] < 6
    assert 8 < levels[len(levels) * 9 // 10] < 13
    child = Process(b'"quiet"\n')
    monkeypatch.setattr(local, "_spawn", lambda _: child)
    path = wav(tmp_path, faint)
    source = path.read_bytes()
    (row,) = local.transcribe(path)
    assert 1000 <= row["start_ms"] <= 1600 and 2500 <= row["end_ms"] <= 3100
    assert path.read_bytes() == source
    start, end = row["start_ms"] * 32, row["end_ms"] * 32
    sent = child.stdin.getvalue()[4:]
    boosted, _ = local._prepare(faint)
    assert sent == boosted[start:end] and sent != faint[start:end]


def test_gain_is_bounded_by_input_peak_and_leaves_normal_speech_alone():
    assert local._prepare(signal(300)) == (signal(300), 0)
    samples = array("h", [5, -5] * 16000)
    samples[3] = -2200
    boosted, _ = local._prepare(samples.tobytes())
    output = memoryview(boosted).cast("h")
    assert len(output) == len(samples)
    assert 2200 < -min(output) <= 31000
    assert 1 < output[0] // 5 <= 16
