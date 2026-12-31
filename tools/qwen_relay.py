"""Private chat and optional speech relay for one Tailscale client."""

import asyncio
import hmac
import ipaddress
import json
import logging
import os
import socket
import ssl
import struct
import time
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import datetime
from http.cookiejar import CookieJar
from urllib.parse import urlsplit

import httpx
import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from python_multipart.multipart import FormParser, parse_options_header
from starlette.requests import ClientDisconnect

LIMIT = 512 * 1024
ASR_LIMIT = 768 * 1024
ASR_MODEL = "stt-qwen3-asr-600m-int8"
ASR_FIELDS = {"model": ASR_MODEL, "language": "zh"}
DIARIZATION_HEADER = "X-Diarization-Config"
# A standalone relay only accepts the exact wire value selected by the caller.
DIARIZATION_CONFIG = (
    '{"window_shift_ratio":0.18,"threshold":0.35,"min_duration_on":0.14,'
    '"min_duration_off":0.12,"num_clusters":-1}'
)
_WAV = struct.Struct("<4sI4s4sIHHIIHH4sI")


class _NoCookies(CookieJar):
    def extract_cookies(self, response, request):
        """Share connections only, never response cookies."""


def _upstream(transport, *, verify=True):
    return httpx.AsyncClient(
        verify=verify,
        trust_env=False,
        follow_redirects=False,
        timeout=httpx.Timeout(85, connect=7),
        transport=transport,
        cookies=_NoCookies(),
        headers={"Cache-Control": "no-store"},
    )


def _audio_file(content_type, body):
    mime, options = parse_options_header(content_type)
    boundary = options.get(b"boundary", b"")
    if mime != b"multipart/form-data" or not 1 <= len(boundary) <= 70:
        raise ValueError
    fields = {}
    audio = None
    complete = False

    def field(part):
        key = part.field_name.decode("ascii")
        if key not in ASR_FIELDS or key in fields:
            raise ValueError
        fields[key] = part.value.decode("ascii")

    def upload(part):
        nonlocal audio
        with part.file_object as data:
            if part.field_name != b"file" or audio is not None:
                raise ValueError
            audio = data.getvalue()

    def done():
        nonlocal complete
        complete = True

    parser = FormParser(
        "multipart/form-data",
        field,
        upload,
        done,
        boundary=boundary,
        config={
            "MAX_MEMORY_FILE_SIZE": float("inf"),  # Never spool audio to disk.
            "MAX_FIELDS": 2,
            "MAX_FIELD_SIZE": 128,
            "UPLOAD_ERROR_ON_BAD_CTE": True,
        },
    )
    # Malformed multipart warnings can include user-supplied header values.
    parser.logger = parser.parser.logger = logging.Logger(
        "multipart", logging.CRITICAL + 1
    )
    try:
        parser.write(body)
        parser.finalize()
    finally:
        # Break the parser's callback cycle so the audio can be released promptly.
        parser.parser.callbacks.clear()
    if not complete or fields != ASR_FIELDS or not audio:
        raise ValueError
    return _pcm_wav(audio)


def _pcm_wav(audio):
    # The diary sends a canonical 44-byte PCM WAV header. Reject extra metadata,
    # truncated samples and inconsistent lengths before forwarding the file.
    size = len(audio) - _WAV.size
    if size <= 0 or size % 2 or size > 18 * 16000 * 2:
        raise ValueError
    header = _WAV.pack(
        b"RIFF", size + 36, b"WAVE", b"fmt ", 16, 1, 1, 16000, 32000, 2, 16, b"data", size
    )
    if not audio.startswith(header):
        raise ValueError
    return audio


def _add_audio(app, origin, service_key, access_key):
    target = urlsplit(origin)
    if (
        target.scheme != "https"
        or target.path.rstrip("/") != "/v1"
        or target.username is not None
        or target.query
        or target.fragment
        or not target.hostname
        or not target.port
        or not service_key
        or len(access_key) < 32
    ):
        raise ValueError("Invalid speech relay settings")
    ipaddress.IPv4Address(target.hostname)
    endpoint = origin.rstrip("/") + "/audio/transcriptions"
    expected = b"Bearer " + access_key.encode("ascii")

    async def authorize(request: Request):
        values = request.headers.getlist("authorization")
        if len(values) != 1 or not hmac.compare_digest(values[0].encode(), expected):
            raise HTTPException(401, "authorization required")

    @app.get("/v1/audio/health", dependencies=[Depends(authorize)])
    async def audio_health():
        return JSONResponse({"ok": True}, headers={"Cache-Control": "no-store"})

    @app.post("/v1/audio/diarization", dependencies=[Depends(authorize)])
    @app.post("/v1/audio/transcriptions", dependencies=[Depends(authorize)])
    async def transcribe(request: Request):
        diarize = request.url.path == "/v1/audio/diarization"
        if diarize:
            if request.headers.getlist("content-type") != ["audio/wav"]:
                return JSONResponse({"error": "expected audio/wav"}, 415)
            config = request.headers.getlist(DIARIZATION_HEADER)
            if config != [DIARIZATION_CONFIG]:
                return JSONResponse({"error": "invalid speaker configuration"}, 400)
        received_at = time.monotonic()
        body = bytearray()
        try:
            # A slow upload may be making steady progress. Limit idle and total
            # transfer time separately, before the inference request starts.
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 150
            async with asyncio.timeout(60) as timer:
                async for chunk in request.stream():
                    timer.reschedule(min(deadline, loop.time() + 60))
                    if len(body) + len(chunk) > ASR_LIMIT:
                        return JSONResponse({"error": "request too large"}, 413)
                    body.extend(chunk)
            if diarize:
                audio = _pcm_wav(bytes(body))
            else:
                audio = _audio_file(request.headers.get("content-type"), bytes(body))
        except (ClientDisconnect, TimeoutError):
            print(datetime.now().isoformat(timespec="seconds"), "upload", 408,
                  round(time.monotonic() - received_at, 2), "s", flush=True)
            return JSONResponse({"error": "incomplete upload"}, 408)
        except (ValueError, TypeError):
            print(datetime.now().isoformat(timespec="seconds"), "upload", 422,
                  round(time.monotonic() - received_at, 2), "s", flush=True)
            return JSONResponse({"error": "invalid diary audio"}, 422)
        del body
        start = time.monotonic()
        status = 502
        try:
            headers = {"Authorization": "Bearer " + service_key}
            if diarize:
                res = await app.state.audio_client.post(
                    origin.rstrip("/") + "/audio/diarization",
                    headers={
                        **headers,
                        "Content-Type": "audio/wav",
                        DIARIZATION_HEADER: config[0],
                    },
                    content=audio,
                )
            else:
                res = await app.state.audio_client.post(
                    endpoint,
                    headers=headers,
                    data=ASR_FIELDS,
                    files={"file": ("clip.wav", audio, "audio/wav")},
                )
            if res.status_code != 200:
                if res.status_code in (429, 503):
                    status = res.status_code
                return JSONResponse({"error": "upstream unavailable"}, status)
            response_headers = {"Cache-Control": "no-store"}
            if diarize:
                echo = res.headers.get_list(DIARIZATION_HEADER)
                if echo != config:
                    raise ValueError
                response_headers[DIARIZATION_HEADER] = echo[0]
                payload = _turns(res.json(), (len(audio) - _WAV.size + 31) // 32)
            else:
                data = res.json()
                if not isinstance(data["text"], str):
                    raise TypeError
                payload = {"text": data["text"]}
            response = JSONResponse(payload, headers=response_headers)
            status = 200
            return response
        except httpx.TimeoutException:
            status = 504
            return JSONResponse({"error": "audio upstream timeout"}, status)
        except (httpx.HTTPError, ValueError, TypeError, KeyError, RecursionError):
            return JSONResponse({"error": "upstream unavailable"}, 502)
        finally:
            print(
                datetime.now().isoformat(timespec="seconds"),
                "diarization" if diarize else "asr",
                status,
                round(time.monotonic() - start, 2),
                "s",
                flush=True,
            )


def _turns(data, duration):
    items = data["segments"]
    if data["duration_ms"] != duration or not isinstance(items, list) or len(items) > 512:
        raise ValueError
    result = []
    for item in items:
        a, b, speaker = item["start_ms"], item["end_ms"], item["speaker"]
        if not all(type(v) is int for v in (a, b, speaker)):
            raise ValueError
        if not (0 <= a < b <= duration and 0 <= speaker <= 512):
            raise ValueError
        if type(item["overlap"]) is not bool:
            raise ValueError
        result.append(dict(start_ms=a, end_ms=b, speaker=speaker, overlap=item["overlap"]))
    return {"duration_ms": duration, "segments": result}


def make_app(
    peer,
    origin,
    model,
    service_key,
    access_key,
    transport=None,
    *,
    asr_origin=None,
    asr_service_key=None,
    asr_access_key=None,
    asr_ca_file=None,
):
    if (
        not model
        or not service_key
        or len(access_key) < 32
        or urlsplit(origin).scheme not in ("http", "https")
        or not urlsplit(origin).netloc
        or urlsplit(origin).query
        or urlsplit(origin).fragment
    ):
        raise ValueError("Invalid relay settings")
    peer = str(ipaddress.IPv4Address(peer))
    endpoint = origin.rstrip("/") + "/chat/completions"
    tls = None

    @asynccontextmanager
    async def lifespan(app):
        # Chat and audio have distinct trust settings and separate connection pools.
        async with AsyncExitStack() as stack:
            app.state.chat_client = await stack.enter_async_context(_upstream(transport))
            if tls is not None:
                app.state.audio_client = await stack.enter_async_context(
                    _upstream(transport, verify=tls)
                )
            yield

    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, lifespan=lifespan)

    @app.middleware("http")
    async def restrict(request: Request, call_next):
        if not request.client or request.client.host != peer:
            return JSONResponse({"error": "private"}, 403)
        if request.url.query:
            return JSONResponse({"error": "unexpected query"}, 400)
        return await call_next(request)

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.post("/v1/chat/completions")
    async def chat(request: Request):
        supplied = request.headers.get("authorization", "")
        if not hmac.compare_digest(supplied.encode(), b"Bearer " + access_key.encode()):
            return JSONResponse({"error": "authorization required"}, 401)
        chunks = bytearray()
        async for buf in request.stream():
            if len(chunks) + len(buf) > LIMIT:
                return JSONResponse({"error": "request too large"}, 413)
            chunks.extend(buf)
        try:
            body = json.loads(chunks)
            if (
                not isinstance(body, dict)
                or body.get("model") != model
                or body.get("response_format") != {"type": "json_object"}
                or set(body) != {"model", "messages", "response_format"}
                or not isinstance(body["messages"], list)
                or len(body["messages"]) != 2
                or not all(
                    isinstance(x, dict)
                    and x.get("role") == role
                    and isinstance(x.get("content"), str)
                    and set(x) == {"role", "content"}
                    for x, role in zip(
                        body["messages"], ("system", "user"), strict=True
                    )
                )
            ):
                raise ValueError
        except (ValueError, KeyError, TypeError, RecursionError):
            return JSONResponse({"error": "expected diary chat request"}, 400)
        if model.lower() == "qwen4":
            # Only the diary's JSON extraction calls receive these parameters.
            body["max_tokens"] = 4096
            body["chat_template_kwargs"] = {"enable_thinking": False}
        start = time.monotonic()
        status = 502
        try:
            res = await app.state.chat_client.post(
                endpoint,
                headers={"Authorization": "Bearer " + service_key},
                json=body,
            )
            if res.status_code != 200:
                status = (
                    res.status_code if res.status_code in (401, 403, 429, 503) else 502
                )
                return JSONResponse({"error": "upstream unavailable"}, status)
            choice = res.json()["choices"][0]
            if choice.get("finish_reason") == "length":
                return JSONResponse({"error": "incomplete upstream result"}, 502)
            content = choice["message"]["content"]
            if not isinstance(content, str) or not isinstance(
                json.loads(content), dict
            ):
                raise TypeError
            status = 200
            return {
                "choices": [
                    {"index": 0, "message": {"role": "assistant", "content": content}}
                ]
            }
        except httpx.TimeoutException:
            status = 504
            return JSONResponse({"error": "chat upstream timeout"}, status)
        except (
            httpx.HTTPError,
            AttributeError,
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            RecursionError,
        ):
            return JSONResponse({"error": "upstream unavailable"}, 502)
        finally:
            print(
                datetime.now().isoformat(timespec="seconds"),
                "chat",
                status,
                round(time.monotonic() - start, 2),
                "s",
                flush=True,
            )

    if asr_origin:
        if not asr_ca_file or not asr_access_key or asr_access_key == access_key:
            raise ValueError("Invalid speech relay settings")
        _add_audio(app, asr_origin, asr_service_key, asr_access_key)
        tls = ssl.create_default_context(cafile=asr_ca_file)
    return app


def main():
    settings = json.loads(os.environ.pop("DIARY_RELAY_CONFIG"))
    app = make_app(
        settings["peer"],
        settings["origin"],
        settings["model"],
        os.environ.pop("DIARY_UPSTREAM"),
        os.environ.pop("DIARY_RELAY_TOKEN"),
        asr_origin=settings.get("asr_origin"),
        asr_service_key=os.environ.pop("DIARY_ASR_UPSTREAM", None),
        asr_access_key=os.environ.pop("DIARY_ASR_ACCESS", None),
        asr_ca_file=os.environ.pop("DIARY_ASR_CA_FILE", None),
    )
    bind = settings["bind"]
    if ipaddress.IPv4Address(bind) not in ipaddress.IPv4Network("100.64.0.0/10"):
        raise ValueError("Tailscale interface required")
    print("Waiting for Tailscale", flush=True)
    # The manager may be started before the private network interface exists.
    while True:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.bind((bind, settings["port"]))
            break
        except OSError as exc:
            if getattr(exc, "winerror", None) == 10048:
                raise SystemExit("Port already in use") from None
            time.sleep(10)
    print("Serving the diary relay on Tailscale", flush=True)
    uvicorn.run(
        app,
        host=bind,
        port=settings["port"],
        log_level="warning",
        access_log=False,
        proxy_headers=False,
        limit_concurrency=64,
    )


if __name__ == "__main__":
    main()
