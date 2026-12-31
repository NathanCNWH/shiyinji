"""Stateless CPU inference for a single PCM WAV, no application data access."""

import asyncio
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
busy = threading.BoundedSemaphore(1)


def load():
    root = Path(os.environ.get("MODEL_ROOT", "/models"))
    settings = so.OfflineSpeakerDiarizationConfig(
        segmentation=so.OfflineSpeakerSegmentationModelConfig(
            pyannote=so.OfflineSpeakerSegmentationPyannoteModelConfig(
                model=str(root / "segmentation.onnx")
            ),
            num_threads=2,
            provider="cpu",
        ),
        embedding=so.SpeakerEmbeddingExtractorConfig(
            model=str(root / "campplus.onnx"), num_threads=2, provider="cpu"
        ),
        clustering=so.FastClusteringConfig(num_clusters=-1, threshold=0.5),
        min_duration_on=0.14,
        min_duration_off=0.12,
    )
    if not settings.validate():
        raise RuntimeError("model configuration")
    return so.OfflineSpeakerDiarization(settings)


@asynccontextmanager
async def lifespan(app):
    app.state.model = load()
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, openapi_url=None, redoc_url=None)


def reply(data, status=200):
    return JSONResponse(data, status, {"Cache-Control": "no-store"})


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


def predict(data):
    pcm = np.frombuffer(data, dtype="<i2", offset=HEADER.size)
    duration = (len(pcm) + 15) // 16
    spans = []
    if np.any(pcm):
        turns = app.state.model.process(pcm.astype(np.float32) / 32768.0)
        for turn in turns.sort_by_start_time():
            start = max(0, round(turn.start * 1000))
            end = min(duration, round(turn.end * 1000))
            if start < end:
                spans.append(
                    dict(start_ms=start, end_ms=end, speaker=int(turn.speaker))
                )
    for s in spans:
        s["overlap"] = any(
            other["speaker"] != s["speaker"]
            and other["start_ms"] < s["end_ms"]
            and other["end_ms"] > s["start_ms"]
            for other in spans
        )
    return {"duration_ms": duration, "segments": spans}


def infer(data):
    try:
        return predict(data)
    finally:
        busy.release()


@app.post("/v1/audio/diarization")
async def diarize(request: Request):
    if request.url.query or request.headers.get("content-type") != "audio/wav":
        return reply({"error": "expected audio/wav"}, 415)
    length = request.headers.get("content-length", "")
    if not length.isdigit() or len(length) > 10:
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
        result = await asyncio.get_running_loop().run_in_executor(None, infer, buf)
        return reply(result)
    except Exception:
        return reply({"error": "model failed"}, 503)
