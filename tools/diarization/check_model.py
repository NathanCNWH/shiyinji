"""Probe a loopback inference service with in-memory WAVs. Python 3 stdlib."""

import http.client
import io
import json
import sys
import wave
from urllib.parse import urlsplit


def audio(ms=1000, rate=16000, channels=1, width=2, pulse=False):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setparams((channels, width, rate, 0, "NONE", ""))
        frame = b"\0" * (channels * width)
        if pulse:
            frame = b"\x00\x08" * 20 + b"\x00\xf8" * 20
        out.writeframes(frame * (rate * ms // 1000 // (40 if pulse else 1)))
    return buf.getvalue()


def main(url):
    host = urlsplit(url)
    if host.scheme != "http" or host.hostname not in ("127.0.0.1", "::1", "localhost"):
        raise SystemExit("Expected a loopback HTTP URL")

    def request(label, body=None, mime="audio/wav", reject=False):
        conn = http.client.HTTPConnection(host.hostname, host.port, timeout=60)
        try:
            if body is None:
                conn.request("GET", "/health")
            else:
                conn.request(
                    "POST", "/v1/audio/diarization", body, {"Content-Type": mime}
                )
            response = conn.getresponse()
            data = response.read()
            code = response.status
            if reject:
                if not 400 <= code < 500:
                    raise ValueError(f"{label} expected 4xx, got {code}")
            else:
                if code != 200:
                    raise ValueError(f"{label} expected 200, got {code}")
                result = json.loads(data)
                if body is None:
                    if result.get("status") != "ok":
                        raise ValueError("Health check failed")
                else:
                    if (
                        "no-store"
                        not in response.getheader("Cache-Control", "").lower()
                    ):
                        raise ValueError(f"{label} missing no-store")
                    duration = (len(body) - 44) // 32
                    if result["duration_ms"] != duration or not isinstance(
                        result["segments"], list
                    ):
                        raise ValueError(f"{label} invalid duration or segments")
                    for seg in result["segments"]:
                        if not 0 <= seg["start_ms"] < seg["end_ms"] <= duration:
                            raise ValueError(f"{label} invalid interval")
                        if (
                            type(seg["speaker"]) not in (int, str)
                            or seg["speaker"] == ""
                        ):
                            raise ValueError(f"{label} invalid speaker")
                    if label == "silence" and result["segments"]:
                        raise ValueError("Unexpected speech in silence")
            print(f"PASS {label} HTTP {code}", flush=True)
        finally:
            conn.close()

    request("health")
    request("silence", audio())
    request("pulse", audio(8060, pulse=True))
    request("18s", audio(18000))
    request("invalid", b"bad wav", reject=True)
    request("8kHz", audio(rate=8000), reject=True)
    request("stereo", audio(channels=2), reject=True)
    request("8bit", audio(width=1), reject=True)
    request("over18s", audio(18001), reject=True)
    request("media", audio(), "application/octet-stream", reject=True)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:18083")
