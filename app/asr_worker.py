"""Private binary-stdin CPU worker, launched by local_asr with its own interpreter."""

import json
import os
import struct
import sys
from pathlib import Path

RATE = 16_000
MAX_SECONDS = 18
MODEL_NAME = "sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25"


def _recognizer(root):
    import sherpa_onnx

    model = root / "models" / MODEL_NAME
    return sherpa_onnx.OfflineRecognizer.from_qwen3_asr(
        conv_frontend=str(model / "conv_frontend.onnx"),
        encoder=str(model / "encoder.int8.onnx"),
        decoder=str(model / "decoder.int8.onnx"),
        tokenizer=str(model / "tokenizer"),
        num_threads=4,
        sample_rate=RATE,
        provider="cpu",
        max_total_len=512,
        max_new_tokens=160,
        hotwords="",
        debug=False,
    )


def main():
    # No user-facing console. Native code is not allowed to log audio or transcripts.
    if sys.stdin.isatty() or sys.stdout.isatty():
        return 1
    with os.fdopen(os.dup(1), "wb") as replies, open(os.devnull, "wb") as null:
        os.dup2(null.fileno(), 1)
        os.dup2(null.fileno(), 2)
        import numpy as np

        engine = _recognizer(Path.cwd())
        reader = sys.stdin.buffer
        while header := reader.read(4):
            (size,) = struct.unpack("<I", header)
            if not 0 < size <= 2 * RATE * MAX_SECONDS or size % 2:
                return 1
            packet = reader.read(size)
            if len(packet) != size:
                return 1
            samples = np.frombuffer(packet, dtype="<i2").astype(np.float32)
            samples /= np.float32(32768)
            stream = engine.create_stream()
            stream.set_option("language", "Chinese")
            stream.accept_waveform(RATE, samples)
            engine.decode_stream(stream)
            result = stream.result.text.strip()
            del stream, samples, packet
            replies.write(
                json.dumps(result, ensure_ascii=False).encode("utf-8") + b"\n"
            )
            replies.flush()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001 - no model or input details on stderr
        sys.exit(1)
