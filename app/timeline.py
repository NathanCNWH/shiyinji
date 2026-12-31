"""One global sentence timeline per Beijing day, shared by browser and phone."""

import hashlib
from collections import defaultdict
from datetime import date
from typing import Literal

from fastapi import HTTPException, Query

from . import highlights, members, records, review, speakers
from .store import bounds, day_of, now


# Small per-user choices share the existing metadata store. No audio, transcript,
# embedding or second copy of a highlight is stored here.
def _mark_key(day, lid):
    return f"mark:{day}:{lid}"


def _day_index(db, day, clips, search):
    lo, hi = bounds(day)
    # Never transfer the entire day's transcripts to the client or hydrate all
    # sentence details just to decide which 100 belong to a page.
    body = "COALESCE(v.text,l.text)" if search else "NULL"
    records_by_clip = defaultdict(list)
    options = defaultdict(dict)
    rows = []
    for (
        lid,
        cid,
        start,
        end,
        initial,
        fid,
        number,
        label,
        member,
        version,
        text,
        removed,
    ) in db.execute(
        f"""SELECT l.id,l.clip,l.start_ms,l.end_ms,l.speaker,f.line_id,f.number,m.label,
                   fm.name,COALESCE(v.version,0),{body},d.line_id
             FROM lines l
             LEFT JOIN line_deletions d ON d.line_id=l.id
             LEFT JOIN speaker_features f ON f.line_id=l.id
             LEFT JOIN speaker_manual m ON m.line_id=l.id
             LEFT JOIN member_samples s ON s.line_id=l.id
             LEFT JOIN member_matches a ON a.line_id=l.id
             LEFT JOIN family_members fm ON fm.id=COALESCE(s.member_id,a.member_id)
                  AND (s.line_id IS NOT NULL OR fm.enabled=1)
             LEFT JOIN line_text_versions v ON v.line_id=l.id
                  AND v.version=(SELECT MAX(x.version) FROM line_text_versions x WHERE x.line_id=l.id)
             WHERE l.start_ms>=? AND l.start_ms<?
             ORDER BY l.start_ms,l.id""",
        (lo, hi),
    ):
        c = clips.get(cid)
        if not c:
            continue
        records_by_clip[cid].append({"id": lid, "removed": removed})
        if removed is not None:
            continue
        prior = "" if fid or initial in ("未确认", "未知") else initial
        base = label or (f"讲话人 {number}" if number else prior) or speakers.UNKNOWN
        if base not in (speakers.UNKNOWN, speakers.MULTIPLE):
            options[c["session_id"]][base] = None
        rows.append(
            (
                lid,
                cid,
                start,
                end,
                label or member or base,
                bool(label),
                bool(number or label),
                version,
                text,
            )
        )
    active = [
        dict(h)
        for h in db.execute(
            """SELECT id,clip,start_ms,end_ms,first_line,last_line FROM highlights
               WHERE active=1 AND day=?""",
            (day.isoformat(),),
        )
    ]
    highlights.decorate(db, active, dialogue=False)
    bright = {r["id"] for h in active for r in highlights.included(records_by_clip, h)}
    prefix = _mark_key(day, "")
    marks = {
        int(key[len(prefix) :])
        for (key,) in db.execute(
            "SELECT day FROM recap_cursor WHERE day LIKE ?", (prefix + "%",)
        )
        if key[len(prefix) :].isdigit()
    }
    return rows, options, bright, marks


def page(
    db,
    store,
    day,
    offset,
    limit,
    order,
    q,
    speaker,
    starred,
    target_line,
    target_clip,
    at_ms,
    last,
):
    items, sessions = records._index(db, day)
    out = records._header(db, store, day, items, sessions)
    lo, hi = bounds(day)
    files = {c["id"]: c for *_, c in items if c}
    parents = {rec["id"]: rec for _, _, rec, c in items}
    for n, c in enumerate(files.values(), 1):
        c["file_number"] = n
    term = q.strip().casefold()
    rows, options, bright, marks = _day_index(db, day, files, bool(term))
    names = {}
    chosen = []
    bins, high_bins = [0] * 96, [0] * 96
    signature = hashlib.sha256(
        repr((day.isoformat(), order, term, speaker, starred)).encode()
    )
    for row in rows:
        lid, cid, start, end, who, manual, linked, version, text = row
        c = files[cid]
        names[who] = None
        if speaker and who != speaker:
            continue
        if starred and lid not in bright and lid not in marks:
            continue
        if term and not (
            term in text.casefold()
            or term in who.casefold()
            or term in c["name"].casefold()
            or term in records._when(start)
            or term in records._when(end)
        ):
            continue
        chosen.append(row)
        bucket = (start - lo) // 900000
        bins[bucket] += 1
        if lid in bright or lid in marks:
            high_bins[bucket] += 1
        signature.update(
            repr(
                (lid, start, end, who, version, manual, lid in bright, lid in marks)
            ).encode()
        )
    if order == "desc":
        chosen.reverse()

    target = None
    if chosen:
        if last:
            target = len(chosen) - 1
        elif at_ms is not None:
            target = min(range(len(chosen)), key=lambda i: abs(chosen[i][2] - at_ms))
        elif target_line is not None:
            target = next(
                (i for i, r in enumerate(chosen) if r[0] == target_line), None
            )
        if target is None and target_clip is not None:
            target = next(
                (i for i, r in enumerate(chosen) if r[1] == target_clip), None
            )
    win = records._range(offset, limit, len(chosen), target)
    out.update(win)
    if target is not None:
        out.update(target_line=chosen[target][0], target_clip=chosen[target][1])

    lines = []
    page_clips = {}
    for i, row in enumerate(
        chosen[win["offset"] : win["offset"] + limit], win["offset"]
    ):
        lid, cid, start, end, who, manual, linked, version, _ = row
        c = files[cid]
        page_clips[cid] = c
        lines.append(
            dict(
                id=lid,
                clip=cid,
                start_ms=start,
                end_ms=end,
                file_start=i == 0 or cid != chosen[i - 1][1],
                file_number=c["file_number"],
                is_highlight=lid in bright,
                marked=lid in marks,
                speaker=who,
                speaker_manual=manual,
                speaker_linked=linked,
                session_id=c["session_id"],
                speaker_options=list(options[c["session_id"]]),
            )
        )
    review.decorate_lines(db, lines)
    members.annotate(db, lines)
    batch = list(page_clips.values())
    review.decorate(db, batch, [])
    for line in lines:
        c = files[line["clip"]]
        if not c["preview"]:
            c["preview"] = line["text"][:80]
        if line["speaker"] not in c["speakers"]:
            c["speakers"].append(line["speaker"])
    extra = [c for c in files.values() if not c["done"] or not c["line_count"]]
    ids = {c["parent"] for c in batch + extra}
    out.update(
        lines=lines,
        clips=batch,
        unlisted_clips=extra,
        recordings=[
            r
            for rid, r in parents.items()
            if rid in ids or r["state"] not in ("ready", "silent")
        ],
        bins=bins,
        highlight_bins=high_bins,
        speakers=list(names),
        order=order,
        timeline_revision=signature.hexdigest()[:20],
    )
    return out


def install(app, store):
    @app.get("/api/timeline")
    def timeline(
        day: date | None = None,
        offset: int = Query(0, ge=0, le=2**63 - 1),
        limit: int = Query(100, ge=1, le=100),
        order: Literal["asc", "desc"] = "asc",
        q: str = Query("", max_length=100),
        speaker: str = Query("", max_length=100),
        starred: bool = False,
        target_line: int | None = Query(None, ge=1, le=2**63 - 1),
        target_clip: str | None = Query(None, max_length=100),
        at_ms: int | None = Query(None, ge=0, le=2**63 - 1),
        last: bool = False,
    ):
        when = day or now().date()
        if when == date.max:
            raise HTTPException(400, "日期超出范围。")
        st = store()
        with st.db() as db:
            # Read a consistent snapshot, including file metadata and the
            # selected sentence details, without blocking recording uploads.
            if getattr(db, "engine", "sqlite") == "postgresql":
                db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            elif getattr(db, "engine", "sqlite") == "mysql":
                db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                db.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT")
            else:
                db.execute("BEGIN")
            return page(
                db,
                st,
                when,
                offset,
                limit,
                order,
                q,
                speaker,
                starred,
                target_line,
                target_clip,
                at_ms,
                last,
            )

    @app.post("/api/line/{lid}/mark")
    def mark(lid: int, data: dict):
        if type(data.get("marked")) is not bool or not 0 < lid < 2**63:
            raise HTTPException(400, "请选择标记或取消标记。")
        with store().db() as db:
            db.execute("BEGIN IMMEDIATE")
            r = db.execute(
                f"SELECT l.start_ms FROM lines l WHERE l.id=? AND {records._VISIBLE}",
                (lid,),
            ).fetchone()
            if not r:
                raise HTTPException(404, "找不到对应的句子。")
            key = _mark_key(day_of(r[0]), lid)
            if data["marked"]:
                db.execute(
                    "INSERT OR IGNORE INTO recap_cursor(day,stamp) VALUES(?,'1')",
                    (key,),
                )
            else:
                db.execute("DELETE FROM recap_cursor WHERE day=?", (key,))
        return {"ok": True, "marked": data["marked"]}

    @app.post("/api/highlight/{hid}/remove")
    def remove(hid: str, data: dict):
        if data.get("confirm") is not True or len(hid) > 100:
            raise HTTPException(400, "请确认从当日高光移除。")
        with store().db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM highlights WHERE id=?", (hid,)).fetchone():
                raise HTTPException(404, "找不到这条高光。")
            db.execute("UPDATE highlights SET active=0 WHERE id=?", (hid,))
            db.execute(
                "INSERT OR IGNORE INTO recap_cursor(day,stamp) VALUES(?,'1')",
                ("omit:" + hid,),
            )
        return {"ok": True}
