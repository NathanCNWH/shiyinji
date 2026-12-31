"""Import only the first audio stream. All returned times use the source clock."""

from __future__ import annotations

import json
import math
import os
import subprocess
import tempfile
import wave
from collections.abc import Iterable, Iterator
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import BinaryIO

import webrtcvad

RATE = 16_000
SAMPLES_PER_MS = RATE // 1000
FRAME_MS = 20
FRAME_BYTES = FRAME_MS * SAMPLES_PER_MS * 2
MAX_MS = 24 * 3600 * 1000
PRE_MS, POST_MS = 5000, 8000
PREFERRED_MS, LIMIT_MS = 180_000, 300_000

# No playlist, manifest, concat demuxer or network protocol. MOV external
# references are disabled by ffmpeg by default. Only our absolute path is used.
_INPUT_OPTIONS = [
    "-protocol_whitelist",
    "file",
    "-format_whitelist",
    "wav,mp3,mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,ogg,aac,flac,amr,asf",
]
_FFMPEG = [
    "ffmpeg",
    "-nostdin",
    "-v",
    "error",
    "-xerror",
    "-y",
    "-threads",
    "1",
    "-filter_threads",
    "1",
    *_INPUT_OPTIONS,
]
_PCM = [
    "-map",
    "0:a:0",
    "-map_metadata",
    "-1",
    "-map_chapters",
    "-1",
    "-ac",
    "1",
    "-ar",
    str(RATE),
    "-c:a",
    "pcm_s16le",
]


class AudioError(Exception):
    """Safe to display; never forward ffmpeg output or local paths."""


def _source(path: Path) -> str:
    if str(path).startswith(("//", "\\\\")) or not path.is_file():
        raise AudioError("找不到本地录音文件。")
    return str(path.absolute())


def _run(cmd: list[str], timeout: int, stdout=subprocess.PIPE):
    try:
        return subprocess.run(
            cmd,
            check=True,
            stdout=stdout,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except FileNotFoundError as exc:
        raise AudioError("缺少 FFmpeg 或 ffprobe，请检查安装。") from exc
    except subprocess.TimeoutExpired as exc:
        raise AudioError("音频处理超时，请换用较短的录音。") from exc
    except (subprocess.CalledProcessError, OSError) as exc:
        raise AudioError(
            "音频处理失败，请检查录音格式、文件完整性和剩余空间。"
        ) from exc


def duration_ms(path: Path) -> int:
    """Container duration for uploads; cutting uses decoded sample indices."""
    try:
        data = json.loads(
            _run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    *_INPUT_OPTIONS,
                    "-select_streams",
                    "a:0",
                    "-show_entries",
                    "stream=index,duration:format=duration",
                    "-of",
                    "json",
                    _source(path),
                ],
                30,
            )
        )
        stream = data["streams"][0]
        seconds = Decimal(stream.get("duration") or data["format"]["duration"])
        if not seconds.is_finite() or seconds <= 0:
            raise ValueError
        return math.ceil(seconds * 1000)
    except (
        InvalidOperation,
        KeyError,
        IndexError,
        ValueError,
        OverflowError,
        OSError,
    ) as exc:
        raise AudioError("无法读取有效音频时长。") from exc


def _speech(pcm: BinaryIO) -> Iterator[tuple[int, int]]:
    """Detect speech on the original signal. Ignore isolated clicks."""
    vad = webrtcvad.Vad(2)
    start = None
    now = 0
    while frame := pcm.read(FRAME_BYTES):
        if vad.is_speech(frame.ljust(FRAME_BYTES, b"\0"), RATE):
            if start is None:
                start = now
        elif start is not None:
            if now - start >= 120:
                yield start, now
            start = None
        now += FRAME_MS
    if start is not None and now - start >= 120:
        yield start, now


def _ranges(
    runs: Iterable[tuple[int, int]], total_ms: int
) -> Iterator[tuple[int, int]]:
    """Merge overlapping context windows. Prefer pauses for long splits."""
    left = right = last_voice = 0
    for onset, offset in runs:
        start = max(0, onset - PRE_MS)
        if not right or start > right:
            if right:
                yield left, right
            left = start
        elif onset - last_voice >= 400 and onset - left >= PREFERRED_MS:
            split = (last_voice + onset) // 2
            if split - left <= LIMIT_MS:
                yield left, split
                left = split
        last_voice = offset
        right = min(total_ms, offset + POST_MS)
        while right - left > LIMIT_MS:
            split = min(left + LIMIT_MS, right - 15_000)
            yield left, split
            left = split
    if right > left:
        yield left, right


def _save(pcm: BinaryIO, dest: Path, frames: int) -> None:
    with wave.open(str(dest), "wb") as output:
        output.setparams((1, 2, RATE, 0, "NONE", ""))
        while frames:
            buf = pcm.read(min(frames, RATE * 4) * 2)
            if not buf:
                raise AudioError("录音数据提前结束。")
            output.writeframesraw(buf)
            frames -= len(buf) // 2


def _denoise(original: Path, clean: Path, samples: int) -> None:
    # At 16 kHz afftdn delays the waveform by 400 samples (25 ms).
    # Supply trailing silence and remove that delay to keep ASR offsets valid.
    filt = (
        f"apad=pad_len=800,afftdn=nr=7:nf=-48,"
        f"atrim=start_sample=400:end_sample={samples + 400},asetpts=PTS-STARTPTS"
    )
    _run(
        [*_FFMPEG, "-i", _source(original), *_PCM, "-af", filt, str(clean.absolute())],
        180,
    )
    with wave.open(str(clean), "rb") as audio:
        if (
            audio.getparams()[:3] != (1, 2, RATE)
            or audio.getnframes() != samples
            or len(audio.readframes(samples)) != samples * 2
        ):
            raise AudioError("降噪前后时长不一致。")


def process(source: Path, out: Path, *, keep_full: bool = False) -> list[dict]:
    """Decode once to temporary disk storage; keep only the verified clean track."""
    try:
        path = _source(source)
        out.mkdir(parents=True, exist_ok=True)
        result = []
        with tempfile.TemporaryFile(dir=out) as pcm:
            _run(
                [
                    *_FFMPEG,
                    "-i",
                    path,
                    *_PCM,
                    "-t",
                    str(MAX_MS // 1000 + 1),
                    "-f",
                    "s16le",
                    "pipe:1",
                ],
                3600,
                stdout=pcm,
            )
            samples = pcm.seek(0, os.SEEK_END) // 2
            total_ms = math.ceil(samples / SAMPLES_PER_MS)
            if not samples:
                raise AudioError("录音没有可解码的声音数据。")
            if total_ms > MAX_MS:
                raise AudioError("单个录音不能超过 24 小时。")
            pcm.seek(0)
            if keep_full:
                ranges = [
                    (i, min(total_ms, i + LIMIT_MS))
                    for i in range(0, total_ms, LIMIT_MS)
                ]
            else:
                ranges = list(_ranges(_speech(pcm), total_ms))
            for n, (start, end) in enumerate(ranges, 1):
                folder = out / f"{n:06d}"
                folder.mkdir(exist_ok=True)
                clean = folder / "clean.wav"
                first = start * SAMPLES_PER_MS
                length = min(samples, end * SAMPLES_PER_MS) - first
                pcm.seek(first * 2)
                # The inbox remains intact until every output is ready and committed.
                with tempfile.TemporaryDirectory(dir=folder) as scratch:
                    original = Path(scratch) / "input.wav"
                    _save(pcm, original, length)
                    _denoise(original, clean, length)
                result.append(
                    {
                        "start_ms": start,
                        "end_ms": end,
                        "original": "",  # v0.3 files have a non-empty relative path.
                        "clean": clean.relative_to(out).as_posix(),
                    }
                )
        return result
    except (wave.Error, EOFError, OSError) as exc:
        raise AudioError("处理录音失败，请检查可用空间与目录权限。") from exc


def cut(source: Path, target: Path, start_ms: int, end_ms: int) -> None:
    """Extract [start, end) relative to the specified file as 16 kHz mono WAV."""
    if start_ms < 0 or end_ms <= start_ms:
        raise AudioError("片段起止时间无效。")
    try:
        path = _source(source)
        if source.resolve() == target.resolve():
            raise AudioError("输出不能覆盖原声。")
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as temp:
            output = Path(temp) / "clip.wav"
            _run(
                [
                    *_FFMPEG,
                    "-ss",
                    f"{start_ms / 1000:.3f}",
                    "-i",
                    path,
                    "-t",
                    f"{(end_ms - start_ms) / 1000:.3f}",
                    *_PCM,
                    str(output),
                ],
                180,
            )
            with wave.open(str(output), "rb") as audio:
                if not audio.getnframes():
                    raise AudioError("片段超出原声范围。")
            output.replace(target)
    except (wave.Error, EOFError, OSError) as exc:
        raise AudioError("无法导出高光片段。") from exc


def stitch(parts: list[tuple[Path, int, int]], target: Path) -> None:
    """Join verified clean WAV excerpts without silence for unrecorded gaps."""
    if not parts:
        raise AudioError("没有可导出的高光片段。")
    if len(parts) == 1:
        source, start, end = parts[0]
        cut(source, target, start, end)
        return
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as temp:
            output = Path(temp) / "joined.wav"
            with wave.open(str(output), "wb") as out:
                out.setparams((1, 2, RATE, 0, "NONE", ""))
                for path, start, end in parts:
                    if start < 0 or end <= start or path.resolve() == target.resolve():
                        raise ValueError
                    with wave.open(_source(path), "rb") as src:
                        if src.getparams()[:3] != (1, 2, RATE):
                            raise ValueError
                        # Imported clip endpoints round up to the next millisecond.
                        limit = src.getnframes()
                        first, last = start * SAMPLES_PER_MS, end * SAMPLES_PER_MS
                        if first >= limit or last - limit >= SAMPLES_PER_MS:
                            raise ValueError
                        src.setpos(first)
                        count = min(limit, last) - first
                        pcm = src.readframes(count)
                        if len(pcm) != count * 2:
                            raise ValueError
                        out.writeframesraw(pcm)
            output.replace(target)
    except (wave.Error, EOFError, OSError, ValueError) as exc:
        raise AudioError("高光所需的录音格式或时长不完整，已停止拼接。") from exc
