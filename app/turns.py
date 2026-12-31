"""Align existing text to a consensus of anonymous speaker turns before insertion."""

import itertools
import logging
import os
import re
import time

import httpx

from . import local_asr, remote_voice, retention, speakers
from .cloud import CloudError

log = logging.getLogger("diary")
_END = re.compile(r"[。！？?!；;]+[”」』）》]*\s*|[\r\n]+")
_BYTES_MS = remote_voice.RATE * 2 // 1000
_MAX_MS = remote_voice.MAX_SECONDS * 1000


def enabled():
    return remote_voice.enabled() and os.getenv("DIARY_SPEAKER_TURNS") == "1"


def _clauses(text):
    """Preserve punctuation, whitespace and Unicode verbatim, including line breaks."""
    cuts = [0, *(m.end() for m in _END.finditer(text)), len(text)]
    parts = [text[a:b] for a, b in itertools.pairwise(cuts) if b > a]
    if not 2 <= len(parts) <= 12 or not all(
        any(ch.isalnum() for ch in part) and not retention.asr_artifact(part)
        for part in parts
    ):
        return []
    return parts


def _aligned(parts, turns, start, end):
    if len(turns) != len(parts) or len({s[2] for s in turns}) < 2:
        return False
    if turns[0][0] - start > 500 or end - turns[-1][1] > 500:
        return False
    if any(not 0 <= y[0] - x[1] <= 600 for x, y in itertools.pairwise(turns)):
        return False
    if any(b - a < 300 for a, b, _ in turns):
        return False
    lengths = [sum(ch.isalnum() for ch in text) for text in parts]
    rates = [n * 1000 / (b - a) for n, (a, b, _) in zip(lengths, turns)]
    return sum(lengths) >= 3 and max(rates) <= min(10, min(rates) * 2.5)


def _predict(client, raw, start, end, left, right):
    pcm = bytes(left * _BYTES_MS) + raw + bytes(right * _BYTES_MS)
    result = remote_voice.diarize(pcm, client=client)
    # Model labels only have meaning within a single request. Normalize by
    # appearance so two runs can use different numbers for the same pattern.
    names, turns = {}, []
    overlapping = False
    for a, b, speaker, overlap in result:
        a = max(start, start + a - left)
        b = min(end, start + b - left)
        if a < b:
            turns.append((a, b, names.setdefault(speaker, len(names))))
            overlapping |= overlap
    return turns, overlapping


def _multiple(intervals):
    """Require two distinct voices with usable duration inside the actual audio."""
    return len({tag for a, b, tag in intervals if b - a >= 300}) >= 2


def _split(client, pcm, base, window, parts):
    start, end, _, text = window
    duration = end - start
    first, last = (start - base) * _BYTES_MS, (end - base) * _BYTES_MS
    if first < 0 or last > len(pcm) + _BYTES_MS - 2 or not 600 <= duration <= _MAX_MS:
        return None
    raw = pcm[first:last]
    pad = max(0, (10000 - duration) // 2)
    # Above the model's 10 s input size use a short shifted context. At the
    # transport limit we cannot add padding, so retain the original text.
    if pad < 100:
        pad = min(250, (_MAX_MS - duration) // 2)
    if pad < 100:
        return None
    primary, overlap = _predict(client, raw, start, end, pad, pad)
    if not _multiple(primary):
        return None
    verify, other_overlap = _predict(client, raw, start, end, 0, 0)
    if not _multiple(verify):
        return None
    # There is agreement on multiple voices, even if the words cannot be
    # assigned safely. Keep the complete text and the original playback range.
    uncertain = [(start, end, speakers.MULTIPLE, text, None)]
    if (
        overlap
        or other_overlap
        or not parts
        or not _aligned(parts, primary, start, end)
        or not _aligned(parts, verify, start, end)
    ):
        return uncertain
    for (a, b, who), (c, d, other) in zip(primary, verify, strict=True):
        if who != other or max(abs(a - c), abs(b - d)) > 160:
            return uncertain
    cuts = (
        [start] + [(x[1] + y[0]) // 2 for x, y in itertools.pairwise(primary)] + [end]
    )
    if "".join(parts) != text:
        return uncertain
    return [
        (cuts[i], cuts[i + 1], "未确认", part, primary[i][2])
        for i, part in enumerate(parts)
    ]


def refine(path, base, windows):
    """Return split proposals keyed by original window index. Never drop a draft."""
    if not enabled():
        return {}
    candidates = []
    for i, (start, end, _, text) in enumerate(windows):
        parts = _clauses(text)
        # Long, unpunctuated speech can contain several voices. It is eligible
        # for a warning only, never for guessing where to cut the text.
        if parts or (
            end - start >= 3000
            and not retention.filler(text)
            and not retention.placeholder(text)
        ):
            candidates.append((i, parts))
    if not candidates:
        return {}
    decisions = {}
    deadline = time.monotonic() + 25
    try:
        pcm = local_asr.read_pcm(path)
        with remote_voice.relay_client() as client:
            for i, parts in candidates:
                if time.monotonic() >= deadline:
                    log.warning("本段分句时间已到，剩余窗口保留原稿")
                    break
                split = _split(client, pcm, base, windows[i], parts)
                if split:
                    decisions[i] = split
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        CloudError,
        remote_voice.Unavailable,
        httpx.HTTPError,
        RecursionError,
    ):
        log.warning("说话人分段暂不可用，未确认的窗口保留原稿")
    return decisions
