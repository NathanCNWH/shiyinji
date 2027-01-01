"""Bounded record views shared by the web client and the paired Android client."""

import hashlib
import time
from collections import defaultdict
from datetime import date, datetime

from fastapi import HTTPException, Query

from . import diary_ext, highlight_asr, local_asr, member_backfill, rerun, retention, review, speakers
from .store import TZ, bounds, now, providers

_VISIBLE = """
    l.id NOT IN (SELECT line_id FROM line_deletions)
    AND l.clip NOT IN (SELECT clip FROM clip_deletions)
"""
_CLIPS = """
    SELECT c.id,c.parent,c.start_ms,c.end_ms,c.done,c.original<>'' AS has_original,
           CASE WHEN t.clip IS NULL THEN 'qwen' ELSE 'local' END AS engine,
           COALESCE(j.state,'') AS speaker_state, COALESCE(j.error,'') AS speaker_error,
           r.name
    FROM clips c JOIN recordings r ON c.parent=r.id
    LEFT JOIN local_transcripts t ON t.clip=c.id
    LEFT JOIN speaker_jobs j ON j.clip=c.id
"""
_ACTIVE = {"working", "queued", "transcribing", "matching"}


def calendar(db):
    # Include dates on either side of a midnight boundary but never a skipped draft.
    return [
        row[0]
        for row in db.execute("""
        SELECT date(start_ms/1000,'unixepoch','+8 hours') AS day FROM recordings
        WHERE state<>'silent' AND (id NOT IN (SELECT parent FROM clips)
              OR id IN (SELECT parent FROM clips WHERE clean<>''))
        UNION SELECT date(start_ms/1000,'unixepoch','+8 hours') FROM clips WHERE clean<>''
        UNION SELECT date(l.start_ms/1000,'unixepoch','+8 hours')
              FROM lines l JOIN clips c ON l.clip=c.id WHERE c.clean<>''
        UNION SELECT day FROM highlights WHERE favorite=1 OR active=1
        ORDER BY day DESC
    """)
    ]


def clip_counts(db, lo, hi):
    """One grouped query, including the other side of cross-midnight clips."""
    return {
        row[0]: (row[1], row[2], row[3])
        for row in db.execute(
            """SELECT l.clip,COUNT(*),COUNT(CASE WHEN d.line_id IS NULL THEN 1 END),
                      COUNT(CASE WHEN d.line_id IS NULL AND l.start_ms>=? AND l.start_ms<? THEN 1 END)
               FROM lines l JOIN clips c ON c.id=l.clip
               LEFT JOIN line_deletions d ON l.id=d.line_id
               WHERE c.end_ms>? AND c.start_ms<? GROUP BY l.clip""",
            (lo, hi, lo, hi),
        )
    }


def _status(db, day):
    """Observe transitions without fetching conversation text or speaker vectors."""
    lo, hi = bounds(day)
    daily = db.execute("SELECT * FROM daily WHERE day=?", (day.isoformat(),)).fetchone()
    daily = dict(daily) if daily else {}
    activity = list(
        db.execute(
            """SELECT 'rec' AS category,state,COUNT(*),MAX(start_ms)
           FROM recordings WHERE (start_ms>=? AND start_ms<?)
           OR id IN (SELECT parent FROM clips WHERE end_ms>? AND start_ms<?)
           GROUP BY state
           UNION ALL SELECT 'speaker',j.state,COUNT(*),MAX(c.start_ms)
           FROM speaker_jobs j JOIN clips c ON j.clip=c.id
           WHERE c.end_ms>? AND c.start_ms<? GROUP BY j.state
           UNION ALL SELECT 'review',state,COUNT(*),0 FROM refinements
           WHERE state IN ('queued','working','auto_queued','local_queued','local_working') GROUP BY state
           ORDER BY 1,2""",
            (lo, hi, lo, hi, lo, hi),
        )
    )
    voice = local_asr.status()
    busy = daily.get("state") in _ACTIVE or any(
        x[1] in _ACTIVE or (
            highlight_asr.enabled() and x[1] in (highlight_asr.AUTO, highlight_asr.LOCAL, highlight_asr.MATCHING)
        ) for x in activity
    )
    counters = db.execute(
        """SELECT
           (SELECT COUNT(*) FROM clips WHERE end_ms>? AND start_ms<? AND done=1),
           (SELECT MAX(id) FROM lines WHERE start_ms>=? AND start_ms<?),
           (SELECT COUNT(*) FROM line_deletions),
           (SELECT COUNT(*) FROM clip_deletions x JOIN clips c ON c.id=x.clip
              WHERE x.deleted_at>? AND c.clean<>''),
           (SELECT COUNT(*) FROM highlights WHERE day=? AND active=1)""",
        (lo, hi, lo, hi, retention.cutoff(), day.isoformat()),
    ).fetchone()
    backfill = member_backfill.status(db)
    busy = busy or backfill["state"] in ("queued", "running")
    rerun_job = rerun.status(db, day)
    busy = busy or rerun_job["state"] in ("queued", "running")
    failed = []
    if any(r[0] == "rec" and r[1] == "error" for r in activity):
        failed = [
            dict(r)
            for r in db.execute(
                """SELECT r.id, MIN(c.start_ms) AS start_ms FROM recordings r
                   JOIN clips c ON c.parent=r.id
                   WHERE r.state='error' AND c.done=0 AND c.end_ms>? AND c.start_ms<?
                   AND c.id NOT IN (SELECT clip FROM clip_deletions)
                   GROUP BY r.id ORDER BY MIN(c.start_ms),r.id""",
                (lo, hi),
            )
        ]
    signature = (
        voice,
        daily,
        [tuple(r) for r in activity],
        tuple(counters),
        backfill["revision"],
        rerun_job["revision"],
        failed,
    )
    return {
        "day": day.isoformat(),
        "daily": daily,
        "busy": busy,
        "backfill": backfill,
        "auto_highlight_asr": highlight_asr.enabled(),
        "rerun": rerun_job,
        "voice_route": local_asr.route(),
        "voice_compute": voice,
        "revision": hashlib.sha256(repr(signature).encode()).hexdigest()[:20],
        "trash_count": counters[3],
        "highlight_count": counters[4],
        "failed_recordings": failed,
    }


def _range(offset, limit, total, position=None):
    if position is not None:
        offset = position // limit * limit
    elif offset >= total:
        offset = max(0, total - 1) // limit * limit
    return {
        "offset": offset,
        "limit": limit,
        "total": total,
        "has_more": offset + limit < total,
    }


def _index(db, day):
    """Only small scalar columns per record. No drafts, audio or per-item queries."""
    lo, hi = bounds(day)
    records = {
        r["id"]: dict(r)
        for r in db.execute(
            """SELECT id,name,start_ms,state,error,mode,raw_ms FROM recordings
               WHERE state<>'silent' AND ((start_ms>=? AND start_ms<?)
                  OR id IN (SELECT parent FROM clips WHERE end_ms>? AND start_ms<?))
               ORDER BY start_ms,id""",
            (lo, hi, lo, hi),
        )
    }
    counts = clip_counts(db, lo, hi)
    groups = speakers._groups(db, day.isoformat())
    removed = {
        row[0]
        for row in db.execute(
            """SELECT d.clip FROM clip_deletions d JOIN clips c ON c.id=d.clip
           WHERE c.end_ms>? AND c.start_ms<?""",
            (lo, hi),
        )
    }
    parents, result, sessions = set(), [], defaultdict(list)
    for raw in db.execute(
        _CLIPS + """ WHERE c.end_ms>? AND c.start_ms<? ORDER BY c.start_ms,c.id""",
        (lo, hi),
    ):
        c = dict(raw)
        parents.add(c["parent"])
        if c["parent"] not in records or c["id"] in removed:
            continue
        count, visible, here = counts.get(c["id"], (0, 0, 0))
        if count and not visible:
            continue
        session = day.isoformat() + "/" + groups.get(c["id"], [c["id"]])[0]
        members = sessions[session]
        members.append(c)
        c.update(
            line_count=visible,
            visible_line_count=visible,
            day_line_count=here,
            session_id=session,
            session_index=len(members),
            preview="",
            speakers=[],
            match_line_id=None,
            removed_at=None,
        )
        result.append((c["start_ms"], c["id"], records[c["parent"]], c))
    for number, parts in enumerate(sessions.values(), 1):
        for c in parts:
            c.update(session_size=len(parts), session_number=number)
    for rid, rec in records.items():
        if rid not in parents:
            result.append((rec["start_ms"], rid, rec, None))
    result.sort(key=lambda x: x[:2])
    return result, len(sessions)


def _header(db, store, day, index, session_count):
    lo, hi = bounds(day)
    cfg = store.config()
    status = _status(db, day)
    hidden = db.execute(
        """SELECT COUNT(*) FROM line_deletions d JOIN lines l ON l.id=d.line_id
           WHERE d.deleted_at>0 AND l.start_ms>=? AND l.start_ms<? AND l.clip NOT IN (SELECT clip FROM clip_deletions)""",
        (lo, hi),
    ).fetchone()[0]
    return dict(
        status,
        paged=True,
        lan=bool(store.lan_host),
        today=now().date().isoformat(),
        days=calendar(db),
        asr=local_asr.configured(),
        cloud_asr=bool(cfg["DASHSCOPE_API_KEY"]),
        family=True,
        speaker_ready=speakers.available(),
        llm=all(providers(cfg)[0]),
        clip_delete=True,
        preferences=diary_ext.preferences(db),
        hidden_count=hidden,
        recordings=[],
        clips=[],
        lines=[],
        hidden=[],
        hidden_clips=[],
        highlights=[],
        recording_count=len({item[2]["id"] for item in index}),
        session_count=session_count,
        line_count=sum(c["day_line_count"] for *_, c in index if c),
        duration_ms=sum(
            min(c["end_ms"], hi) - max(c["start_ms"], lo) for *_, c in index if c
        ),
    )


def summary(store, day):
    with store.db() as db:
        result = _header(db, store, day, *_index(db, day))
        result["highlights"] = [
            dict(r)
            for r in db.execute(
                "SELECT * FROM highlights WHERE day=? AND (favorite=1 OR active=1) ORDER BY start_ms,id",
                (day.isoformat(),),
            )
        ]
        review.decorate(db, [], result["highlights"])
        from .highlights import decorate as decorate_highlights

        decorate_highlights(db, result["highlights"])
    diary_ext.waveforms(store, result["highlights"])
    return result


def _when(ms):
    return datetime.fromtimestamp(ms / 1000, TZ).strftime("%H:%M:%S")


def _previews(db, day, items, query=""):
    """Use actual edited text and displayed speakers. Search all visible rows only on request."""
    clips = {c["id"]: c for *_, c in items if c}
    if not clips:
        return
    lo, hi = bounds(day)
    params = [lo, hi]
    scope = ""
    if not query:
        marks = ",".join("?" for _ in clips)
        scope = f" AND l.clip IN ({marks})"
        params.extend(clips)
    rows = db.execute(
        f"""SELECT l.clip,l.id,l.start_ms,l.end_ms,COALESCE(v.text,l.text) AS body,
                   l.speaker,f.line_id,f.number,m.label,fm.name AS member_name
            FROM lines l
            LEFT JOIN line_text_versions v ON v.line_id=l.id
              AND v.version=(SELECT MAX(vv.version) FROM line_text_versions vv WHERE vv.line_id=l.id)
            LEFT JOIN speaker_features f ON f.line_id=l.id
            LEFT JOIN speaker_manual m ON m.line_id=l.id
            LEFT JOIN member_samples a ON a.line_id=l.id
            LEFT JOIN member_matches b ON b.line_id=l.id
            LEFT JOIN family_members fm ON fm.id=COALESCE(a.member_id,b.member_id)
              AND (a.line_id IS NOT NULL OR fm.enabled=1)
            WHERE l.start_ms>=? AND l.start_ms<? AND {_VISIBLE} {scope}
            ORDER BY l.start_ms,l.id""",
        params,
    )
    for row in rows:
        c = clips.get(row["clip"])
        if c is None:
            continue
        who = row["label"] or row["member_name"]
        if not who:
            if row["number"]:
                who = f"讲话人 {row['number']}"
            elif row["line_id"] is None and row["speaker"] not in ("未确认", "未知"):
                who = row["speaker"]
        if who and who not in c["speakers"] and len(c["speakers"]) < 3:
            c["speakers"].append(who)
        body = row["body"]
        if not c["preview"]:
            c["preview"] = body[:80]
        if query and c["match_line_id"] is None:
            pos = body.casefold().find(query)
            if (
                pos >= 0
                or query in (who or "待确认").casefold()
                or query in _when(row["start_ms"])
                or query in _when(row["end_ms"])
            ):
                c["match_line_id"] = row["id"]
                start = max(0, pos - 20)
                c["preview"] = ("…" if start else "") + body[
                    start : start + max(80, len(query) + 20)
                ]


def _matches(item, query):
    stamp, _, rec, c = item
    if not query or query in rec["name"].casefold() or query in _when(stamp):
        return True
    return bool(c and (c["match_line_id"] is not None or query in _when(c["end_ms"])))


def _records(db, store, day, offset, limit, q, target_clip, target_line):
    items, session_count = _index(db, day)
    result = _header(db, store, day, items, session_count)
    query = q.strip().casefold()
    if query:
        _previews(db, day, items, query)
        items = [item for item in items if _matches(item, query)]
    if target_line is not None:
        target = db.execute(
            f"SELECT l.clip FROM lines l WHERE l.id=? AND l.start_ms>=? AND l.start_ms<? AND {_VISIBLE}",
            (target_line, *bounds(day)),
        ).fetchone()
        if target:
            target_clip = target[0]
        else:
            target_line = None
    position = next(
        (i for i, (_, cid, _, c) in enumerate(items) if c and cid == target_clip), None
    )
    result.update(_range(offset, limit, len(items), position))
    if position is not None:
        result.update(target_clip=target_clip, target_line=target_line)
    page = items[result["offset"] : result["offset"] + limit]
    if not query:
        _previews(db, day, page)
    result["recordings"] = list({r["id"]: r for _, _, r, _ in page}.values())
    result["clips"] = [c for *_, c in page if c]
    review.decorate(db, result["clips"], [], summary=True)
    return result


def _details(db, day, cid, offset, limit, target_line):
    lo, hi = bounds(day)
    row = db.execute(
        _CLIPS
        + """ WHERE c.id=? AND c.start_ms<? AND c.end_ms>?
        AND c.id NOT IN (SELECT clip FROM clip_deletions)""",
        (cid, hi, lo),
    ).fetchone()
    if not row:
        raise HTTPException(404, "没有找到这段录音。")
    c = dict(row)
    count = db.execute(
        """SELECT COUNT(*) FROM lines l WHERE l.clip=?
           AND l.id NOT IN (SELECT line_id FROM line_deletions)""",
        (cid,),
    ).fetchone()[0]
    scope = (
        f"FROM lines l WHERE l.clip=? AND l.start_ms>=? AND l.start_ms<? AND {_VISIBLE}"
    )
    params = (cid, lo, hi)
    total = db.execute("SELECT COUNT(*) " + scope, params).fetchone()[0]
    position = None
    if target_line is not None:
        target = db.execute(
            "SELECT l.start_ms " + scope + " AND l.id=?", (*params, target_line)
        ).fetchone()
        if target:
            position = db.execute(
                "SELECT COUNT(*) "
                + scope
                + " AND (l.start_ms<? OR (l.start_ms=? AND l.id<?))",
                (*params, target[0], target[0], target_line),
            ).fetchone()[0]
    page = _range(offset, limit, total, position)
    lines = [
        dict(r)
        for r in db.execute(
            "SELECT l.* " + scope + " ORDER BY l.start_ms,l.id LIMIT ? OFFSET ?",
            (*params, limit, page["offset"]),
        )
    ]
    review.decorate_lines(db, lines)
    speakers.annotate(db, lines)
    c.update(
        line_count=count,
        visible_line_count=count,
        day_line_count=total,
        session_id=lines[0]["session_id"] if lines else day.isoformat() + "/" + cid,
    )
    review.decorate(db, [c], [])
    return dict(page, clip=c, lines=lines, day=day.isoformat())


def _removed(db, store, day, offset, limit, whole):
    result = _header(db, store, day, *_index(db, day))
    if not whole:
        page = _range(offset, limit, result["hidden_count"])
        result.update(page)
        result["hidden"] = [
            dict(r)
            for r in db.execute(
                """SELECT l.id,l.clip,l.start_ms,l.end_ms,l.speaker,l.text,d.deleted_at
               FROM line_deletions d JOIN lines l ON l.id=d.line_id
               WHERE d.deleted_at>0 AND l.start_ms>=? AND l.start_ms<? AND l.clip NOT IN (SELECT clip FROM clip_deletions)
               ORDER BY d.deleted_at DESC,l.id DESC LIMIT ? OFFSET ?""",
                (*bounds(day), limit, page["offset"]),
            )
        ]
        review.effective_texts(db, result["hidden"])
        return result
    ts = int(time.time())
    page = _range(offset, limit, result["trash_count"])
    result.update(page)
    removed = [
        dict(r)
        for r in db.execute(
            """SELECT c.id,c.parent,c.start_ms,c.end_ms,r.name,c.done,
                  c.original<>'' AS has_original,x.deleted_at
           FROM clip_deletions x JOIN clips c ON c.id=x.clip
           JOIN recordings r ON r.id=c.parent
           WHERE x.deleted_at>? AND c.clean<>''
           ORDER BY x.deleted_at DESC,c.id DESC LIMIT ? OFFSET ?""",
            (retention.cutoff(ts), limit, page["offset"]),
        )
    ]
    if removed:
        ids = [c["id"] for c in removed]
        marks = ",".join("?" for _ in ids)
        counts = dict(
            db.execute(
                f"""SELECT clip,COUNT(*) FROM lines
               WHERE clip IN ({marks}) AND id NOT IN (SELECT line_id FROM line_deletions)
               GROUP BY clip""",
                ids,
            )
        )
        for c in removed:
            expiry = retention.expires_at(c["deleted_at"])
            count = counts.get(c["id"], 0)
            c.update(
                line_count=count,
                visible_line_count=count,
                removed_at=c["deleted_at"],
                expires_at=expiry,
                remaining_days=(expiry - ts + 86399) // 86400,
            )
    result["hidden_clips"] = removed
    return result


def install(app, store):
    from . import timeline

    timeline.install(app, store)

    @app.get("/api/records")
    def listing(
        day: date | None = None,
        offset: int = Query(0, ge=0),
        limit: int = Query(20, ge=1, le=50),
        q: str = Query("", max_length=100),
        target_clip: str | None = Query(None, max_length=100),
        target_line: int | None = Query(None, ge=1, le=9223372036854775807),
    ):
        st = store()
        with st.db() as db:
            return _records(
                db, st, day or now().date(), offset, limit, q, target_clip, target_line
            )

    @app.get("/api/records/lines")
    def details(
        clip: str = Query(min_length=1, max_length=100),
        day: date | None = None,
        offset: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=100),
        target_line: int | None = Query(None, ge=1, le=9223372036854775807),
    ):
        with store().db() as db:
            return _details(db, day or now().date(), clip, offset, limit, target_line)

    @app.get("/api/day/status")
    def status(day: date | None = None):
        with store().db() as db:
            return _status(db, day or now().date())

    @app.get("/api/hidden")
    def hidden(
        day: date | None = None,
        offset: int = Query(0, ge=0),
        limit: int = Query(20, ge=1, le=50),
    ):
        st = store()
        with st.db() as db:
            return _removed(db, st, day or now().date(), offset, limit, False)

    @app.get("/api/trash")
    def trash(
        day: date | None = None,
        offset: int = Query(0, ge=0),
        limit: int = Query(20, ge=1, le=50),
    ):
        st = store()
        with st.db() as db:
            return _removed(db, st, day or now().date(), offset, limit, True)
