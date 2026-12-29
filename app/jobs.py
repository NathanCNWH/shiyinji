"""Run a single durable queue. Never use model-generated text as a quotation."""

import hashlib
import json
import logging
import re
import threading
import time
from datetime import date

from . import audio, cloud, diary_ext, local_asr, members, review, speakers
from .store import Store, bounds, day_of, now, providers

log = logging.getLogger("diary")


def plan_day(db, day, force=False, scheduled=False):
    if force:
        if not scheduled:
            # A manual request re-evaluates the day rather than a pending interval.
            db.execute(
                "DELETE FROM recap_cursor WHERE day=? AND NOT EXISTS(SELECT 1 FROM daily WHERE day=? AND state='working')",
                (day, day),
            )
        db.execute(
            """INSERT INTO daily(day,state) VALUES(?,'queued')
                      ON CONFLICT(day) DO UPDATE SET state='queued',error='' WHERE state!='working'""",
            (day,),
        )
    else:
        db.execute("INSERT OR IGNORE INTO daily(day,state) VALUES(?,'queued')", (day,))


def _cursor(db, day):
    value = db.execute("SELECT stamp FROM recap_cursor WHERE day=?", (day,)).fetchone()
    return json.loads(value["stamp"]) if value else {}


def _stamp(db, day, state):
    db.execute("DELETE FROM recap_cursor WHERE day=?", (day,))
    db.execute(
        "INSERT INTO recap_cursor(day,stamp) VALUES(?,?)",
        (day, json.dumps(state, separators=(",", ":"))),
    )


def enqueue_due(store):
    current = now()
    with store.db() as db:
        cfg = diary_ext.preferences(db)
        until = diary_ext.schedule_limit(cfg, current)
        legacy = not cfg["interval"] and cfg["times"] == ["07:00"]
        days = db.execute(
            """SELECT DISTINCT date(start_ms/1000,'unixepoch','+8 hours') AS day
             FROM lines WHERE start_ms<? AND id NOT IN (SELECT line_id FROM line_deletions) AND clip NOT IN (SELECT clip FROM clip_deletions)""",
            (until,),
        ).fetchall()
        for r in days:
            day = r["day"]
            d = db.execute("SELECT state FROM daily WHERE day=?", (day,)).fetchone()
            state = _cursor(db, day)
            if d and d["state"] in ("queued", "working"):
                continue
            if (
                d
                and d["state"] in ("error", "waiting")
                and state.get("until", 0) >= until
            ):
                # Do not retry a failed external request on every 20-second tick.
                continue
            if legacy:
                # Preserve previous-day scheduling and explicit daily reruns.
                if not d:
                    plan_day(db, day)
                continue
            if d and (
                state.get("slot", 0) >= until
                or (
                    not state
                    and day < day_of(until)
                    and d["state"] in ("ready", "empty")
                )
            ):
                continue
            # Completed days need no polling until an edit or a late upload invalidates them.
            if d and state.get("closed") and d["state"] in ("ready", "empty"):
                continue
            state["until"] = until
            _stamp(db, day, state)
            plan_day(db, day, True, scheduled=True)


def _delta(rows, state):
    grouped = {}
    for r in rows:
        grouped.setdefault(r["recording_id"], []).append(
            [r["id"], r["text"], r["speaker"]]
        )
    hashes = {
        k: hashlib.sha256(json.dumps(v, ensure_ascii=False).encode()).hexdigest()
        for k, v in grouped.items()
    }
    previous = state.get("done", {})
    return [
        r for r in rows if previous.get(r["recording_id"]) != hashes[r["recording_id"]]
    ], hashes


def _finish_window(db, day, state, hashes):
    if state.get("until"):
        slot = state["until"]
        _stamp(
            db,
            day,
            {
                "done": hashes,
                "slot": slot,
                "closed": slot >= bounds(date.fromisoformat(day))[1],
            },
        )
    else:
        _stamp(db, day, {"done": hashes})


def set_state(store, rid, state, error=""):
    with store.db() as db:
        db.execute(
            "UPDATE recordings SET state=?,error=? WHERE id=?", (state, error, rid)
        )


def process_recording(store, rec):
    rid = rec["id"]
    src = store.root / "inbox" / rid
    folder = store.root / "audio" / rid
    set_state(store, rid, "working")
    with store.db() as db:
        have = db.execute(
            "SELECT 1 FROM clips WHERE parent=? LIMIT 1", (rid,)
        ).fetchone()
    if not have:
        length = audio.duration_ms(src)
        if length > audio.MAX_MS:
            raise audio.AudioError("单个录音最长 24 小时。")
        with store.db() as db:
            phone = db.execute(
                "SELECT kind FROM incoming WHERE recording=?", (rid,)
            ).fetchone()
        # On-device segments already have pre/post roll. Do not cut them a second time.
        parts = (
            audio.process(src, folder, keep_full=True)
            if phone
            else audio.process(src, folder)
        )
        base = rec["start_ms"]
        with store.db() as db:
            db.execute("UPDATE recordings SET raw_ms=? WHERE id=?", (length, rid))
            for i, part in enumerate(parts):
                db.execute(
                    "INSERT INTO clips VALUES(?,?,?,?,?,?,0)",
                    (
                        f"{rid}-{i}",
                        rid,
                        base + part["start_ms"],
                        base + part["end_ms"],
                        part["original"],
                        part["clean"],
                    ),
                )
            if not parts:
                db.execute("UPDATE recordings SET state='silent' WHERE id=?", (rid,))
        if not parts:
            src.unlink(missing_ok=True)
            return
    # The import is a private temporary copy; never touch the user's own file.
    src.unlink(missing_ok=True)
    if not local_asr.available():
        set_state(store, rid, "waiting")
        return
    with store.db() as db:
        todo = db.execute(
            "SELECT * FROM clips WHERE parent=? AND done=0 ORDER BY start_ms", (rid,)
        ).fetchall()
    for part in todo:
        set_state(store, rid, "transcribing")
        sentences = local_asr.transcribe(folder / part["clean"])
        with store.db() as db:
            for date_key in {day_of(part["start_ms"]), day_of(part["end_ms"] - 1)}:
                db.execute(
                    "UPDATE daily SET state='queued' WHERE day=? AND state IN ('pending','partial')",
                    (date_key,),
                )
            for s in sentences:
                start = part["start_ms"] + s["start_ms"]
                end = min(part["end_ms"], part["start_ms"] + s["end_ms"])
                if start < part["start_ms"] or end <= start or not s["text"].strip():
                    continue
                db.execute(
                    "INSERT INTO lines(clip,start_ms,end_ms,speaker,text) VALUES(?,?,?,?,?)",
                    (part["id"], start, end, s["speaker"], s["text"]),
                )
                # Invalidate only this day, including late arrivals from a retry.
                db.execute(
                    "DELETE FROM daily WHERE day=? AND state NOT IN ('queued','working')",
                    (day_of(start),),
                )
            db.execute(
                "INSERT OR IGNORE INTO local_transcripts(clip) VALUES(?)", (part["id"],)
            )
            db.execute("UPDATE clips SET done=1 WHERE id=?", (part["id"],))
            if sentences:
                db.execute(
                    "INSERT OR IGNORE INTO speaker_jobs(clip,state) VALUES(?,'queued')",
                    (part["id"],),
                )
        if sentences:
            set_state(store, rid, "matching")
            review.match(store, part["id"])
    set_state(store, rid, "ready")


def _model_rows(rows, aliases):
    """Strip profile metadata before any provider call, including fallbacks.

    Mask literal occurrences of known names in the text as well. This does
    not anonymize arbitrary speech. Original quotes are read separately.
    """
    names = sorted({v for v in aliases if v}, key=lambda s: (-len(s), s))
    pattern = re.compile("|".join(map(re.escape, names))) if names else None
    tokens = {}

    def alias(name):
        return tokens.setdefault(name, f"人物{len(tokens) + 1}")

    items = []
    for r in rows:
        speaker = r["speaker"]
        if speaker not in ("未确认", "待确认", "未知", ""):
            speaker = alias(speaker)
        text = r["text"]
        if pattern:
            text = pattern.sub(lambda m: alias(m[0]), text)
        # Keep local keys solely for aliasing in cloud._chunks.
        items.append(
            {
                "id": r["id"],
                "recording_id": r["recording_id"],
                "start_ms": r["start_ms"],
                "end_ms": r["end_ms"],
                "session_id": r["session_id"],
                "speaker_linked": r["speaker_linked"],
                "speaker": speaker,
                "text": text,
            }
        )
    return items


def render_day(store, day):
    lo, hi = bounds(date.fromisoformat(day))
    with store.db() as db:
        state = _cursor(db, day)
        until = state.get("until", hi)
        incremental = bool(state.get("until"))
        completed = db.execute(
            "SELECT 1 FROM highlights WHERE day=? AND active=1 LIMIT 1", (day,)
        ).fetchone()
        rows = [
            dict(r)
            for r in db.execute(
                """SELECT id,clip AS recording_id,start_ms,end_ms,speaker,text
            FROM lines WHERE start_ms>=? AND start_ms<? AND end_ms<=?
            AND id NOT IN (SELECT line_id FROM line_deletions) AND clip NOT IN (SELECT clip FROM clip_deletions) ORDER BY start_ms,id""",
                (lo, hi, until if incremental else hi + 300000),
            )
        ]
        review.effective_texts(db, rows)
        speakers.annotate(db, rows)
        aliases = members.aliases(db)
        has_audio = db.execute(
            """SELECT 1 FROM clips c JOIN recordings r ON c.parent=r.id
                WHERE c.end_ms>? AND c.start_ms<? AND c.done=0 LIMIT 1""",
            (lo, hi),
        ).fetchone()
    changed, hashes = _delta(rows, state)
    if incremental:
        rows = changed
    main, second = providers(store.config())
    if not rows:
        with store.db() as db:
            _finish_window(db, day, state, hashes)
        return "pending" if has_audio else "ready" if completed else "empty"
    if not all(main):
        return "waiting"
    selected = cloud.pick(_model_rows(rows, aliases), main, second)
    by_id = {r["id"]: r for r in rows}
    assets = []
    clean_assets = []
    for choice in selected[:5]:
        a, b = by_id.get(choice["start_id"]), by_id.get(choice["end_id"])
        if (
            not a
            or not b
            or a["recording_id"] != b["recording_id"]
            or not 0 < b["end_ms"] - a["start_ms"] <= 90000
        ):
            raise cloud.CloudError("入选句子与原录音不匹配，请重新整理。")
        with store.db() as db:
            clip = db.execute(
                "SELECT * FROM clips WHERE id=?", (a["recording_id"],)
            ).fetchone()
        selection = [
            s
            for s in rows
            if s["recording_id"] == clip["id"]
            and (a["start_ms"], a["id"])
            <= (s["start_ms"], s["id"])
            <= (b["start_ms"], b["id"])
        ]
        quote = "\n".join(s["text"] for s in selection)
        ident = hashlib.sha256(
            f"{clip['id']}-{a['id']}-{b['id']}".encode()
        ).hexdigest()[:24]
        start = max(clip["start_ms"], a["start_ms"] - 2500)
        end = min(clip["end_ms"], max(s["end_ms"] for s in selection) + 3200)
        target = store.root / "highlights" / day / (ident + ".wav")
        if not target.exists():
            clean_assets.append((ident,))
            audio.cut(
                store.root / "audio" / clip["parent"] / clip["clean"],
                target,
                start - clip["start_ms"],
                end - clip["start_ms"],
            )
        assets.append(
            (
                ident,
                day,
                clip["id"],
                start,
                end,
                choice["title"],
                choice["category"],
                choice["reason"],
                quote,
                a["id"],
                b["id"],
            )
        )
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        # A sentence may have been hidden or revised during a long model request.
        actual = [
            dict(r)
            for r in db.execute(
                """SELECT id, text FROM lines WHERE start_ms>=? AND start_ms<?
                              AND id NOT IN (SELECT line_id FROM line_deletions) AND clip NOT IN (SELECT clip FROM clip_deletions)""",
                (lo, hi),
            )
        ]
        review.effective_texts(db, actual)
        current = {r["id"]: r["text"] for r in actual}
        if any(current.get(r["id"]) != r["text"] for r in rows):
            raise cloud.CloudError("整理时记录已更改，未写入旧结果。请重新整理。")
        _finish_window(db, day, state, hashes)
        if incremental:
            # Keep unrelated windows and saved favorites.
            db.executemany(
                "UPDATE highlights SET active=0 WHERE day=? AND clip=?",
                [(day, cid) for cid in {r["recording_id"] for r in rows}],
            )
        else:
            db.execute("UPDATE highlights SET active=0 WHERE day=?", (day,))
        db.executemany(
            """INSERT INTO highlights(id,day,clip,start_ms,end_ms,title,category,reason,quote,first_line,last_line)
          VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET active=1,
          title=excluded.title,category=excluded.category,reason=excluded.reason""",
            assets,
        )
        db.executemany(
            "INSERT OR IGNORE INTO clean_highlights(highlight) VALUES(?)", clean_assets
        )
        has_results = db.execute(
            "SELECT 1 FROM highlights WHERE day=? AND active=1 LIMIT 1", (day,)
        ).fetchone()
    return "partial" if has_audio else ("ready" if has_results else "empty")


def run_one(store):
    # Explicit requests must not sit behind an entire backlog of phone uploads.
    if review.run_one(store):
        return True
    with store.db() as db:
        rec = db.execute(
            "SELECT * FROM recordings WHERE state='queued' ORDER BY rowid LIMIT 1"
        ).fetchone()
        daily = db.execute(
            "SELECT day FROM daily WHERE state='queued' ORDER BY day LIMIT 1"
        ).fetchone()
    if not rec and not daily:
        return False
    state, error = "error", ""
    try:
        if rec:
            process_recording(store, rec)
            return True
        with store.db() as db:
            db.execute("UPDATE daily SET state='working' WHERE day=?", (daily["day"],))
        state = render_day(store, daily["day"])
    except (audio.AudioError, cloud.CloudError) as exc:
        error = str(exc)
    except Exception as exc:  # noqa: BLE001 - redact unknown provider errors and preserve the job
        log.warning("任务未完成，异常类型 %s", type(exc).__name__)
        error = "处理未完成，请检查空间和模型配置，再重试。"
    if rec:
        set_state(store, rec["id"], "error", error)
    else:
        with store.db() as db:
            db.execute(
                "UPDATE daily SET state=?,error=?,stamp=? WHERE day=?",
                (state, error, int(time.time()), daily["day"]),
            )
    return True


def loop(store: Store, stop: threading.Event):
    due = 0
    while not stop.is_set():
        try:
            if time.monotonic() >= due:
                enqueue_due(store)
                due = time.monotonic() + 20
            if not run_one(store):
                stop.wait(0.8)
        except Exception as e:  # noqa: BLE001 - the single background consumer must recover
            log.warning("任务轮询未完成，异常类型 %s", type(e).__name__)
            stop.wait(3)
