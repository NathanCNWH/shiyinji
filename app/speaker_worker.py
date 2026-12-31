"""Private subprocess for on-device CAMPPlus. No text, credentials or network."""

import base64
import itertools
import json
import sys
import wave

import numpy as np
import sherpa_onnx

RATE = 16_000
SAMPLES_PER_FRAME = 320  # 20 ms
MIN_ACTIVE = 1200


def _embedding(model, audio):
    stream = model.create_stream()
    stream.accept_waveform(RATE, audio)
    stream.input_finished()
    if not model.is_ready(stream):
        return None
    vector = np.asarray(model.compute(stream), dtype=np.float32)
    norm = np.linalg.norm(vector)
    if vector.size != 192 or not np.isfinite(norm) or norm < 1e-6:
        return None
    return vector / norm


def _measure(model, audio):
    # Ignore near-silent padding and insufficient speech. The input is already
    # a VAD-bounded line, not an arbitrary segment from the whole recording.
    ms = len(audio) // 16
    if not MIN_ACTIVE <= ms <= 30000:
        return None
    frames = audio[: (len(audio) // SAMPLES_PER_FRAME) * SAMPLES_PER_FRAME].reshape(
        -1, SAMPLES_PER_FRAME
    )
    level = np.sqrt(np.mean(frames * frames, axis=1))
    low, high = np.percentile(level, [10, 90])
    # The same phone can produce signals 40 dB apart in raw and processed
    # capture modes. Do not apply a close-talk minimum to a quiet far mic.
    # Reject steady hum and quantization noise before applying any gain.
    if high < 6 / 32768 or high < 1.6 * low:
        return None
    gate = max(4 / 32768, min(0.0015, low * 1.1), high * 0.08)
    active = np.flatnonzero(level >= gate)
    voiced_ms = len(active) * 20
    if voiced_ms < MIN_ACTIVE:
        return None
    speech = frames[active].reshape(-1)
    # Bound internal gain by peak headroom. Never rewrite the archived WAV.
    gain = min(96.0, 0.04 / high, 0.92 / np.max(np.abs(speech)))
    if gain > 1:
        speech *= np.float32(gain)

    # A long ASR sentence can cover a speaker change. Reject inconsistent
    # spans rather than inventing two sentence timestamps or forcing a match.
    if voiced_ms >= 3000:
        pieces = np.array_split(speech, min(6, max(2, voiced_ms // 2300)))
        probes = [_embedding(model, part) for part in pieces]
        if any(v is None for v in probes):
            return None
        if any(float(x @ y) < 0.34 for x, y in itertools.pairwise(probes)):
            return None
    vector = _embedding(model, speech)
    if vector is None:
        return None
    return [voiced_ms, base64.b64encode(vector.astype("<f4").tobytes()).decode("ascii")]


def main():
    request = json.loads(sys.stdin.buffer.readline())
    config = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
        model=request["model"], num_threads=2, provider="cpu", debug=False
    )
    model = sherpa_onnx.SpeakerEmbeddingExtractor(config)
    result = {}
    with wave.open(request["wav"], "rb") as wav:
        if wav.getparams()[:3] != (1, 2, RATE):
            raise ValueError
        for line_id, start_ms, end_ms in request["lines"]:
            start = max(0, start_ms * 16)
            end = min(wav.getnframes(), end_ms * 16)
            if end <= start:
                result[line_id] = None
                continue
            wav.setpos(start)
            pcm = wav.readframes(end - start)
            if len(pcm) != (end - start) * 2:
                raise EOFError
            samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
            result[line_id] = _measure(model, samples)
    sys.stdout.buffer.write(json.dumps(result).encode("ascii"))


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001 - do not print file paths or model diagnostics
        raise SystemExit(1) from None
