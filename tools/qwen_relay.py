"""Private chat-only relay for one Tailscale client; no stored conversation content."""

import hmac
import ipaddress
import json
import os
import socket
import time
from datetime import datetime
from urllib.parse import urlsplit

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

LIMIT = 512 * 1024


def make_app(peer, origin, model, service_key, access_key, transport=None):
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
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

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
        start = time.monotonic()
        status = 502
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(85, connect=7),
                trust_env=False,
                follow_redirects=False,
                transport=transport,
            ) as client:
                res = await client.post(
                    endpoint,
                    headers={"Authorization": "Bearer " + service_key},
                    json=body,
                )
            if res.status_code != 200:
                status = (
                    res.status_code if res.status_code in (401, 403, 429, 503) else 502
                )
                return JSONResponse({"error": "upstream unavailable"}, status)
            content = res.json()["choices"][0]["message"]["content"]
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
        except (
            httpx.HTTPError,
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

    return app


def main():
    settings = json.loads(os.environ.pop("DIARY_RELAY_CONFIG"))
    app = make_app(
        settings["peer"],
        settings["origin"],
        settings["model"],
        os.environ.pop("DIARY_UPSTREAM"),
        os.environ.pop("DIARY_RELAY_TOKEN"),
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
    print("Serving chat for the diary on Tailscale", flush=True)
    uvicorn.run(
        app,
        host=bind,
        port=settings["port"],
        log_level="warning",
        access_log=False,
        proxy_headers=False,
        limit_concurrency=10,
    )


if __name__ == "__main__":
    main()
