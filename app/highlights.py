"""Local highlight provenance, independent of the day's scheduling cursor."""

import hashlib
import json
from collections import defaultdict
from contextlib import contextmanager
from itertools import groupby, pairwise

from . import audio, cloud

_KEY = "sources:"


def decorate(db, items, *, dialogue=True):
    """Hydrate source ranges in batches. Legacy highlights already have one range."""
    for i in range(0, len(items), 400):
        batch = items[i : i + 400]
        keys = [_KEY + h["id"] for h in batch]
        marks = ",".join("?" for _ in keys)
        ranges = {
            key: json.loads(value)
            for key, value in db.execute(
                f"SELECT day,stamp FROM recap_cursor WHERE day IN ({marks})", keys
            )
        }
        for h in batch:
            h["sources"] = ranges.get(_KEY + h["id"]) or [
                {
                    k: h[k]
                    for k in ("clip", "first_line", "last_line", "start_ms", "end_ms")
                }
            ]
            h["duration_ms"] = sum(s["end_ms"] - s["start_ms"] for s in h["sources"])
    if dialogue and items:
        _dialogues(db, items)
        from . import highlight_asr
        highlight_asr.project(db, items)


def included(blocks, h):
    """Clip-local order is (time, id). IDs alone need not follow capture time."""
    for src in h["sources"]:
        block = blocks.get(src["clip"], ())
        taking = False
        for row in block:
            if row["id"] == src["first_line"]:
                taking = True
            if taking and not row.get("removed"):
                yield row
            if row["id"] == src["last_line"]:
                break


def _dialogues(db, items):
    from . import review, speakers

    ids = sorted({s["clip"] for h in items for s in h["sources"]})
    blocks = defaultdict(list)
    for i in range(0, len(ids), 400):
        batch = ids[i : i + 400]
        marks = ",".join("?" for _ in batch)
        for lid, clip, start, end, removed in db.execute(
            f"""SELECT l.id,l.clip,l.start_ms,l.end_ms,d.line_id
                FROM lines l LEFT JOIN line_deletions d ON d.line_id=l.id
                WHERE l.clip IN ({marks})
                AND l.clip NOT IN (SELECT clip FROM clip_deletions)
                ORDER BY l.start_ms,l.id""",
            batch,
        ):
            blocks[clip].append(
                dict(id=lid, clip=clip, start_ms=start, end_ms=end, removed=removed)
            )
    chosen = {}
    for h in items:
        h["dialogue"] = list(included(blocks, h))
        chosen.update((line["id"], line) for line in h["dialogue"])
    rows = list(chosen.values())
    review.effective_texts(db, rows)
    speakers.annotate(db, rows)
    for h in items:
        h["dialogue"] = [
            {
                key: line[key]
                for key in ("id", "clip", "start_ms", "end_ms", "speaker", "text")
            }
            for line in h["dialogue"]
        ]


def timeline(db, rows, lo, hi):
    """Build safe ranges locally. Only a continuous stream may cross uploads."""
    clips = {
        c["id"]: c
        for c in db.execute(
            """SELECT c.id,c.parent,c.start_ms,c.end_ms,c.clean,i.kind,i.device,i.source
               FROM clips c LEFT JOIN incoming i ON i.recording=c.parent
               WHERE c.start_ms<? AND c.end_ms>? ORDER BY c.start_ms,c.id""",
            (hi, lo),
        )
    }
    by_clip, hidden = defaultdict(list), defaultdict(list)
    for row in rows:
        by_clip[row["recording_id"]].append(row)
    for r in db.execute(
        """SELECT l.clip,l.start_ms,l.end_ms FROM lines l
           JOIN line_deletions d ON d.line_id=l.id
           WHERE l.start_ms<? AND l.end_ms>?""",
        (hi + 3200, lo - 2500),
    ):
        hidden[r["clip"]].append((r["start_ms"], r["end_ms"]))
    previous = {}
    for cid, c in clips.items():
        mobile = c["kind"] == "continuous" and c["device"] and c["source"]
        stream = (c["device"], c["source"]) if mobile else cid
        prev = previous.pop(stream, None)
        # An empty, unfinished or deleted intermediate clip breaks the chain.
        for row in by_clip[cid]:
            start, end = row["start_ms"], row["end_ms"]
            left, right = c["start_ms"], c["end_ms"]
            for a, b in hidden[cid]:
                if b <= start:
                    left = max(left, b)
                elif a >= end:
                    right = min(right, a)
                else:
                    # Never splice a visible line through a hidden interval.
                    left = right = start
            row["left"], row["right"] = left, right
            row["dialogue_id"] = row["id"]
            if prev and prev["session_id"] == row["session_id"]:
                prior = clips[prev["recording_id"]]
                if prior["id"] == cid:
                    connected = prev["right"] == right and prev["left"] == left
                else:
                    connected = (
                        prev["right"] == prior["end_ms"] <= c["start_ms"] == left
                        and 0 <= start - prev["end_ms"] < cloud._MAX_MS
                    )
                if connected:
                    row["dialogue_id"] = prev["dialogue_id"]
            previous[stream] = prev = row
    # Interleaved uploads from another phone must not interrupt a real dialogue.
    order = {row["id"]: i for i, row in enumerate(rows)}
    rows.sort(key=lambda row: order[row["dialogue_id"]])
    return clips


def incremental(db, day, rows, changed):
    """Revisit both sides of a changed boundary and any formerly joined event."""
    affected = set(changed)
    for a, b in pairwise(rows):
        if a["dialogue_id"] == b["dialogue_id"]:
            pair = {a["recording_id"], b["recording_id"]}
            if pair & changed:
                affected.update(pair)
    if not affected:
        return [], [], []
    active = [
        dict(h)
        for h in db.execute(
            """SELECT id,clip,first_line,last_line,start_ms,end_ms,title,category,reason FROM highlights
               WHERE day=? AND active=1""",
            (day,),
        )
    ]
    decorate(db, active, dialogue=False)
    linked = defaultdict(set)
    for h in active:
        ids = {s["clip"] for s in h["sources"]}
        if len(ids) > 1:
            for cid in ids:
                linked[cid].update(ids)
    pending = list(affected)
    while pending:
        rest = linked.get(pending.pop(), set()) - affected
        pending.extend(rest)
        affected.update(rest)
    subset, last = [], None
    visible = {r["id"] for r in rows}
    for row in rows:
        if row["recording_id"] not in affected:
            last = None
            continue
        if row["dialogue_id"] != last:
            last, anchor = row["dialogue_id"], row["id"]
        row["dialogue_id"] = anchor
        subset.append(row)
    return (
        subset,
        [(h["id"],) for h in active if h["clip"] in affected],
        [
            h
            for h in active
            if h["clip"] not in affected
            and h["first_line"] in visible
            and h["last_line"] in visible
        ],
    )


def _sources(selection):
    first, last = selection[0], selection[-1]
    sources = []
    for cid, group in groupby(selection, key=lambda row: row["recording_id"]):
        block = list(group)
        a, b = block[0], block[-1]
        start, end = a["left"], b["right"]
        if a is first:
            start = max(start, a["start_ms"] - 2500)
        if b is last:
            end = min(end, max(r["end_ms"] for r in block) + 3200)
        if start > a["start_ms"] or end < max(r["end_ms"] for r in block):
            raise cloud.CloudError("入选对话与隐藏内容或录音边界冲突，请重新整理。")
        sources.append(
            {
                "clip": cid,
                "first_line": a["id"],
                "last_line": b["id"],
                "start_ms": start,
                "end_ms": end,
            }
        )
    return sources


@contextmanager
def export(store, day, rows, clips, selected):
    """Discard only newly cut files if a later cut or the DB transaction fails."""
    created = []
    try:
        yield _export(store, day, rows, clips, selected, created)
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise


def _export(store, day, rows, clips, selected, created):
    """Quote only original, visible effective lines. Persist no model transcript."""
    positions = {row["id"]: i for i, row in enumerate(rows)}
    assets, clean_assets, links = [], [], []
    for choice in selected:
        start, end = positions.get(choice["start_id"]), positions.get(choice["end_id"])
        if start is None or end is None or start > end:
            raise cloud.CloudError("入选句子与原录音不匹配，请重新整理。")
        block = rows[start : end + 1]
        a, b = block[0], block[-1]
        if (
            any(r["dialogue_id"] != a["dialogue_id"] for r in block)
            or not 0 < max(r["end_ms"] for r in block) - a["start_ms"] <= cloud._MAX_MS
        ):
            raise cloud.CloudError("入选句子与原录音不匹配，请重新整理。")
        sources = _sources(block)
        cid = a["recording_id"]
        ref = json.dumps(sources, separators=(",", ":"))
        # Preserve the original key unless padding now excludes a hidden line.
        c = clips[cid]
        unchanged = (
            len(sources) == 1
            and sources[0]["start_ms"] == max(c["start_ms"], a["start_ms"] - 2500)
            and sources[0]["end_ms"]
            == min(c["end_ms"], max(r["end_ms"] for r in block) + 3200)
        )
        key = f"{cid}-{a['id']}-{b['id']}" if unchanged else ref
        ident = hashlib.sha256(key.encode()).hexdigest()[:24]
        if len(sources) > 1:
            links.append((_KEY + ident, ref))
        target = store.root / "highlights" / day / (ident + ".wav")
        if not target.exists():
            clean_assets.append((ident,))
            parts = []
            for source in sources:
                c = clips[source["clip"]]
                parts.append(
                    (
                        store.root / "audio" / c["parent"] / c["clean"],
                        source["start_ms"] - c["start_ms"],
                        source["end_ms"] - c["start_ms"],
                    )
                )
            audio.stitch(parts, target)
            created.append(target)
        assets.append(
            (
                ident,
                day,
                cid,
                sources[0]["start_ms"],
                sources[-1]["end_ms"],
                choice["title"],
                choice["category"],
                choice["reason"],
                "\n".join(r["text"] for r in block),
                a["id"],
                b["id"],
            )
        )
    return assets, clean_assets, links
