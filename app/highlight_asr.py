"""Opt-in paid review of retained highlight audio. Local matching is a separate step."""

import io
import json
import logging
import os
import wave
from collections import defaultdict
from datetime import date

from fastapi import HTTPException

from . import audio, cloud, highlight_voices, highlights

log = logging.getLogger("diary")
BACKFILL = "highlight-asr:backfill:v1"
AUTO = "auto_queued"
LOCAL = "local_queued"
MATCHING = "local_working"
MATCH_ERROR = "local_error"
BLOCKED = "blocked"
PROTECTED = "高光已移除、来源不可用或涉及隐藏内容，已停止处理。"


class Excluded(Exception):
    """An unsafe or out-of-scope excerpt must never be sent."""


def enabled():
    return os.getenv("DIARY_AUTO_HIGHLIGHT_ASR") == "1"


def enqueue(db, day):
    """Called under the highlighter's lock after applying removals."""
    if not enabled():
        return
    where, args = ("AND day=?", (day,)) if day else ("", ())
    db.execute(
        f"""INSERT OR IGNORE INTO refinements(kind,target,state)
            SELECT 'highlight',h.id,'auto_queued' FROM highlights h
            WHERE (h.active=1 OR h.favorite=1) {where}
              AND NOT EXISTS(SELECT 1 FROM recap_cursor k WHERE k.day LIKE 'omit:%'
                             AND substr(k.day,6)=h.id)
              AND NOT EXISTS(SELECT 1 FROM refinements f WHERE f.kind='highlight' AND f.target=h.id)
            ORDER BY h.day,h.start_ms,h.id""",
        args,
    )


def initialize(store):
    if not enabled():
        return
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "UPDATE refinements SET state=? WHERE kind='highlight' AND state=?",
            (LOCAL, MATCHING),
        )
        # A user-confirmed review could still be waiting when upgrading.
        # Route it through the same trimming and visibility checks.
        db.execute(
            "UPDATE refinements SET state=? WHERE kind='highlight' AND state='queued'",
            (AUTO,),
        )
        if (
            os.getenv("DIARY_BACKFILL_HIGHLIGHTS") != "1"
            or db.execute(
                "SELECT 1 FROM recap_cursor WHERE day=?", (BACKFILL,)
            ).fetchone()
        ):
            return
        enqueue(db, None)
        # Legacy reviews have real text and times but no diarization labels.
        # Reuse them locally. Never silently resubmit a paid transcription.
        db.execute("""UPDATE refinements SET state='local_queued'
            WHERE kind='highlight' AND state='done' AND result LIKE '[%'
              AND target IN (SELECT id FROM highlights WHERE active=1 OR favorite=1)""")
        db.execute("INSERT INTO recap_cursor(day,stamp) VALUES(?,?)", (BACKFILL, "1"))


def view(row):
    """Shape the stored review for a client without exposing identity evidence."""
    if not row:
        return None
    state = row["state"]
    if state in (AUTO, LOCAL, MATCHING) and not enabled():
        return {
            "state": "blocked",
            "error": "自动精转已暂停。",
            "lines": [],
            "text": "",
        }
    if state in (BLOCKED, AUTO, LOCAL, MATCHING, "working", "queued", "error"):
        return {
            "state": {AUTO: "queued", LOCAL: "working", MATCHING: "working"}.get(
                state, state
            ),
            "error": row["error"],
            "lines": [],
            "text": "",
            "match_state": "pending" if state in (LOCAL, MATCHING) else "",
        }
    payload = json.loads(row["result"])
    if state == MATCH_ERROR:
        rows = payload if isinstance(payload, list) else payload["segments"]
        return {
            "state": "done",
            "error": row["error"],
            "lines": [],
            "text": "\n".join(s["text"] for s in rows),
            "match_state": "error",
            "_bounds": None if isinstance(payload, list) else payload["bounds"],
        }
    if isinstance(payload, list):
        return {
            "state": "done",
            "error": "",
            "lines": payload,
            "text": "\n".join(s["text"] for s in payload),
            "_bounds": None,
        }
    return {
        "state": "done",
        "error": "",
        "lines": [],
        "text": "",
        "_evidence": payload["lines"],
        "_bounds": payload["bounds"],
        "match_state": "done",
    }


def project(db, items):
    """Attach local presentation only after source links and original rows exist."""
    jobs = []
    index = _index(db, [h for h in items if "_bounds" in h.get("refine", {})])
    for h in items:
        refine = h.get("refine", {})
        if "_bounds" not in refine:
            continue
        # Do not expose the source transcript after a later hide/delete.
        evidence = refine.pop("_evidence", None)
        limits = refine.pop("_bounds")
        try:
            if tuple(limits or (0, h["duration_ms"])) != _bounds(db, h, index):
                raise Excluded
        except Excluded:
            h["refine"] = {
                "state": BLOCKED,
                "error": PROTECTED,
                "lines": [],
                "text": "",
            }
            continue
        if evidence is not None:
            jobs.append((h, evidence))
    if not jobs:
        return
    resolved = highlight_voices.display_many(db, [entry[1] for entry in jobs])
    for (h, _), lines in zip(jobs, resolved, strict=True):
        h["original_dialogue"] = h["dialogue"]
        h["dialogue"] = lines or h["original_dialogue"]
        h["refine"].update(
            enhanced=True,
            lines=lines,
            text="\n".join(f"{s['speaker']}　{s['text']}" for s in lines),
        )


def _source(db, hid):
    row = db.execute(
        """SELECT id,day,clip,first_line,last_line,start_ms,end_ms FROM highlights
           WHERE id=? AND (active=1 OR favorite=1)
             AND NOT EXISTS(SELECT 1 FROM recap_cursor WHERE day=?)""",
        (hid, "omit:" + hid),
    ).fetchone()
    if not row:
        raise Excluded
    item = dict(row)
    highlights.decorate(db, [item], dialogue=False)
    return item


def _index(db, items):
    """Load only provenance, not transcripts, while checking a full day's highlights."""
    cids = sorted({s["clip"] for h in items for s in h["sources"]})
    spans = {}
    hidden = defaultdict(list)
    for i in range(0, len(cids), 400):
        chunk = cids[i : i + 400]
        marks = ",".join("?" for _ in chunk)
        for cid, lo, hi, lid, start, end, deleted in db.execute(
            f"""SELECT c.id,c.start_ms,c.end_ms,l.id,l.start_ms,l.end_ms,d.line_id
                FROM clips c JOIN lines l ON c.id=l.clip
                LEFT JOIN line_deletions d ON d.line_id=l.id
                WHERE c.id IN ({marks}) AND c.done=1 AND c.clean<>''
                  AND NOT EXISTS(SELECT 1 FROM clip_deletions x WHERE x.clip=c.id)""",
            chunk,
        ):
            if deleted is None:
                spans[(cid, lid)] = (lo, hi, start, end)
            else:
                hidden[cid].append((start, end))
    return spans, hidden


def _bounds(db, item, index=None):
    """Keep the entire core. Only cut padding at the two outer edges."""
    left, right = 0, item["duration_ms"]
    if not 0 < right <= cloud._MAX_MS + 5700:
        raise Excluded
    sources = item["sources"]
    spans, hidden = index if index is not None else _index(db, [item])
    previous = None
    for i, src in enumerate(sources):
        cid, lo, hi = src["clip"], src["start_ms"], src["end_ms"]
        first = spans.get((cid, src["first_line"]))
        last = spans.get((cid, src["last_line"]))
        if (
            not first
            or not last
            or not first[0] <= lo <= first[2] < last[3] <= hi <= first[1]
            or first[2] > last[2]
            or first[3] > hi
            or (previous is not None and lo < previous)
        ):
            raise Excluded
        previous = hi
        for a, b in hidden[cid]:
            if a >= hi or b <= lo:
                continue
            if i == 0 and b <= first[2]:
                left = max(left, b - lo)
            elif i == len(sources) - 1 and a >= last[3]:
                right = min(right, item["duration_ms"] - (hi - a))
            else:
                raise Excluded
    if (
        not sources
        or sources[0]["start_ms"] != item["start_ms"]
        or sources[-1]["end_ms"] != item["end_ms"]
        or left >= right
    ):
        raise Excluded
    return left, right


def _path(store, item):
    hid = item["id"]
    day = date.fromisoformat(item["day"]).isoformat()
    root = (store.root / "highlights").resolve()
    path = root / day / (hid + ".wav")
    if (
        day != item["day"]
        or not hid
        or "/" in hid
        or "\\" in hid
        or not root.is_relative_to(store.root.resolve())
        or path.resolve() != path
        or not path.is_file()
    ):
        raise Excluded
    return path


def _payload(path, item, start, end):
    """Rebuild a minimal PCM WAV in memory. No hidden samples or metadata."""
    samples = audio.SAMPLES_PER_MS
    with wave.open(str(path), "rb") as src:
        n = src.getnframes()
        rounding = item["duration_ms"] * samples - n
        if src.getparams()[:3] != (
            1,
            2,
            audio.RATE,
        ) or not 0 <= rounding < samples * len(item["sources"]):
            raise Excluded
        first = start * samples
        stop = min(end * samples, n)
        # With a stitched WAV, each prior source can be shorter by a fraction
        # of a millisecond. Trim that possible rounding error at the far edge.
        if end < item["duration_ms"]:
            stop -= rounding
        if first >= stop:
            raise Excluded
        src.setpos(first)
        frames = src.readframes(stop - first)
        if len(frames) != 2 * (stop - first):
            raise Excluded
    output = io.BytesIO()
    with wave.open(output, "wb") as dest:
        dest.setparams((1, 2, audio.RATE, 0, "NONE", ""))
        dest.writeframes(frames)
    return output.getvalue()


def _validate(db, item, limits):
    current = _source(db, item["id"])
    if item != current or _bounds(db, current) != limits:
        raise Excluded


def _save(db, hid, old, state, error="", result=None):
    values = [state, error]
    field = ""
    if result is not None:
        field = ",result=?"
        values.append(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    db.execute(
        f"""UPDATE refinements SET state=?,error=?{field}
                    WHERE kind='highlight' AND target=? AND state=?""",
        (*values, hid, old),
    )


def _submit(store, hid):
    with store.db() as db:
        item = _source(db, hid)
        limits = _bounds(db, item)
    path = _path(store, item)
    payload = _payload(path, item, *limits)
    key = store.config()["DASHSCOPE_API_KEY"]
    if not key:
        raise cloud.CloudError("尚未配置百炼语音密钥。")
    with store.db() as db:
        _validate(db, item, limits)
    lines = cloud.transcribe(payload, key)
    left, right = limits
    segments = []
    for line in lines:
        a = left + line["start_ms"]
        b = min(right, left + line["end_ms"])
        if left <= a < b and line["text"].strip():
            segments.append(
                {
                    "text": line["text"],
                    "speaker": line.get("speaker", "未确认"),
                    "audio_start_ms": a,
                    "audio_end_ms": b,
                }
            )
    if not segments:
        raise cloud.CloudError("本次高光未识别到有效人声，已保留原稿。")
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        _validate(db, item, limits)
        _save(
            db, hid, "working", LOCAL, result={"bounds": limits, "segments": segments}
        )


def _local(store, hid, saved):
    with store.db() as db:
        item = _source(db, hid)
        limits = _bounds(db, item)
    if isinstance(saved, list):
        segments = [
            {
                "text": s["text"],
                "speaker": "未确认",
                "audio_start_ms": s["start_ms"] - item["start_ms"],
                "audio_end_ms": s["end_ms"] - item["start_ms"],
            }
            for s in saved
        ]
        saved = {"bounds": limits, "segments": segments}
    if tuple(saved["bounds"]) != limits:
        raise Excluded
    segments = saved["segments"]
    if not segments or not all(
        limits[0] <= s["audio_start_ms"] < s["audio_end_ms"] <= limits[1]
        for s in segments
    ):
        raise Excluded
    features = highlight_voices.prepare(_path(store, item), segments)
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        _validate(db, item, limits)
        saved["lines"] = highlight_voices.resolve(db, item, segments, features)
        _save(db, hid, MATCHING, "done", result=saved)


def run_one(store):
    if not enabled():
        return False
    with store.db() as db:
        job = db.execute(
            """SELECT target,state,result FROM refinements WHERE kind='highlight'
               AND state IN ('auto_queued','local_queued')
               ORDER BY CASE WHEN state='local_queued' THEN 0 ELSE 1 END,rowid LIMIT 1"""
        ).fetchone()
        if not job:
            return False
        hid, old, raw = job
        local = old == LOCAL
        active = MATCHING if local else "working"
        if not db.execute(
            """UPDATE refinements SET state=?
            WHERE kind='highlight' AND target=? AND state=?""",
            (active, hid, old),
        ).rowcount:
            return True
    try:
        if local:
            _local(store, hid, json.loads(raw))
        else:
            _submit(store, hid)
        return True
    except Excluded:
        state, why = BLOCKED, PROTECTED
    except Exception as exc:  # noqa: BLE001
        log.warning("高光处理失败，阶段 %s，异常类型 %s", active, type(exc).__name__)
        if local:
            state, why = MATCH_ERROR, "精转已保留，声纹匹配未完成，可仅重试本地匹配。"
        else:
            state, why = "error", "在线精转未完成，请先核对百炼用量，原稿已保留。"
    with store.db() as db:
        _save(db, hid, active, state, why)
    return True


def loop(store, stop):
    while not stop.is_set():
        try:
            if not run_one(store):
                stop.wait(3)
        except Exception as exc:  # noqa: BLE001
            log.warning("高光队列暂不可用，异常类型 %s", type(exc).__name__)
            stop.wait(10)


def install(app, store):
    @app.post("/api/highlight/{hid}/rematch")
    def rematch(hid: str, data: dict):
        if data.get("confirm") is not True or not enabled():
            raise HTTPException(400, "请先确认只重新匹配高光讲话人。")
        with store().db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                _bounds(db, _source(db, hid))
            except Excluded:
                raise HTTPException(409, PROTECTED) from None
            if not db.execute(
                """UPDATE refinements SET state='local_queued',error=''
                   WHERE kind='highlight' AND target=? AND state IN ('done','local_error')""",
                (hid,),
            ).rowcount:
                raise HTTPException(409, "没有已完成的高光精转可供匹配。")
        return {"ok": True}
