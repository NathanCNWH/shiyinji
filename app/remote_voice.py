"""Private Tailscale hop to the authenticated Qwen relay. No local ASR fallback."""

import io
import ipaddress
import json
import os
import re
import time
import wave
from contextlib import nullcontext
from http.cookiejar import CookieJar
from pathlib import Path

import httpx

from .cloud import CloudError

RATE = 16_000
MAX_SECONDS = 18
MODEL = "stt-qwen3-asr-600m-int8"
DIARIZATION_HEADER = "X-Diarization-Config"
DIARIZATION_CONFIG = (
    '{"window_shift_ratio":0.18,"threshold":0.35,"min_duration_on":0.14,'
    '"min_duration_off":0.12,"num_clusters":-1}'
)
MAX_REPLY = 128 * 1024
_RETRY_SECONDS = 20
_retry_at = 0.0


class Unavailable(RuntimeError):
    """The relay cannot accept this job now. Leave it in the durable queue."""


class _NoCookies(CookieJar):
    def extract_cookies(self, response, request):
        """Share connections only, never response cookies."""


def enabled():
    # If configured, even a missing file must block the job until it is repaired.
    return "DIARY_VOICE_CONFIG" in os.environ


def _settings():
    data = json.loads(Path(os.environ["DIARY_VOICE_CONFIG"]).read_bytes())
    if not isinstance(data, dict) or not isinstance(data.get("host"), str):
        raise ValueError
    address = ipaddress.IPv4Address(data["host"])
    if address not in ipaddress.IPv4Network("100.64.0.0/10"):
        raise ValueError
    # Never send a bearer token or audio to the retired voice worker (18779).
    port = os.environ.get("DIARY_ASR_PORT")
    if port is not None:
        if port != "18778":
            raise ValueError
    elif type(data.get("port")) is not int or data["port"] != 18778:
        raise ValueError
    key = data["token"]
    if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{43,128}", key):
        raise ValueError
    return f"http://{address}:18778", key


def configured():
    try:
        _settings()
        return True
    except (OSError, KeyError, TypeError, ValueError, RecursionError):
        return False


def status():
    """Report local configuration and outage state without polling on page views."""
    return "relay" if not _retry_at and configured() else "waiting"


def _failed():
    global _retry_at
    _retry_at = time.monotonic() + _RETRY_SECONDS
    return Unavailable("语音转发暂不可用，已保留任务，恢复后自动继续。")


def relay_client(*, health=False):
    """Use one thread-safe connection pool and one validated target per clip."""
    try:
        base, key = _settings()
        return httpx.Client(
            base_url=base,
            trust_env=False,
            follow_redirects=False,
            cookies=_NoCookies(),
            timeout=httpx.Timeout(8 if health else 180, connect=3, write=65),
            headers={
                "Authorization": "Bearer " + key,
                "Accept-Encoding": "identity",
                "Cache-Control": "no-store",
            },
        )
    except (OSError, ValueError, KeyError, TypeError, RecursionError, httpx.HTTPError):
        raise _failed() from None


class _UploadInterrupted(Exception):
    """No full request body reached the relay."""


def _send(wav=None, client=None):
    # Retry only the interrupted window, never redo the entire clip on a 408.
    for attempt in range(2):
        try:
            return _exchange(wav, client)
        except (_UploadInterrupted, httpx.WriteTimeout, httpx.WriteError):
            if wav is None:
                raise _failed() from None
            if attempt:
                raise CloudError(
                    "上传语音窗口两次未完成，已保留录音，请检查连接后重新处理。"
                ) from None
            time.sleep(0.5)


def _exchange(wav, client):
    try:
        pool = (
            nullcontext(client)
            if client is not None
            else relay_client(health=wav is None)
        )
        with pool as conn:
            if wav is None:
                request = conn.stream("GET", "/v1/audio/health")
            else:
                request = conn.stream(
                    "POST",
                    "/v1/audio/transcriptions",
                    data={"model": MODEL, "language": "zh"},
                    files={"file": ("speech.wav", wav, "audio/wav")},
                )
            with request as response:
                if wav is not None and response.status_code == 408:
                    raise _UploadInterrupted()
                if wav is not None and response.status_code == 504:
                    raise CloudError("语音模型响应超时，已保留录音，请稍后重新处理。")
                if wav is not None and response.status_code in (400, 413, 415, 422):
                    raise CloudError("音频片段格式或长度不受支持，请检查降噪音频。")
                if response.status_code != 200:
                    raise _failed()
                result = bytearray()
                for chunk in response.iter_bytes():
                    if len(result) + len(chunk) > MAX_REPLY:
                        raise ValueError
                    result.extend(chunk)
                return json.loads(result)
    except (httpx.WriteTimeout, httpx.WriteError):
        raise
    except (OSError, ValueError, KeyError, TypeError, RecursionError, httpx.HTTPError):
        raise _failed() from None


def ready():
    """Probe afresh for each queued recording, with backoff only after an outage."""
    global _retry_at
    if time.monotonic() < _retry_at:
        return False
    try:
        reply = _send()
        if not isinstance(reply, dict) or reply.get("ok") is not True:
            raise _failed()
    except Unavailable:
        return False
    _retry_at = 0.0
    return True


def _wav_bytes(pcm):
    if not pcm or len(pcm) > MAX_SECONDS * RATE * 2 or len(pcm) % 2:
        raise CloudError("不支持的语音窗口长度。")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setparams((1, 2, RATE, 0, "NONE", ""))
        wav.writeframes(pcm)
    return buf.getvalue()


def diarize(pcm, *, client):
    """Optional model call, independent of ASR readiness and backoff."""
    duration = (len(pcm) + 31) // 32
    with client.stream(
        "POST",
        "/v1/audio/diarization",
        content=_wav_bytes(pcm),
        headers={"Content-Type": "audio/wav", DIARIZATION_HEADER: DIARIZATION_CONFIG},
        timeout=httpx.Timeout(7, connect=3),
    ) as response:
        response.raise_for_status()
        if response.headers.get_list(DIARIZATION_HEADER) != [DIARIZATION_CONFIG]:
            raise ValueError("speaker configuration was not confirmed")
        payload = bytearray()
        for chunk in response.iter_bytes():
            if len(payload) + len(chunk) > MAX_REPLY:
                raise ValueError("invalid speaker response")
            payload.extend(chunk)
    data = json.loads(payload)
    items = data["segments"]
    if (
        type(data["duration_ms"]) is not int
        or data["duration_ms"] != duration
        or not isinstance(items, list)
        or len(items) > 512
    ):
        raise ValueError("invalid speaker response")
    result = []
    for item in items:
        a, b = item["start_ms"], item["end_ms"]
        tag, overlap = item["speaker"], item["overlap"]
        if (
            not all(type(x) is int for x in (a, b, tag))
            or type(overlap) is not bool
            or not 0 <= a < b <= duration
            or not 0 <= tag <= 512
            or (result and a < result[-1][0])
        ):
            raise ValueError("invalid speaker interval")
        result.append((a, b, tag, overlap))
    return result


def transcribe(pcm, *, client=None):
    reply = _send(_wav_bytes(pcm), client)
    text = reply.get("text") if isinstance(reply, dict) else None
    if not isinstance(text, str) or len(text) > 16384:
        raise _failed()
    return text.strip()
