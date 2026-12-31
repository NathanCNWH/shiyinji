"""Playback-only PCM gain and byte ranges. No processed files are persisted."""

import io
import math
import re
import struct
import subprocess
import sys
import threading
import wave
from array import array
from pathlib import Path

from fastapi import HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from .audio import LIMIT_MS, RATE, SAMPLES_PER_MS

# Independently seekable half-second blocks. A short transition at either end
# uses the lower adjacent gain so that adjoining samples have continuous gain.
_BLOCK = RATE // 2
_FADE = RATE // 20
_MAX_GAIN = 32.0
_TARGET = 1600.0  # about -26 dBFS RMS
_HEADROOM = 28500
_WAV = struct.Struct("<4sI4s4sIHHIIHH4sI")
_ENCODERS = threading.BoundedSemaphore(2)

# Only pipe validated PCM to the encoder. No user-supplied paths, metadata,
# sidecar files, network inputs or persistent media cache.
_MP3 = (
    "ffmpeg",
    "-hide_banner",
    "-nostdin",
    "-loglevel",
    "error",
    "-xerror",
    "-threads",
    "1",
    "-filter_threads",
    "1",
    "-protocol_whitelist",
    "pipe",
    "-f",
    "s16le",
    "-ar",
    str(RATE),
    "-ac",
    "1",
    "-i",
    "pipe:0",
    "-map",
    "0:a:0",
    "-map_metadata",
    "-1",
    "-map_chapters",
    "-1",
    "-c:a",
    "libmp3lame",
    "-threads",
    "1",
    "-b:a",
    "32k",
    "-write_xing",
    "0",
    "-id3v2_version",
    "0",
    "-f",
    "mp3",
    "pipe:1",
)


def _range(request, size):
    """Return [start, stop) for a single byte range, including suffix ranges."""
    value = request.headers.get("range", "")
    if not value or "if-range" in request.headers:
        return 0, size, 200
    # A client asking for a multi-range or unknown unit may use the full file.
    if not value.lower().startswith("bytes=") or "," in value:
        return 0, size, 200
    match = re.fullmatch(r"bytes=(\d{0,18})-(\d{0,18})", value.strip(), re.IGNORECASE)
    if match and any(match.groups()):
        left, right = match.groups()
        if left:
            start = int(left)
            stop = min(size, int(right) + 1) if right else size
        else:
            start, stop = max(0, size - int(right)), size
        if start < stop:
            return start, stop, 206
    raise HTTPException(
        416,
        "试听位置超出音频范围。",
        headers={
            "Content-Range": f"bytes */{size}",
            "Accept-Ranges": "bytes",
        },
    )


def _decode(raw):
    samples = array("h", raw)
    if sys.byteorder != "little":
        samples.byteswap()
    return samples


def _gain(samples):
    peak = max(abs(min(samples)), abs(max(samples)))
    if peak == 0 or peak >= _HEADROOM:
        return 1.0
    rms = math.sqrt(sum(v * v for v in samples) / len(samples))
    return min(_MAX_GAIN, _HEADROOM / peak, max(1.0, _TARGET / rms))


def _amplify(samples, gain, previous, following):
    if gain > 1:
        edge = min(_FADE, len(samples) // 2)
        for i, sample in enumerate(samples):
            level = gain
            if i < edge and previous < gain:
                level = previous + (gain - previous) * (i / edge)
            elif i >= len(samples) - edge and following < gain:
                level = following + (gain - following) * ((len(samples) - 1 - i) / edge)
            samples[i] = round(sample * level)
    if sys.byteorder != "little":
        samples.byteswap()
    return samples.tobytes()


def _wav(source):
    return wave.open(
        str(source) if isinstance(source, Path) else io.BytesIO(source), "rb"
    )


def _block(src, index):
    src.setpos(index * _BLOCK)
    samples = _decode(src.readframes(_BLOCK))
    return samples, _gain(samples)


def _stream(source, frames, start, stop):
    """Produce exactly the same samples on a full read and on an arbitrary seek."""
    nbytes = frames * 2
    if start < _WAV.size:
        header = _WAV.pack(
            b"RIFF",
            nbytes + 36,
            b"WAVE",
            b"fmt ",
            16,
            1,
            1,
            RATE,
            RATE * 2,
            2,
            16,
            b"data",
            nbytes,
        )
        yield header[start:stop]
    if stop <= _WAV.size:
        return
    start = max(0, start - _WAV.size)
    stop -= _WAV.size
    first, last = start // (2 * _BLOCK), (stop - 1) // (2 * _BLOCK)
    with _wav(source) as src:
        current, gain = _block(src, first)
        previous = _block(src, first - 1)[1] if first else gain
        for index in range(first, last + 1):
            if (index + 1) * _BLOCK < frames:
                upcoming, following = _block(src, index + 1)
            else:
                upcoming, following = None, gain
            pos = index * _BLOCK * 2
            yield _amplify(current, gain, previous, following)[
                max(0, start - pos) : stop - pos
            ]
            current, previous, gain = upcoming, gain, following


def _encode(source, enhance):
    """Build one bounded, seekable MP3 response, or fall back to WAV."""
    if not _ENCODERS.acquire(timeout=0.35):
        return None
    try:
        with _wav(source) as src:
            n = src.getnframes()
            if (
                src.getparams()[:3] != (1, 2, RATE)
                or not 0 < n <= LIMIT_MS * SAMPLES_PER_MS
            ):
                return None
            pcm = (
                b"".join(_stream(source, n, _WAV.size, _WAV.size + n * 2))
                if enhance
                else src.readframes(n)
            )
            if len(pcm) != n * 2:
                return None
        data = subprocess.run(
            _MP3,
            input=pcm,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=12,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
        if len(data) < 4 or data[0] != 0xFF or data[1] & 0xE0 != 0xE0:
            return None
        return data
    except (OSError, EOFError, wave.Error, ValueError, subprocess.SubprocessError):
        return None
    finally:
        _ENCODERS.release()


def _headers(request, size):
    start, stop, status = _range(request, size)
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(stop - start),
        "Cache-Control": "private, no-store",
    }
    if status == 206:
        headers["Content-Range"] = f"bytes {start}-{stop - 1}/{size}"
    return start, stop, status, headers


def listen(
    request: Request, source: Path | bytes, *, enhance: bool, compact: bool = False
):
    """Apply playback-only transformations, then serve ranges of the chosen representation."""
    if compact:
        data = _encode(source, enhance)
        if data is not None:
            start, stop, status, headers = _headers(request, len(data))
            return Response(
                data[start:stop],
                media_type="audio/mpeg",
                status_code=status,
                headers=headers,
            )
    if enhance:
        try:
            with _wav(source) as src:
                frames = src.getnframes()
                if (
                    src.getparams()[:3] != (1, 2, RATE)
                    or not 0 < frames <= LIMIT_MS * SAMPLES_PER_MS
                ):
                    raise ValueError
                src.setpos(frames - 1)
                if len(src.readframes(1)) != 2:
                    raise EOFError
        except (wave.Error, OSError, EOFError, ValueError):
            raise HTTPException(
                400, "降噪音频不完整或格式不支持，无法增强回听。"
            ) from None
        size = _WAV.size + 2 * frames
    elif isinstance(source, Path):
        from fastapi.responses import FileResponse

        return FileResponse(source, media_type="audio/wav")
    else:
        size = len(source)
    start, stop, status, headers = _headers(request, size)
    if not enhance:
        return Response(
            source[start:stop],
            media_type="audio/wav",
            status_code=status,
            headers=headers,
        )
    return StreamingResponse(
        _stream(source, frames, start, stop),
        media_type="audio/wav",
        status_code=status,
        headers=headers,
    )
