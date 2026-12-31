"""Synthetic PCM with a stub relay. No files from the diary and no live models."""

import math
import random
import struct
import wave
from array import array
from threading import Barrier, Event, Lock
from unittest.mock import Mock

import pytest

from app import local_asr as local
from app import remote_voice
from app.cloud import CloudError


@pytest.fixture(autouse=True)
def send(monkeypatch):
    monkeypatch.setattr(remote_voice, "enabled", lambda: True)
    request = Mock(side_effect=AssertionError("Unexpected upload"))
    monkeypatch.setattr(
        remote_voice, "_settings", lambda: ("http://100.64.0.8:18778", "mock")
    )
    # Sequential canned replies have to match the source order.
    monkeypatch.setenv("DIARY_ASR_CONCURRENCY", "1")
    monkeypatch.setattr(remote_voice, "transcribe", request)
    return request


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


def test_silence_dc_and_stationary_noise_do_not_load_model(tmp_path):
    rng = random.Random(1)
    background = b"".join(
        struct.pack("<h", int((rng.random() - 0.5) * 1000)) for _ in range(48000)
    )
    for frames in (b"", bytes(64000), b"\x07\x00" * 32000, background):
        assert local.transcribe(wav(tmp_path, frames)) == []


def test_unsupported_and_truncated_audio_are_safe_errors(tmp_path):
    path = wav(tmp_path, signal(100), rate=8000)
    with pytest.raises(CloudError, match="16 kHz"):
        local.transcribe(path)
    path = wav(tmp_path, signal(100))
    path.write_bytes(path.read_bytes()[:-2])
    with pytest.raises(CloudError) as caught:
        local.transcribe(path)
    assert path.name not in str(caught.value)


def test_real_pauses_and_source_relative_ms_without_reuse(tmp_path, send, capsys):
    send.side_effect = ["one", "two", "next"]
    a, b = signal(80), signal(255) + b"\x3a\x05"
    data = bytes(720 * 32) + a + bytes(700 * 32) + b
    assert local.transcribe(wav(tmp_path, data)) == [
        {"start_ms": 720, "end_ms": 800, "speaker": "未确认", "text": "one"},
        {"start_ms": 1500, "end_ms": 1756, "speaker": "未确认", "text": "two"},
    ]
    assert local.transcribe(wav(tmp_path, a))[0]["text"] == "next"
    assert [call.args for call in send.call_args_list] == [(a,), (b,), (a,)]
    assert capsys.readouterr() == ("", "")


def test_no_words_skip_window_without_shifting_next_or_caching(tmp_path, send):
    speech = signal(180)
    path = wav(tmp_path, speech + bytes(800 * 32) + speech)
    send.side_effect = ["", "second", "first", "second"]
    (second,) = local.transcribe(path)
    assert (second["start_ms"], second["end_ms"]) == (980, 1160)
    assert local.transcribe(path)[1] == second
    assert send.call_count == 4


def test_partial_result_is_not_returned_or_saved_on_outage(tmp_path, send):
    path = wav(tmp_path, signal(200) + bytes(900 * 32) + signal(250))
    send.side_effect = ["partial", remote_voice.Unavailable(), "first", "second"]
    with pytest.raises(remote_voice.Unavailable):
        local.transcribe(path)
    assert [s["text"] for s in local.transcribe(path)] == ["first", "second"]
    assert send.call_count == 4
    assert list(tmp_path.iterdir()) == [path]


def numbered_windows(tmp_path, monkeypatch, count):
    frames = [bytes([i, 12, i, 244]) * 160 for i in range(count)]
    spans = [(i * 640, (i + 1) * 640) for i in range(count)]
    monkeypatch.setattr(local, "_windows", lambda pcm, floor: spans)
    return wav(tmp_path, b"".join(frames))


@pytest.mark.parametrize("limit", [10, 20])
def test_parallel_window_limit_refill_order_and_pool(tmp_path, monkeypatch, send, limit):
    if limit == 20:
        monkeypatch.delenv("DIARY_ASR_CONCURRENCY")
    else:
        monkeypatch.setenv("DIARY_ASR_CONCURRENCY", str(limit))
    count = limit * 2 + 3
    path = numbered_windows(tmp_path, monkeypatch, count)
    lock = Lock()
    first_wave = Barrier(limit, timeout=5)
    refilled = Event()
    active = peak = 0

    def upload(audio, *, client):
        nonlocal active, peak
        assert not client.is_closed
        i = audio[0]
        with lock:
            active += 1
            peak = max(active, peak)
        if i < limit:
            first_wave.wait()
        if i == 0:
            # A later request must start while this one is still outstanding.
            assert refilled.wait(5)
        if i == limit:
            refilled.set()
        with lock:
            active -= 1
        return str(i) if i != 1 else ""

    send.side_effect = upload
    rows = local.transcribe(path)
    assert peak == limit and active == 0 and send.call_count == count
    assert [(row["start_ms"], row["text"]) for row in rows] == [
        (i * 20, str(i)) for i in range(count) if i != 1
    ]
    (client,) = {call.kwargs["client"] for call in send.call_args_list}
    assert client.is_closed


def test_parallel_outage_stops_new_work_and_drains_before_retry(tmp_path, monkeypatch, send):
    monkeypatch.setenv("DIARY_ASR_CONCURRENCY", "2")
    path = numbered_windows(tmp_path, monkeypatch, 8)
    failed = Event()

    def upload(audio, *, client):
        if not audio[0]:
            failed.set()
            raise remote_voice.Unavailable()
        assert failed.wait(5)
        assert not client.is_closed
        return "partial"

    send.side_effect = upload
    with pytest.raises(remote_voice.Unavailable):
        local.transcribe(path)
    assert send.call_count == 2
    assert send.call_args.kwargs["client"].is_closed
    send.side_effect = lambda audio, *, client: str(audio[0])
    assert [r["text"] for r in local.transcribe(path)] == [str(i) for i in range(8)]


@pytest.mark.parametrize("setting,expected", [("99", 20), ("0", 1), ("bad", 1)])
def test_concurrency_clamped(monkeypatch, setting, expected):
    monkeypatch.setenv("DIARY_ASR_CONCURRENCY", setting)
    assert local._concurrency() == expected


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
        0 < end - start <= 32000 * local.MAX_SECONDS for start, end in windows
    )
    assert b"".join(data[start:end] for start, end in windows) == data


def test_faint_speech_boosts_only_in_memory_and_rejects_fan(tmp_path, send):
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
    send.side_effect = ["quiet"]
    path = wav(tmp_path, faint)
    source = path.read_bytes()
    (row,) = local.transcribe(path)
    assert 1000 <= row["start_ms"] <= 1600 and 2500 <= row["end_ms"] <= 3100
    assert path.read_bytes() == source
    start, end = row["start_ms"] * 32, row["end_ms"] * 32
    sent = send.call_args.args[0]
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
