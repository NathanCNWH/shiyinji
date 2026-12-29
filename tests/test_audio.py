"""Offline tests. Only temporary, computer-generated signals are recorded."""

import math
import struct
import subprocess
import wave
from pathlib import Path

import pytest

from app import audio


@pytest.fixture(scope="module")
def sound() -> bytes:
    # One second of modulated test signal, with enough variation for WebRTC VAD.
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
        for i in range(audio.RATE)
    )


def _record(path: Path, samples: bytes) -> Path:
    with wave.open(str(path), "wb") as file:
        file.setparams((1, 2, audio.RATE, 0, "NONE", ""))
        file.writeframes(samples)
    return path


def _read(path: Path) -> bytes:
    with wave.open(str(path), "rb") as stream:
        assert stream.getparams()[:3] == (1, 2, 16000)
        return stream.readframes(stream.getnframes())


def test_context_and_long_splits():
    # Padded windows that touch are one conversation.
    assert list(audio._ranges([(500, 1000), (14000, 15000)], 20000)) == [(0, 20000)]
    assert list(audio._ranges([(5100, 6000), (19100, 19400)], 28000)) == [
        (100, 14000),
        (14100, 27400),
    ]
    # Prefer the available pause for long passages.
    assert list(audio._ranges([(0, 184000), (188000, 216000)], 216000)) == [
        (0, 186000),
        (186000, 216000),
    ]
    assert list(audio._ranges([(0, 720000)], 720000)) == [
        (0, 300000),
        (300000, 600000),
        (600000, 720000),
    ]


def test_silent_recording_and_bad_inputs(tmp_path):
    out = tmp_path / "out"
    assert (
        audio.process(_record(tmp_path / "空 白.wav", bytes(audio.RATE * 4)), out) == []
    )
    assert not list(out.iterdir())
    playlist = tmp_path / "wrong.wav"
    playlist.write_text(
        "ffconcat version 1.0\nfile 'file:other.wav'\n", encoding="ascii"
    )
    for source in (playlist, tmp_path / "absent.wav"):
        for call in (
            lambda source=source: audio.process(source, out),
            lambda source=source: audio.duration_ms(source),
        ):
            with pytest.raises(audio.AudioError) as caught:
                call()
            assert str(tmp_path) not in str(caught.value)


def test_only_clean_clips_remain_and_cleaning_is_aligned(tmp_path, sound):
    # Preserve a final fractional millisecond and spot-check a real VAD split.
    pcm = bytes(audio.RATE * 17) + sound + bytes(audio.RATE * 38) + sound + bytes(48002)
    source = _record(tmp_path / "合成测试.wav", pcm)
    out = tmp_path / "out"
    result = audio.process(source, out)
    assert audio.duration_ms(source) == 31001
    assert len(result) == 2
    assert 3400 <= result[0]["start_ms"] <= 3700
    assert 17400 <= result[0]["end_ms"] <= 17900
    assert 23400 <= result[1]["start_ms"] <= 23700
    assert result[1]["end_ms"] == 31001
    assert _read(source) == pcm
    for item in result:
        assert not item["original"]
        clean = _read(out / item["clean"])
        original = pcm[item["start_ms"] * 32 : item["end_ms"] * 32]
        assert len(clean) == len(original) and clean != original

    assert sorted(p.name for p in out.rglob("*.wav")) == ["clean.wav", "clean.wav"]
    pulse = bytes(2000) + struct.pack("<h", 32000) + bytes(32008)
    audio._denoise(
        _record(tmp_path / "impulse.wav", pulse),
        tmp_path / "clean.wav",
        len(pulse) // 2,
    )
    cleaned = _read(tmp_path / "clean.wav")
    samples = struct.unpack(f"<{len(cleaned) // 2}h", cleaned)
    assert samples.index(max(samples)) == 1000


def test_short_utterance_and_highlight_boundaries(tmp_path, sound):
    pcm = sound[:6400]
    source = _record(tmp_path / "short.wav", pcm)
    records = audio.process(source, tmp_path / "clips")
    assert len(records) == 1
    assert (records[0]["start_ms"], records[0]["end_ms"]) == (0, 200)
    target = tmp_path / "highlights" / "cut.wav"
    audio.cut(source, target, 26, 129)
    assert _read(target) == pcm[26 * 32 : 129 * 32]
    audio.cut(source, target, 120, 400)
    assert _read(target) == pcm[120 * 32 :]
    for start, end in ((-1, 55), (15, 15), (330, 440)):
        with pytest.raises(audio.AudioError):
            audio.cut(source, target, start, end)
    with pytest.raises(audio.AudioError):
        audio.cut(source, source, 50, 190)
    assert _read(target) == pcm[120 * 32 :]
    assert _read(source) == pcm


def test_phone_m4a_import(tmp_path, sound):
    wav = _record(tmp_path / "input.wav", sound)
    m4a = tmp_path / "phone.m4a"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(wav),
            "-ar",
            "44100",
            "-ac",
            "2",
            "-c:a",
            "aac",
            str(m4a),
        ],
        check=True,
    )
    clips = audio.process(m4a, tmp_path / "out")
    assert len(clips) == 1
    assert 950 <= audio.duration_ms(m4a) <= 1050
    assert 950 <= clips[0]["end_ms"] <= 1050


def test_exact_duration_and_decoded_size_limit(tmp_path, monkeypatch):
    path = _record(tmp_path / "limits.wav", bytes(2007 * 32))
    assert audio.duration_ms(path) == 2007
    monkeypatch.setattr(audio, "MAX_MS", 2000)
    out = tmp_path / "out"
    with pytest.raises(audio.AudioError, match="24"):
        audio.process(path, out)
    assert not list(out.iterdir())
