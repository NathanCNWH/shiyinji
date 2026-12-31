"""Stateless CPU inference for a single PCM WAV, no application data access."""

import asyncio
import json
import os
import struct
import threading
from contextlib import asynccontextmanager
from pathlib import Path

import numpy as np
import sherpa_onnx as so
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.requests import ClientDisconnect

RATE = 16000
HEADER = struct.Struct("<4sI4s4sIHHIIHH4sI")
LIMIT = HEADER.size + RATE * 2 * 18
CONFIG_HEADER = "X-Diarization-Config"
RANGES = {
    "window_shift_ratio": (0.05, 1),
    "threshold": (0.05, 1),
    "min_duration_on": (0, 2),
    "min_duration_off": (0, 2),
}
busy = threading.BoundedSemaphore(1)


def _unique(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError
    return fields


def parse_config(headers):
    values = headers.getlist(CONFIG_HEADER)
    if len(values) != 1:
        raise ValueError
    raw = values[0]
    if not 0 < len(raw) <= 512 or not all("!" <= ch <= "~" for ch in raw):
        raise ValueError
    config = json.loads(raw, object_pairs_hook=_unique)
    if not isinstance(config, dict) or config.keys() != (
        RANGES.keys() | {"num_clusters"}
    ):
        raise ValueError
    for key, (low, high) in RANGES.items():
        value = config[key]
        # Excludes booleans, NaN, infinities and exponent overflow.
        if type(value) not in (int, float) or not low <= value <= high:
            raise ValueError
    count = config["num_clusters"]
    if type(count) is not int or not (count == -1 or 1 <= count <= 8):
        raise ValueError
    return raw, config


def load(config):
    root = Path(os.environ.get("MODEL_ROOT", "/models"))
    settings = so.OfflineSpeakerDiarizationConfig(
        segmentation=so.OfflineSpeakerSegmentationModelConfig(
            pyannote=so.OfflineSpeakerSegmentationPyannoteModelConfig(
                model=str(root / "segmentation.onnx"),
                window_shift_ratio=config["window_shift_ratio"],
            ),
            num_threads=2,
            provider="cpu",
        ),
        embedding=so.SpeakerEmbeddingExtractorConfig(
            model=str(root / "campplus.onnx"), num_threads=2, provider="cpu"
        ),
        clustering=so.FastClusteringConfig(
            num_clusters=config["num_clusters"], threshold=config["threshold"]
        ),
        min_duration_on=config["min_duration_on"],
        min_duration_off=config["min_duration_off"],
    )
    if not settings.validate():
        raise RuntimeError("model configuration")
    return so.OfflineSpeakerDiarization(settings)


@asynccontextmanager
async def lifespan(app):
    # Ensure both weights are usable before reporting healthy. The probe is
    # never a fallback for a missing or malformed request configuration.
    probe = {
        "window_shift_ratio": 0.1,
        "threshold": 0.5,
        "min_duration_on": 0.3,
        "min_duration_off": 0.5,
        "num_clusters": -1,
    }
    app.state.engine = (probe, load(probe))
    try:
        yield
    finally:
        app.state.engine = None


app = FastAPI(lifespan=lifespan, docs_url=None, openapi_url=None, redoc_url=None)


def reply(data, status=200, *, config=None):
    headers = {"Cache-Control": "no-store"}
    if config is not None:
        headers[CONFIG_HEADER] = config
    return JSONResponse(data, status, headers)


@app.get("/health")
async def health():
    return reply(
        {
            "status": "ok",
            "model": "pyannote-segmentation-3.0+campplus",
            "runtime": so.__version__,
            "device": "cpu",
        }
    )


def predict(model, data):
    pcm = np.frombuffer(data, dtype="<i2", offset=HEADER.size)
    duration = (len(pcm) + 15) // 16
    spans = []
    if np.any(pcm):
        turns = model.process(pcm.astype(np.float32) / 32768.0)
        for turn in turns.sort_by_start_time():
            start = max(0, round(turn.start * 1000))
            end = min(duration, round(turn.end * 1000))
            if start < end:
                spans.append(
                    {"start_ms": start, "end_ms": end, "speaker": int(turn.speaker)}
                )
    for s in spans:
        s["overlap"] = any(
            other["speaker"] != s["speaker"]
            and other["start_ms"] < s["end_ms"]
            and other["end_ms"] > s["start_ms"]
            for other in spans
        )
    return {"duration_ms": duration, "segments": spans}


def infer(data, config):
    try:
        # The caller holds the single inference slot. sherpa-onnx 2.0.4
        # set_config only changes clustering; the shift is fixed at load.
        # Bound resident state to one engine, retaining no request data.
        if app.state.engine[0] != config:
            app.state.engine = (config, load(config))
        return predict(app.state.engine[1], data)
    finally:
        busy.release()


@app.post("/v1/audio/diarization")
async def diarize(request: Request):
    if request.url.query or request.headers.getlist("content-type") != ["audio/wav"]:
        return reply({"error": "expected audio/wav"}, 415)
    try:
        raw, config = parse_config(request.headers)
    except (ValueError, RecursionError):
        return reply({"error": "invalid diarization configuration"}, 422)
    length = request.headers.get("content-length", "")
    if not length.isascii() or not length.isdigit() or len(length) > 10:
        return reply({"error": "content length required"}, 411)
    if int(length) > LIMIT:
        return reply({"error": "max 18s"}, 413)
    buf = bytearray()
    try:
        async with asyncio.timeout(20):
            async for part in request.stream():
                if len(buf) + len(part) > LIMIT:
                    return reply({"error": "max 18s"}, 413)
                buf.extend(part)
    except (TimeoutError, ClientDisconnect):
        return reply({"error": "incomplete upload"}, 408)
    n = len(buf) - HEADER.size
    if (
        n <= 0
        or n % 2
        or int(length) != len(buf)
        or buf[: HEADER.size]
        != HEADER.pack(
            b"RIFF",
            n + 36,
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
            n,
        )
    ):
        return reply({"error": "expected mono 16kHz signed 16-bit PCM WAV"}, 422)
    if not busy.acquire(blocking=False):
        return reply({"error": "model busy"}, 429)
    try:
        future = asyncio.get_running_loop().run_in_executor(None, infer, buf, config)
    except RuntimeError:
        busy.release()
        return reply({"error": "model unavailable"}, 503)
    try:
        # An interrupted HTTP request must not cancel the worker that owns
        # and releases the single inference slot.
        result = await asyncio.shield(future)
        return reply(result, config=raw)
    except Exception:  # noqa: BLE001 - keep backend errors out of responses
        return reply({"error": "model failed"}, 503)
