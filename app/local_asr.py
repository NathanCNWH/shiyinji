"""Offline Qwen3-ASR by default, with an opt-in private relay. Offsets always refer to real source PCM."""

import atexit
import json
import os
import struct
import subprocess
import threading
import wave
from array import array
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import suppress
from pathlib import Path

import webrtcvad

from . import remote_voice
from .asr_worker import MAX_SECONDS, MODEL_NAME, RATE
from .cloud import CloudError

_FRAME_MS = 20
_BYTES_PER_MS = RATE * 2 // 1000
_FRAME_BYTES = _BYTES_PER_MS * _FRAME_MS
_LIMIT = MAX_SECONDS * 1000 // _FRAME_MS
_IDLE_S = 180
_TIMEOUT_S = 120
_SCRIPT = Path(__file__).with_name("asr_worker.py").resolve()
_MISSING = "本地千问模型或独立 Python 环境不可用，请检查本机模型目录。"
_FAILED = "本地千问进程未完成转写，请检查模型、依赖及可用内存后重试。"


def _root():
    default = _SCRIPT.parent.parent / "private" / "local-asr"
    base = os.getenv("DIARY_LOCAL_ASR_ROOT", "").strip() or default
    return Path(base).absolute() / "qwen"


def _python(root):
    return root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def available() -> bool:
    """Lightweight installation check; does not load a model on page refresh."""
    try:
        root = _root()
        if str(root).startswith(("\\\\", "//")):
            return False
        model = root / "models" / MODEL_NAME
        required = (
            _SCRIPT,
            _python(root),
            model / "conv_frontend.onnx",
            model / "encoder.int8.onnx",
            model / "decoder.int8.onnx",
            model / "tokenizer/vocab.json",
            model / "tokenizer/merges.txt",
            model / "tokenizer/tokenizer_config.json",
        )
        return all(p.is_file() and p.stat().st_size > 0 for p in required)
    except (OSError, ValueError):
        return False


def _power(samples):
    # Frame variance rejects DC offset, including directly adjacent silent frames.
    return (
        sum(x * x for x in samples) / len(samples) - (sum(samples) / len(samples)) ** 2
    )


def _prepare(pcm: bytes):
    """Gain for a quiet clip only, never changing the saved WAV or sample positions."""
    if not pcm:
        return pcm, 0
    # Sample one frame per 100 ms. A single bump should not set the typical level.
    levels = sorted(
        _power(memoryview(pcm)[n : n + _FRAME_BYTES].cast("h"))
        for n in range(0, len(pcm), 5 * _FRAME_BYTES)
    )
    typical = levels[len(levels) * 9 // 10] ** 0.5
    if typical >= 96:
        return pcm, 0
    samples = memoryview(pcm).cast("h")
    peak = max(max(samples), -min(samples))
    if not peak:
        return pcm, 0
    gain = min(16, 31000 // peak, int(192 / max(1, typical)))
    if gain < 2:
        return pcm, 0
    # A low fan or steady hiss may trigger WebRTC after gain. Require several
    # speech frames ~8 dB above the lower quartile of the original room sound.
    floor = max(7**2, 6.25 * levels[len(levels) // 4]) * gain**2
    return array("h", (v * gain for v in samples)).tobytes(), floor


def _windows(pcm: bytes, floor=None):
    """Detect real pauses, keep short answers, then pad without repeating audio."""
    if floor is None:
        pcm, floor = _prepare(pcm)
    vad = webrtcvad.Vad(1)
    energy = []
    runs = []
    for i, start in enumerate(range(0, len(pcm), _FRAME_BYTES)):
        frame = pcm[start : start + _FRAME_BYTES].ljust(_FRAME_BYTES, b"\0")
        power = _power(memoryview(frame).cast("h"))
        energy.append(power)
        if not vad.is_speech(frame, RATE) or power < 25:
            continue
        if not runs or (i - runs[-1][1]) * _FRAME_MS >= 320:
            runs.append([i, i + 1, 1, int(power >= floor)])
        else:
            runs[-1][1] = i + 1
            runs[-1][2] += 1
            runs[-1][3] += int(power >= floor)

    spans = []
    for a, b, hits, strong in runs:
        # VAD can trigger for ~100 ms at the onset of sustained background
        # noise. For very short bursts require a peak above the nearby floor.
        if hits < 3 or (floor and strong < 4):
            continue
        if hits < 12:
            surrounding = energy[max(0, a - 12) : a] + energy[b : b + 12]
            nearby = (
                sorted(surrounding)[len(surrounding) // 2]
                if len(surrounding) >= 6
                else 0
            )
            if max(energy[a:b]) < max(24**2, 2 * nearby):
                continue
        spans.append((a, b))
    for j, (begin, end) in enumerate(spans):
        prev = spans[j - 1][1] if j else -begin
        following = spans[j + 1][0] if j + 1 < len(spans) else 2 * len(energy) - end
        left = max(begin - 12, (begin + prev) // 2)
        right = min(end + 12, (end + following) // 2)
        # Do not feed digitally blank audio from the neighbouring pause.
        while left < begin and not energy[left]:
            left += 1
        while right > end and not energy[right - 1]:
            right -= 1
        while right - left > _LIMIT:
            # Long uninterrupted passages: favour the quietest ~100 ms and
            # reserve a usable tail. No synthetic overlap or repeated words.
            region = range(left + _LIMIT * 2 // 3, min(left + _LIMIT, right - 75))
            split = min(region, key=lambda i: sum(energy[i - 2 : i + 3]))
            yield left * _FRAME_BYTES, split * _FRAME_BYTES
            left = split
        yield left * _FRAME_BYTES, min(right * _FRAME_BYTES, len(pcm))


def _spawn(root):
    # Do not forward the service's API keys, proxies or audio paths to the model.
    env = {
        k: os.environ[k]
        for k in ("SYSTEMROOT", "WINDIR", "PATH", "LANG")
        if k in os.environ
    }
    env.update(
        OMP_NUM_THREADS="4",
        OPENBLAS_NUM_THREADS="1",
        MKL_NUM_THREADS="1",
        NUMEXPR_NUM_THREADS="1",
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        XDG_CACHE_HOME=str(root / "cache"),
        HF_HOME=str(root / "cache/hf"),
        TEMP=str(root / "tmp"),
        TMP=str(root / "tmp"),
    )
    return subprocess.Popen(
        [str(_python(root)), "-I", "-B", "-u", str(_SCRIPT)],
        cwd=root,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


# One service worker, including when several requests arrive together. State
# changes have a separate lock so shutdown can interrupt a stalled inference.
_serial = threading.Lock()
_state = threading.RLock()
_child = _child_root = _idle = None


def shutdown():
    """Stop the private ASR process immediately, including on server shutdown."""
    global _child, _child_root, _idle
    with _state:
        if _idle is not None:
            _idle.cancel()
            _idle = None
        child, _child, _child_root = _child, None, None
        if child is not None:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)
            with suppress(OSError):
                child.stdin.close()
            child.stdout.close()


atexit.register(shutdown)


def _expire():
    with _state:
        if _idle is threading.current_thread():
            shutdown()


def _decode(child, part):
    timer = threading.Timer(_TIMEOUT_S, child.kill)
    timer.daemon = True
    timer.start()
    try:
        child.stdin.write(struct.pack("<I", len(part)))
        child.stdin.write(part)
        child.stdin.flush()
        reply = child.stdout.readline(16384)
        if not reply.endswith(b"\n"):
            raise CloudError(_FAILED)
        text = json.loads(reply)
        if not isinstance(text, str):
            raise CloudError(_FAILED)
        return text.strip()
    finally:
        timer.cancel()


def _infer(root, pcm, spans):
    global _child, _child_root, _idle
    with _serial:
        with _state:
            if _idle is not None:
                _idle.cancel()
                _idle = None
            if _child is None or _child.poll() is not None or _child_root != root:
                shutdown()
                _child = _spawn(root)
                _child_root = root
            child = _child
        try:
            result = []
            for start, end in spans:
                text = _decode(child, memoryview(pcm)[start:end])
                if text:
                    result.append(
                        {
                            "text": text,
                            "start_ms": start // _BYTES_PER_MS,
                            "end_ms": (end + _BYTES_PER_MS - 1) // _BYTES_PER_MS,
                            "speaker": "未确认",
                        }
                    )
        except Exception:  # noqa: BLE001 - discard all private worker replies
            shutdown()
            raise CloudError(_FAILED) from None
        with _state:
            if _child is child:
                _idle = threading.Timer(_IDLE_S, _expire)
                _idle.daemon = True
                _idle.start()
        return result


def read_pcm(path):
    try:
        if str(path).startswith(("\\\\", "//")):
            raise ValueError
        with wave.open(str(path), "rb") as source:
            if source.getparams()[:3] != (1, 2, RATE):
                raise CloudError("Qwen3 转写需要 16 kHz、16 位、单声道 WAV。")
            frames = source.getnframes()
            if frames > 300 * RATE:
                raise CloudError("Qwen3 转写单个片段超过 5 分钟，请先切段。")
            pcm = source.readframes(frames)
            if len(pcm) != 2 * frames:
                raise EOFError
            return pcm
    except (OSError, EOFError, wave.Error, ValueError):
        raise CloudError("无法读取降噪音频，请检查 WAV 文件是否完整。") from None


def _concurrency():
    try:
        return max(1, min(20, int(os.getenv("DIARY_ASR_CONCURRENCY", "20"))))
    except ValueError:
        return 1



def route():
    return "relay" if remote_voice.enabled() else "local"


def configured():
    return remote_voice.configured() if remote_voice.enabled() else available()


def status():
    if remote_voice.enabled():
        return remote_voice.status()
    return "local" if available() else "waiting"


def transcribe(path: Path) -> list[dict]:
    """Only an explicitly configured relay may receive audio. Never switch on failure."""
    relay = remote_voice.enabled()
    if not relay and not available():
        raise CloudError(_MISSING)
    pcm, floor = _prepare(read_pcm(path))
    spans = list(_windows(pcm, floor))
    if not spans:
        return []
    if relay:
        return _relay(pcm, spans)
    try:
        return _infer(_root(), pcm, spans)
    except CloudError:
        raise
    except Exception:  # noqa: BLE001 - do not leak paths or native diagnostics
        raise CloudError(_FAILED) from None


def _relay(pcm, spans):
    limit = min(_concurrency(), len(spans))
    pending = {}
    texts = [""] * len(spans)
    with remote_voice.relay_client() as client, ThreadPoolExecutor(limit) as pool:
        for i, (start, end) in enumerate(spans):
            if len(pending) == limit:
                # Refill as requests finish, even if the oldest is still busy.
                # On error, stop submitting and drain before closing the client.
                done, _ = wait(pending, return_when=FIRST_COMPLETED)
                for completed in done:
                    texts[pending.pop(completed)] = completed.result()
            future = pool.submit(remote_voice.transcribe, pcm[start:end], client=client)
            pending[future] = i
        for future, i in pending.items():
            texts[i] = future.result()
    return [
        {
            "text": text,
            "start_ms": start // _BYTES_PER_MS,
            "end_ms": (end + _BYTES_PER_MS - 1) // _BYTES_PER_MS,
            "speaker": "未确认",
        }
        for (start, end), text in zip(spans, texts, strict=True)
        if text
    ]
