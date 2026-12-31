"""Probe a loopback inference service with in-memory WAVs. Python 3 stdlib."""

import http.client
import io
import json
import sys
import wave
from urllib.parse import urlsplit

CONFIG_HEADER = "X-Diarization-Config"
CONFIG = {
    "window_shift_ratio": 0.18,
    "threshold": 0.35,
    "min_duration_on": 0.14,
    "min_duration_off": 0.12,
    "num_clusters": -1,
}


def compact(fields):
    return json.dumps(fields, separators=(",", ":"))


FIXED = compact(CONFIG)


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

    def request(label, body=None, mime="audio/wav", reject=False, headers=(FIXED,)):
        conn = http.client.HTTPConnection(host.hostname, host.port, timeout=60)
        try:
            if body is None:
                conn.request("GET", "/health")
            else:
                conn.putrequest("POST", "/v1/audio/diarization")
                conn.putheader("Content-Type", mime)
                conn.putheader("Content-Length", str(len(body)))
                for value in headers:
                    conn.putheader(CONFIG_HEADER, value)
                conn.endheaders(body)
            response = conn.getresponse()
            data = response.read()
            code = response.status
            echoed = response.headers.get_all(CONFIG_HEADER, [])
            if reject:
                if code not in (400, 413, 415, 422) or echoed:
                    raise ValueError(f"{label} expected 4xx, got {code}")
            else:
                if code != 200:
                    raise ValueError(f"{label} expected 200, got {code}")
                result = json.loads(data)
                if body is None:
                    if (
                        result.get("status") != "ok"
                        or result.get("device") != "cpu"
                        or not result.get("model")
                        or not result.get("runtime")
                    ):
                        raise ValueError("Health check failed")
                else:
                    if echoed != list(headers):
                        raise ValueError(f"{label} missing or incorrect parameter echo")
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
                            type(seg["speaker"]) is not int
                            or not 0 <= seg["speaker"] <= 512
                            or type(seg["overlap"]) is not bool
                        ):
                            raise ValueError(f"{label} invalid speaker")
                    if label == "silence" and result["segments"]:
                        raise ValueError("Unexpected speech in silence")
            print(f"PASS {label} HTTP {code}", flush=True)
        finally:
            conn.close()

    request("health")
    request("missing config", audio(), reject=True, headers=())
    request("duplicate header", audio(), reject=True, headers=(FIXED, FIXED))
    for name, value in {
        "invalid JSON": "{",
        "wrong root": "[]",
        "empty": "{}",
        "duplicate key": FIXED[:-1] + ',"threshold":0.35}',
        "missing key": compact({k: v for k, v in CONFIG.items() if k != "threshold"}),
        "unknown key": compact({**CONFIG, "num_threads": 3}),
        "non-ASCII": FIXED.replace("threshold", "thrèshold"),
        "extra whitespace": FIXED.replace(":", ": "),
        "oversize": "a" * 513,
        "overflow": FIXED.replace("0.35", "1e400"),
    }.items():
        request(name, audio(), reject=True, headers=(value,))
    for key, bad in {
        "window_shift_ratio": (0, 0.049, 1.01, True, "0.18", None),
        "threshold": (0.04, 1.01, False, float("nan"), float("inf")),
        "min_duration_on": (-0.01, 2.01, []),
        "min_duration_off": (-0.01, 2.01, {}),
        "num_clusters": (-2, 0, 9, True, 2.0, "1"),
    }.items():
        for i, item in enumerate(bad):
            encoded = compact({**CONFIG, key: item})
            request(f"bad {key} {i}", audio(), reject=True, headers=(encoded,))
    request("silence", audio())
    request("pulse", audio(8060, pulse=True))
    request("multi-window", audio(12400, pulse=True))
    request(
        "reordered keys", audio(), headers=(compact(dict(reversed(CONFIG.items()))),)
    )
    request("18s", audio(18000))
    request("invalid", b"bad wav", reject=True)
    request("8kHz", audio(rate=8000), reject=True)
    request("stereo", audio(channels=2), reject=True)
    request("8bit", audio(width=1), reject=True)
    request("over18s", audio(18001), reject=True)
    request("media", audio(), "application/octet-stream", reject=True)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:18083")
