"""Read-only voice attribution scoped to one already exported highlight WAV."""

import re
import wave
from collections import defaultdict
from itertools import chain

from . import members, speakers


def _local(segment):
    match = re.fullmatch(r"说话人 ([1-9][0-9]{0,8})", segment.get("speaker") or "")
    return int(match[1]) if match else None


def _ranges(segments, duration):
    intervals = []
    for s in segments:
        a, b = s["audio_start_ms"], s["audio_end_ms"]
        if not (type(a) is int and type(b) is int and 0 <= a < b <= duration):
            raise ValueError("精转时间超出高光音频。")
        intervals.append((a, b, _local(s)))
    return intervals


# FileTrans can include the same 80 ms at the end and start of two turns.
# Never use their common samples for either voiceprint.
_EDGE_MS = 80


def _voice_windows(intervals):
    windows = [(a, b) for a, b, _ in intervals]
    mixed = set()
    ordered = sorted(range(len(intervals)), key=lambda i: intervals[i][0])
    for pos, i in enumerate(ordered):
        a, b, label = intervals[i]
        for idx in range(pos + 1, len(ordered)):
            j = ordered[idx]
            c, d, other = intervals[j]
            if c >= b:
                break
            if label is not None and label == other:
                continue
            shared = b - c
            if (
                label is not None
                and other is not None
                and idx == pos + 1
                and a < c < b < d
                and shared <= _EDGE_MS
                and min(b - a, d - c) >= 4 * shared
            ):
                windows[i] = (windows[i][0], min(windows[i][1], c))
                windows[j] = (max(windows[j][0], b), windows[j][1])
            else:
                mixed.update((i, j))
    return windows, mixed


def prepare(path, segments):
    """Extract transient features on the original WAV timeline, outside DB locks."""
    try:
        with wave.open(str(path), "rb") as src:
            if src.getparams()[:3] != (1, 2, 16000):
                raise ValueError("高光音频格式不正确。")
            duration = (src.getnframes() + 15) // 16
    except (wave.Error, OSError, EOFError):
        raise ValueError("无法读取高光音频。") from None
    intervals = _ranges(segments, duration)
    usable, mixed = _voice_windows(intervals)
    windows = [
        (i, a, b)
        for i, (a, b) in enumerate(usable)
        if i not in mixed and members.MIN_VOICE_MS <= b - a <= 30000
    ]
    if not windows:
        return {}
    if not speakers.available():
        raise ValueError("本机讲话人模型尚未就绪。")
    return speakers._extract(*speakers._files(), path, windows)


def _sources(db, h):
    # audio.stitch joins the actual excerpts without the wall-clock gaps.
    spans = []
    cursor = 0
    for source in h["sources"]:
        start, end = source["start_ms"], source["end_ms"]
        if type(start) is not int or type(end) is not int or start >= end:
            raise ValueError("高光来源时间无效。")
        spans.append((cursor, cursor + end - start, start, source["clip"]))
        cursor += end - start
    by_clip = defaultdict(list)
    clips = list(dict.fromkeys(x[3] for x in spans))
    for i in range(0, len(clips), 400):
        subset = clips[i : i + 400]
        marks = ",".join("?" for _ in subset)
        for row in db.execute(
            f"""SELECT l.id,l.clip,l.start_ms,l.end_ms,l.speaker,
                       m.label,mm.member_id AS manual,s.member_id AS sample
                FROM lines l LEFT JOIN speaker_manual m ON m.line_id=l.id
                LEFT JOIN manual_members mm ON mm.line_id=l.id
                LEFT JOIN member_samples s ON s.line_id=l.id
                WHERE l.clip IN ({marks})
                  AND l.id NOT IN (SELECT line_id FROM line_deletions)
                  AND l.clip NOT IN (SELECT clip FROM clip_deletions)""",
            subset,
        ):
            by_clip[row["clip"]].append(row)
    return spans, by_clip, cursor


def _project(spans, by_clip, intervals, usable):
    # Figure out which old line, if any, can be an unambiguous source.
    # One old mixed line can cover several new cloud speakers.
    mapped, touched = [], defaultdict(list)
    for (a, b, local), (clean_a, clean_b) in zip(intervals, usable, strict=True):
        pieces, hits = [], []
        for lo, hi, start, cid in spans:
            if lo >= b or hi <= a:
                continue
            left = start + max(lo, a) - lo
            right = start + min(hi, b) - lo
            pieces.append((left, right, cid))
            # Match manual labels against exclusive audio only, while playback
            # and navigation retain the original wall-clock extent.
            left = max(left, start + clean_a - lo)
            right = min(right, start + clean_b - lo)
            for row in by_clip[cid]:
                shared = min(row["end_ms"], right) - max(row["start_ms"], left)
                if shared > 0:
                    hits.append((shared, row))
                    touched[row["id"]].append(local)
        mapped.append((pieces, hits))
    for (a, b), (pieces, hits) in zip(usable, mapped, strict=True):
        line = {"clip": pieces[0][2], "start_ms": pieces[0][0], "end_ms": pieces[-1][1]}
        identities = set()
        for shared, row in hits:
            if (
                row["speaker"] == speakers.MULTIPLE
                and len(set(touched[row["id"]]) - {None}) < 2
            ):
                line["multiple"] = True
            if row["label"] or row["sample"]:
                identities.add(row["manual"] or row["sample"] or row["label"])
        if len(identities) > 1:
            line["multiple"] = True
        if len(hits) == 1 and not line.get("multiple"):
            shared, row = hits[0]
            if shared * 3 >= 2 * (b - a):
                if (
                    shared * 2 >= row["end_ms"] - row["start_ms"]
                    and len(touched[row["id"]]) == 1
                    and row["speaker"] != speakers.MULTIPLE
                ):
                    line.update(id=row["id"], clip=row["clip"])
                elif not row["label"] and not row["sample"]:
                    # Several new speakers can link to one old record for
                    # navigation, never to inherit its later corrections.
                    line.update(id=row["id"], clip=row["clip"], source_only=True)
        yield line


def _anchors(db, lines):
    ids = list({r["id"] for r in lines if r.get("id")})
    anchors = {}
    for i in range(0, len(ids), 400):
        subset = ids[i : i + 400]
        marks = ",".join("?" for _ in subset)
        for r in db.execute(
            f"""SELECT l.id,m.label,mm.member_id AS manual,s.member_id AS sample,
                     e.line_id AS excluded
                FROM lines l LEFT JOIN speaker_manual m ON m.line_id=l.id
                LEFT JOIN manual_members mm ON mm.line_id=l.id
                LEFT JOIN member_samples s ON s.line_id=l.id
                LEFT JOIN member_exclusions e ON e.line_id=l.id
                WHERE l.id IN ({marks})
                  AND l.id NOT IN (SELECT line_id FROM line_deletions)
                  AND l.clip NOT IN (SELECT clip FROM clip_deletions)""",
            subset,
        ):
            anchors[r["id"]] = r
    return anchors


def _assign(lines, eligible, anchors):
    """A local label can corroborate a short answer only within this highlight."""
    labels = defaultdict(set)
    persons = defaultdict(set)
    blocked = set()
    choices = []
    for line in lines:
        local = line.get("local")
        anchor = anchors.get(line.get("id"))
        pin = name = voice = None
        if not line.get("multiple"):
            if anchor and not line.get("source_only"):
                name = anchor["label"]
                pin = anchor["manual"] or (None if name else anchor["sample"])
            if (
                (not line.get("id") or anchor)
                and not (anchor and anchor["excluded"])
                and line.get("voice_id") in eligible
            ):
                voice = line["voice_id"]
            if local is not None:
                if (name and not pin) or (anchor and anchor["excluded"] and not pin):
                    blocked.add(local)
                for mid in (pin, voice):
                    if mid:
                        labels[local].add(mid)
                        persons[mid].add(local)
        choices.append((pin, name, voice))
    for line, (pin, name, voice) in zip(lines, choices, strict=True):
        local = line.get("local")
        mid = voice
        if local is not None:
            candidates = labels[local]
            if local in blocked or len(candidates) != 1:
                mid = None
            else:
                only = next(iter(candidates))
                if len(persons[only]) != 1 or only not in eligible:
                    mid = None
                elif not line.get("multiple") and (
                    line.get("short_voice")
                    or line["audio_end_ms"] - line["audio_start_ms"]
                    < members.MIN_VOICE_MS
                ):
                    mid = only
        yield (pin if pin or name else mid), name


def resolve(db, h, segments, features):
    """Return serializable evidence, never a name, vector or sample registration."""
    spans, by_clip, duration = _sources(db, h)
    intervals = _ranges(segments, duration)
    usable, overlaps = _voice_windows(intervals)
    profiles = members.profiles(db)
    eligible = {mid for mid, samples in profiles.items() if len(samples) >= 2}
    result = []
    for i, line in enumerate(_project(spans, by_clip, intervals, usable)):
        a, b, local = intervals[i]
        line.update(
            text=segments[i]["text"], audio_start_ms=a, audio_end_ms=b, local=local
        )
        if usable[i] != (a, b) and usable[i][1] - usable[i][0] < members.MIN_VOICE_MS:
            line["short_voice"] = True
        if i in overlaps:
            line["multiple"] = True
            line.pop("id", None)
        if not line.get("multiple") and i in features:
            voiced, vector = features[i]
            voice = members._feature({"voiced_ms": voiced, "embedding": vector})
            if voice and eligible:
                line["voice_id"] = members._identify(voice, profiles, eligible)
        result.append(line)
    choices = _assign(result, eligible, _anchors(db, result))
    for line, (mid, _) in zip(result, choices, strict=True):
        line["member_id"] = mid
    return result


def display(db, lines):
    return display_many(db, [lines])[0]


def display_many(db, batches):
    """Share current profiles and anchor lookups, never the local speaker IDs."""
    if not any(batches):
        return [[] for _ in batches]
    profiles = members.profiles(db)
    eligible = {mid for mid, samples in profiles.items() if len(samples) >= 2}
    people = {
        mid: (name, role if role in members.ROLES else "")
        for mid, name, role in db.execute(
            """SELECT m.id,m.name,r.role_code FROM family_members m
           LEFT JOIN member_roles r ON m.id=r.member_id"""
        )
    }
    anchors = _anchors(db, chain.from_iterable(batches))
    return [_display(lines, eligible, people, anchors) for lines in batches]


def _display(lines, eligible, people, anchors):
    output = []
    for line, (mid, label) in zip(
        lines, _assign(lines, eligible, anchors), strict=True
    ):
        item = {
            k: line[k]
            for k in (
                "id",
                "clip",
                "text",
                "start_ms",
                "end_ms",
                "audio_start_ms",
                "audio_end_ms",
            )
            if k in line
        }
        local = line.get("local")
        anonymous = f"讲话人 {local}" if local is not None else speakers.UNKNOWN
        name, role = people.get(mid, (label or anonymous, ""))
        item.update(
            speaker=speakers.MULTIPLE if line.get("multiple") else name,
            member_role=role,
        )
        output.append(item)
    return output
