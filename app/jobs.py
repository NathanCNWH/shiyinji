"""Independent durable queues. Never use model-generated text as a quotation."""

import hashlib
import json
import logging
import re
import threading
import time
from datetime import date

from . import (
    audio,
    cloud,
    diary_ext,
    highlight_asr,
    highlights,
    local_asr,
    member_backfill,
    members,
    remote_voice,
    rerun,
    retention,
    review,
    speakers,
    turn_groups,
    turns,
)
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
        entry = [r["id"], r["text"], r["speaker"]]
        if r.get("member_role"):
            entry.append(r["member_role"])
        grouped.setdefault(r["recording_id"], []).append(entry)
    hashes = {
        k: hashlib.sha256(json.dumps(v, ensure_ascii=False).encode()).hexdigest()
        for k, v in grouped.items()
    }
    previous = state.get("done", {})
    changed = {
        cid
        for cid in previous.keys() | hashes.keys()
        if previous.get(cid) != hashes.get(cid)
    }
    return changed, hashes


def _finish_window(db, day, state, hashes, outcome, backlog):
    # A manual full-day request clears the cursor. Subsequent backlog catch-up
    # only sends changed clips and keeps the same cutoff, even across restarts.
    cursor = {"done": hashes}
    if state.get("until"):
        slot = state["until"]
        cursor.update(slot=slot, closed=slot >= bounds(date.fromisoformat(day))[1])
        if backlog:
            cursor["until"] = slot
    elif backlog:
        cursor["resume"] = True
    _stamp(db, day, cursor)
    db.execute(
        "UPDATE daily SET state=?,error='',stamp=? WHERE day=? AND state='working'",
        (outcome, int(time.time()), day),
    )
    return outcome


def set_state(store, rid, state, error=""):
    with store.db() as db:
        db.execute(
            "UPDATE recordings SET state=?,error=? WHERE id=?", (state, error, rid)
        )


def _draft_windows(part, sentences):
    """Validate the entire response before deciding whether audio may be skipped."""
    if not isinstance(sentences, list):
        raise cloud.CloudError("转写结果不完整，已保留音频，请重试。")
    windows = []
    for sentence in sentences:
        text = sentence["text"]
        start = part["start_ms"] + sentence["start_ms"]
        end = min(part["end_ms"], part["start_ms"] + sentence["end_ms"])
        if not isinstance(text, str) or start < part["start_ms"] or end <= start:
            raise cloud.CloudError("转写内容或时间与录音不符，已保留音频，请重试。")
        if any(ch.isalnum() for ch in text) and not retention.asr_artifact(text):
            windows.append((start, end, sentence["speaker"], text))
    return windows


def process_recording(store, rec, *, defer_speakers=False):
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
    if not remote_voice.enabled() and not local_asr.available():
        set_state(store, rid, "waiting")
        return
    with store.db() as db:
        todo = db.execute(
            "SELECT * FROM clips WHERE parent=? AND done=0 ORDER BY start_ms", (rid,)
        ).fetchall()
    for part in todo:
        set_state(store, rid, "transcribing")
        windows = _draft_windows(part, local_asr.transcribe(folder / part["clean"]))
        # Empty and filler-only drafts share the guarded path. A single real
        # answer or a system placeholder keeps the full source recording.
        skip_candidate = all(retention.filler(row[3]) for row in windows)
        proposals = (
            {}
            if skip_candidate
            else turns.refine(folder / part["clean"], part["start_ms"], windows)
        )
        with store.db() as db:
            # Serialize only the commit with the recap's last snapshot, never ASR.
            db.execute("BEGIN IMMEDIATE")
            for date_key in {day_of(part["start_ms"]), day_of(part["end_ms"] - 1)}:
                db.execute(
                    "UPDATE daily SET state='queued' WHERE day=? AND state IN ('pending','partial')",
                    (date_key,),
                )
            skipped = skip_candidate and retention.skip_empty(db, part["id"])
            if skipped:
                windows = []
            changed_days = set()
            groups = []
            for index, window in enumerate(windows):
                group = []
                for start, end, speaker, text, label in proposals.get(
                    index, [(*window, None)]
                ):
                    inserted = db.execute(
                        "INSERT INTO lines(clip,start_ms,end_ms,speaker,text) VALUES(?,?,?,?,?)",
                        (part["id"], start, end, speaker, text),
                    )
                    if index in proposals:
                        group.append((inserted.lastrowid, start, end, label))
                    if retention.placeholder(text) or retention.filler(text):
                        db.execute(
                            "INSERT INTO line_deletions(line_id,deleted_at) VALUES(?,?)",
                            (inserted.lastrowid, int(time.time())),
                        )
                        continue
                    changed_days.add(day_of(start))
                if group:
                    groups.append(group)
            if groups:
                turn_groups.save(db, part["id"], groups)
            for changed_day in changed_days:
                # New audio must not continuously retry a failed provider.
                db.execute(
                    "DELETE FROM daily WHERE day=? AND state IN ('ready','empty')",
                    (changed_day,),
                )
            # Existing first-pass marker differentiates diary drafts from legacy cloud trials.
            db.execute(
                "INSERT OR IGNORE INTO local_transcripts(clip) VALUES(?)", (part["id"],)
            )
            db.execute("UPDATE clips SET done=1 WHERE id=?", (part["id"],))
            if windows:
                db.execute(
                    "INSERT OR IGNORE INTO speaker_jobs(clip,state) VALUES(?,'queued')",
                    (part["id"],),
                )
        if skipped:
            # An ASR/transaction failure must never release the retry source.
            retention.purge_clip(store, part["id"])
        elif windows and not defer_speakers:
            set_state(store, rid, "matching")
            review.match(store, part["id"])
    with store.db() as db:
        retained = db.execute(
            """SELECT 1 FROM clips WHERE parent=? AND id NOT IN
               (SELECT clip FROM clip_deletions WHERE deleted_at=0) LIMIT 1""",
            (rid,),
        ).fetchone()
        db.execute(
            "UPDATE recordings SET state=?,error='' WHERE id=?",
            ("ready" if retained else "silent", rid),
        )


def _redactor(aliases):
    names = sorted({v for v in aliases if v}, key=lambda s: (-len(s), s))
    pattern = re.compile("|".join(map(re.escape, names))) if names else None
    tokens = {}

    def alias(name):
        return tokens.setdefault(name, f"人物{len(tokens) + 1}")

    def mask(text):
        return pattern.sub(lambda m: alias(m[0]), text) if pattern else text

    return alias, mask


def _model_rows(rows, aliases):
    """Strip profile metadata before any provider call, including fallbacks.

    Mask literal occurrences of known names in the text as well. This does
    not anonymize arbitrary speech. Original quotes are read separately.
    """
    alias, mask = _redactor(aliases)
    items = []
    for r in rows:
        speaker = r["speaker"]
        if speaker not in ("未确认", "待确认", "未知", "", speakers.MULTIPLE):
            speaker = alias(speaker)
        role = r.get("member_role")
        if r.get("member_id") and role and role in members.ROLES:
            speaker = f"{speaker}（{role}）"
        # Keep local keys solely for aliasing in cloud._chunks.
        items.append(
            {
                "id": r["id"],
                "recording_id": r["recording_id"],
                "dialogue_id": r.get("dialogue_id", r["recording_id"]),
                "start_ms": r["start_ms"],
                "end_ms": r["end_ms"],
                "session_id": r["session_id"],
                "speaker_linked": r["speaker_linked"],
                "speaker": speaker,
                "text": mask(r["text"]),
            }
        )
    return items


_WINDOW = """WHERE start_ms>=? AND start_ms<? AND end_ms<=?
    AND id NOT IN (SELECT line_id FROM line_deletions)
    AND clip NOT IN (SELECT clip FROM clip_deletions)"""


def render_day(store, day):
    lo, hi = bounds(date.fromisoformat(day))
    with store.db() as db:
        state = _cursor(db, day)
        until = state.get("until", hi + 300000)
        incremental = bool(state.get("until") or state.get("resume"))
        window = (lo, hi, until)
        rows = [
            dict(r)
            for r in db.execute(
                f"""SELECT id,clip AS recording_id,start_ms,end_ms,speaker,text
                    FROM lines {_WINDOW} ORDER BY start_ms,id""",
                window,
            )
        ]
        review.effective_texts(db, rows)
        speakers.annotate(db, rows)
        aliases = members.aliases(db)
        clips = highlights.timeline(db, rows, lo, hi)
        snapshot = {r["id"] for r in rows}
        changed, hashes = _delta(rows, state)
        known = []
        if incremental:
            rows, stale, previous = highlights.incremental(db, day, rows, changed)
            _, mask = _redactor(aliases)
            known = [
                dict(
                    start_ms=h["start_ms"],
                    **{key: mask(h[key]) for key in ("title", "category", "reason")},
                )
                for h in previous
            ]
    main, second = providers(store.config())
    if rows and not all(main):
        return "waiting"
    selected = (
        cloud.pick(_model_rows(rows, aliases), main, second, known) if rows else []
    )
    with (
        highlights.export(store, day, rows, clips, selected) as (
            assets,
            clean_assets,
            links,
        ),
        store.db() as db,
    ):
        db.execute("BEGIN IMMEDIATE")
        # A sentence may have been hidden or revised during a long model request.
        actual = [
            dict(r) for r in db.execute(f"SELECT id,text FROM lines {_WINDOW}", window)
        ]
        if rows:
            review.effective_texts(db, actual)
        current = {r["id"]: r["text"] for r in actual}
        if any(current.get(r["id"]) != r["text"] for r in rows):
            raise cloud.CloudError("整理时记录已更改，未写入旧结果。请重新整理。")
        if incremental:
            db.executemany("UPDATE highlights SET active=0 WHERE id=?", stale)
        else:
            db.execute("UPDATE highlights SET active=0 WHERE day=?", (day,))
        db.executemany(
            """INSERT INTO highlights(id,day,clip,start_ms,end_ms,title,category,reason,quote,first_line,last_line)
          VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET active=1,
          title=excluded.title,category=excluded.category,reason=excluded.reason,
          quote=excluded.quote""",
            assets,
        )
        db.executemany(
            "INSERT OR IGNORE INTO clean_highlights(highlight) VALUES(?)", clean_assets
        )
        db.executemany(
            "INSERT OR IGNORE INTO recap_cursor(day,stamp) VALUES(?,?)", links
        )
        # An explicit removal wins even if a recap started before the click.
        db.executemany(
            """UPDATE highlights SET active=0 WHERE id=? AND EXISTS
               (SELECT 1 FROM recap_cursor WHERE day=?)""",
            [(a[0], "omit:" + a[0]) for a in assets],
        )
        has_results = db.execute(
            "SELECT 1 FROM highlights WHERE day=? AND active=1 LIMIT 1", (day,)
        ).fetchone()
        has_audio = db.execute(
            "SELECT 1 FROM clips WHERE end_ms>? AND start_ms<? AND done=0 LIMIT 1",
            (lo, min(hi, until)),
        ).fetchone()
        # An ASR commit during the external request must not be marked processed.
        if current.keys() - snapshot:
            outcome = "queued"
        elif has_audio:
            outcome = "partial" if rows else "pending"
        else:
            outcome = "ready" if has_results else "empty"
        # A queued inbox item may not have any clips yet.
        backlog = (
            outcome in ("pending", "partial", "queued")
            or db.execute(
                """SELECT 1 FROM recordings WHERE start_ms>=? AND start_ms<?
               AND state IN ('queued','working') LIMIT 1""",
                (lo, min(hi, until)),
            ).fetchone()
        )
        if outcome in ("ready", "empty"):
            highlight_asr.enqueue(db, day)
        return _finish_window(db, day, state, hashes, outcome, backlog)


def run_one(store, lane="all"):
    """One consumer per lane. A synchronous caller can drain all three in order."""
    if lane in ("review", "all") and review.run_one(store):
        return True
    if lane == "review":
        # Yield to explicit requests and new matches after every bounded page.
        return member_backfill.run_batch(store) or rerun.run_one(store)
    rec = daily = None
    with store.db() as db:
        if lane in ("voice", "all"):
            rec = db.execute(
                "SELECT * FROM recordings WHERE state='queued' ORDER BY rowid LIMIT 1"
            ).fetchone()
        if lane in ("daily", "all"):
            daily = db.execute(
                "SELECT day FROM daily WHERE state='queued' ORDER BY day LIMIT 1"
            ).fetchone()
        if not rec and not daily and (
            lane != "all" or not (member_backfill.pending(db) or rerun.pending(db))
        ):
            return False
    if rec and remote_voice.enabled() and not remote_voice.ready():
        # Leave the original in the inbox; no decoding, writes or fallback.
        # A blocked voice queue must still allow highlights for existing text.
        rec = None
    if not rec and not daily:
        return lane == "all" and (member_backfill.run_batch(store) or rerun.run_one(store))
    error = ""
    try:
        if rec:
            if lane == "voice":
                process_recording(store, rec, defer_speakers=True)
            else:
                process_recording(store, rec)
            return True
        with store.db() as db:
            if not db.execute(
                "UPDATE daily SET state='working' WHERE day=? AND state='queued'",
                (daily["day"],),
            ).rowcount:
                return False
        state = render_day(store, daily["day"])
        if state != "waiting":
            return True  # published in the transaction with its cursor and highlights
    except remote_voice.Unavailable:
        if not rec:
            raise
        set_state(store, rec["id"], "queued", "等待语音转发恢复后继续转写。")
        return False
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
                "UPDATE daily SET state=?,error=?,stamp=? WHERE day=? AND state='working'",
                (
                    "error" if error else "waiting",
                    error,
                    int(time.time()),
                    daily["day"],
                ),
            )
    return True


def loop(store: Store, stop: threading.Event, lane="all"):
    due = sweep = 0
    after = ""
    while not stop.is_set():
        if lane in ("review", "all") and time.monotonic() >= sweep:
            try:
                after = retention.purge_batch(store, after)
            except Exception as exc:  # noqa: BLE001 - cleanup cannot block incoming work
                log.warning("到期录音清理待重试，异常类型 %s", type(exc).__name__)
                after = ""
            sweep = time.monotonic() + (1 if after else 300)
        try:
            if lane in ("daily", "all") and time.monotonic() >= due:
                enqueue_due(store)
                due = time.monotonic() + 20
            if not run_one(store, lane):
                stop.wait(0.8)
        except Exception as e:  # noqa: BLE001 - each consumer must recover
            log.warning("任务轮询未完成，异常类型 %s", type(e).__name__)
            stop.wait(3)
