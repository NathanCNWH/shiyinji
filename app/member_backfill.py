"""Resumable, low-priority verification of automatic family assignments."""

import json
import logging
import secrets
from collections import defaultdict
from datetime import date

from . import speakers
from .store import bounds

# Non-date cursor key. Never persist a second copy of any audio, text or vectors.
_KEY = "members1"
_BATCH = 128
_ACTIVE = {"queued", "running"}
log = logging.getLogger("diary")


def _empty(state, day=""):
    return {
        "state": state,
        "scope": "day" if day else "all",
        "day": day,
        "scanned": 0,
        "matched": 0,
        "corrected": 0,
        "unchanged": 0,
        "revoked": 0,
        "feature_added": 0,
        "unavailable": 0,
        "total": 0,
        "insufficient_voice": 0,
        "uncertain": 0,
        "revision": "0",
        "cursor": 0,
        "ceiling": 0,
    }


def _read(db):
    row = db.execute("SELECT stamp FROM recap_cursor WHERE day=?", (_KEY,)).fetchone()
    if not row:
        return _empty("idle")
    saved = json.loads(row[0])
    if "scope" not in saved and saved["state"] in (*_ACTIVE, "error"):
        # Old cursors skipped existing automatic matches, including earlier IDs.
        return {**_empty("queued"), "revision": saved["revision"]}
    return {**_empty("idle"), **saved}


def _write(db, task):
    task["revision"] = secrets.token_hex(10)
    db.execute(
        """INSERT INTO recap_cursor(day,stamp) VALUES(?,?)
           ON CONFLICT(day) DO UPDATE SET stamp=excluded.stamp""",
        (_KEY, json.dumps(task, separators=(",", ":"))),
    )


def status(db):
    task = _read(db)
    task.pop("cursor")
    task.pop("ceiling")
    task["pending"] = max(0, task["total"] - task["scanned"])
    task["skipped"] = task["scanned"] - task["matched"]
    return task


def pending(db):
    """Use the worker's existing connection to avoid another connection while idle."""
    return _read(db)["state"] in _ACTIVE


def schedule(db, day=""):
    """Coalesce sample changes in the same transaction as the profile mutation."""
    from . import members

    if any(len(v) >= 2 for v in members.profiles(db).values()):
        state = "queued"
    elif db.execute("SELECT 1 FROM family_members WHERE enabled=1 LIMIT 1").fetchone():
        state = "insufficient"
    else:
        state = "idle"
    _write(db, _empty(state, day))


def initialize(store):
    """Check existing eligible members once on upgrade. Keep committed progress."""
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        task = _read(db)
        if task["revision"] == "0":
            schedule(db)
        elif task["state"] == "error":
            task["state"] = "running" if task["cursor"] else "queued"
            _write(db, task)


# Enrollment still depends on the audio vector. A diarization label can only
# veto conflicting predictions within one source window, never supply a name.
# A legacy name can survive on an old line with no stored speaker feature.
ELIGIBLE = """
    FROM lines l JOIN clips c ON c.id=l.clip
    LEFT JOIN speaker_features f ON f.line_id=l.id
    LEFT JOIN member_matches a ON a.line_id=l.id
    WHERE c.done=1
      AND (f.line_id IS NOT NULL OR l.speaker IN ('', '待确认', '未确认', '未知')
           OR l.speaker LIKE ? OR l.speaker LIKE ?)
      AND l.id NOT IN (SELECT line_id FROM speaker_manual)
      AND l.id NOT IN (SELECT line_id FROM member_samples)
      AND l.id NOT IN (SELECT line_id FROM member_exclusions)
      AND l.id NOT IN (SELECT line_id FROM line_deletions)
      AND l.clip NOT IN (SELECT clip FROM clip_deletions)
"""
_PREFIXES = ("讲话人 %", "说话人 %")
_FEATURES = (
    """SELECT l.id,f.voiced_ms,f.embedding,f.signature,a.member_id AS previous_id,
    l.clip,l.start_ms,l.end_ms,c.start_ms AS clip_start,c.end_ms AS clip_end """
    + ELIGIBLE
)


def candidates(db, suffix, params, *, recheck=False):
    new_only = "" if recheck else " AND a.line_id IS NULL"
    return db.execute(_FEATURES + new_only + suffix, (*_PREFIXES, *params)).fetchall()


def save_matches(db, rows):
    for i in range(0, len(rows), 400):
        batch = rows[i : i + 400]
        values = ",".join("(?,?)" for _ in batch)
        db.execute(
            f"""INSERT INTO member_matches(line_id,member_id) VALUES {values}
                ON CONFLICT(line_id) DO UPDATE SET member_id=excluded.member_id""",
            [item for pair in batch for item in pair],
        )


def _read_batch(db, task):
    scope = ""
    limits = ()
    if task["day"]:
        scope = " AND l.start_ms>=? AND l.start_ms<?"
        limits = bounds(date.fromisoformat(task["day"]))
    if task["state"] == "queued":
        task["ceiling"] = db.execute(
            "SELECT COALESCE(MAX(id),0) FROM lines"
        ).fetchone()[0]
        task["total"] = db.execute(
            "SELECT COUNT(*) " + ELIGIBLE + scope + " AND l.id<=?",
            (*_PREFIXES, *limits, task["ceiling"]),
        ).fetchone()[0]
    return candidates(
        db,
        scope + " AND l.id>? AND l.id<=? ORDER BY l.id LIMIT ?",
        (*limits, task["cursor"], task["ceiling"], _BATCH + 1),
        recheck=True,
    )


def _turn_context(db, rows):
    """Read other children of the same source, even on another page or day."""
    from . import turn_groups

    if not rows:
        return {}, [], {}
    evidence = turn_groups.evidence(db, {r["clip"] for r in rows})
    if not evidence:
        return {}, [], {}
    ids = {r["id"] for r in rows}
    wanted = {evidence[lid][:2] for lid in ids if lid in evidence}
    turns = {lid: e for lid, e in evidence.items() if e[:2] in wanted}
    peers, pinned = [], {}
    # Children can have widely separated IDs after a historical split. The
    # page's eligible rows already exclude manual corrections and samples.
    outside = sorted(turns.keys() - ids)
    for i in range(0, len(outside), 400):
        block = outside[i : i + 400]
        marks = ",".join("?" for _ in block)
        peers.extend(
            candidates(db, f" AND l.id IN ({marks}) ORDER BY l.id", block, recheck=True)
        )
        pinned.update(
            db.execute(
                f"""SELECT l.id,COALESCE(m.member_id,s.member_id)
                    FROM lines l LEFT JOIN manual_members m ON m.line_id=l.id
                    LEFT JOIN member_samples s ON s.line_id=l.id
                    WHERE l.id IN ({marks}) AND (m.member_id IS NOT NULL OR s.member_id IS NOT NULL)
                      AND l.id NOT IN (SELECT line_id FROM line_deletions)
                      AND l.clip NOT IN (SELECT clip FROM clip_deletions)""",
                block,
            )
        )
    return turns, peers, pinned


def _split_page(rows, turns, peers):
    """Group missing windows of at most one recording per background turn."""
    from . import members

    def group(row):
        lid = row["id"]
        return turns[lid][:2] if lid in turns else (None, lid)

    needed = defaultdict(dict)
    for row in rows[:_BATCH] + peers:
        if row["id"] in turns and turns[row["id"]][2] is None:
            continue
        if (
            row["embedding"] is None
            and members.MIN_VOICE_MS <= row["end_ms"] - row["start_ms"] <= 30000
            and row["clip_start"] <= row["start_ms"] < row["end_ms"] <= row["clip_end"]
        ):
            needed[group(row)][row["id"]] = row["signature"]
    missing = {}
    clip = None
    for index, row in enumerate(rows[:_BATCH]):
        if group(row) in needed:
            if clip is not None and clip != row["clip"]:
                return rows[:index], clip, missing
            clip = row["clip"]
            missing.update(needed[group(row)])
    return rows[:_BATCH], clip, missing


def _prepare(store, clip, missing):
    """Compute just the missing, eligible windows. Never re-cluster the session."""
    if not missing:
        return None, {}, set()
    if not speakers.available():
        return None, {}, set(missing)
    python, model = speakers._files()
    try:
        with store.db() as db:
            snapshot = speakers._snapshot(store, db, clip, model)
        path, version, windows = snapshot
        # A null embedding with this exact signature is a prior negative result.
        todo = [
            w
            for w in windows
            if w[0] in missing and missing[w[0]] != f"{version}:{w[1]}:{w[2]}"
        ]
        if not todo:
            return None, {}, set()
        features = speakers._extract(python, model, path, todo)
        added = {
            lid: {
                "signature": f"{version}:{start}:{end}",
                "voiced_ms": features[lid][0],
                "embedding": features[lid][1],
            }
            for lid, start, end in todo
        }
        return snapshot, added, set()
    except (OSError, ValueError):
        # An absent or broken source does not invalidate the rest of the scan.
        return None, {}, set(missing)


def _process(store, task, rows, profiles, page):
    from . import members

    # Do not hold the diary write lock during vector comparisons.
    usable = {mid for mid, voices in profiles.items() if len(voices) >= 2}
    batch, clip, missing, context = page
    turns, peers, pinned = context
    snapshot, added, unavailable = (
        _prepare(store, clip, missing) if usable else (None, {}, set())
    )
    # A source can straddle midnight. The other day's current assignment
    # cannot be changed by this job, so it remains a constraint.
    lo, hi = bounds(date.fromisoformat(task["day"])) if task["day"] else (None, None)
    held = dict(pinned)
    for peer in peers:
        outside = peer["id"] > task["ceiling"] or (
            lo is not None and not lo <= peer["start_ms"] < hi
        )
        if outside and peer["previous_id"] is not None:
            held[peer["id"]] = peer["previous_id"]
    scores = members._predictions(batch + peers, profiles, usable, turns, held, added)

    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        if _read(db)["revision"] != task["revision"]:
            return  # another sample change or batch won
        if not usable or profiles != members.profiles(db):
            # A refreshed model can invalidate samples via the database trigger.
            schedule(db)
            return
        if snapshot:
            try:
                if (
                    speakers._snapshot(store, db, clip, speakers._files()[1])
                    != snapshot
                ):
                    unavailable.update(added)
            except (OSError, ValueError):
                unavailable.update(added)
        if batch:
            # A user may have corrected, hidden, enrolled or removed this line
            # while scoring. Recheck eligibility and the exact input feature.
            original = {r["id"]: tuple(r) for r in batch}
            marks = ",".join("?" for _ in batch)
            current = candidates(db, f" AND l.id IN ({marks})", original, recheck=True)
            if _turn_context(db, current) != context or any(
                r["id"] in turns and tuple(r) != original[r["id"]] for r in current
            ):
                # A sibling changed while scoring. Retry with its current
                # feature and protection state before advancing the cursor.
                return
            unchecked = {turns[i][:2] for i in unavailable if i in turns}
            accepted, revoke = [], []
            for r in current:
                lid = r["id"]
                if tuple(r) != original[lid]:
                    continue
                if lid in unavailable or (lid in turns and turns[lid][:2] in unchecked):
                    task["unavailable"] += 1
                    continue
                mid, voiced = scores[lid]
                previous = r["previous_id"]
                if lid in added:
                    feature = added[lid]
                    db.execute(
                        """INSERT INTO speaker_features(line_id,signature,voiced_ms,embedding)
                           VALUES(?,?,?,?) ON CONFLICT(line_id) DO UPDATE SET
                           signature=excluded.signature,voiced_ms=excluded.voiced_ms,embedding=excluded.embedding""",
                        (
                            lid,
                            feature["signature"],
                            feature["voiced_ms"],
                            feature["embedding"],
                        ),
                    )
                    if feature["embedding"] is not None:
                        task["feature_added"] += 1
                if mid is None:
                    task["uncertain" if voiced else "insufficient_voice"] += 1
                    if previous is not None:
                        revoke.append((lid, previous))
                        task["revoked"] += 1
                else:
                    task["matched"] += 1
                    if mid == previous:
                        task["unchanged"] += 1
                    elif previous is not None:
                        task["corrected"] += 1
                    if mid != previous or lid in added:
                        accepted.append((lid, mid))
            db.executemany(
                "DELETE FROM member_matches WHERE line_id=? AND member_id=?", revoke
            )
            save_matches(db, accepted)
        task["scanned"] += len(batch)
        if batch:
            task["cursor"] = batch[-1]["id"]
        task["state"] = "running" if len(rows) > len(batch) else "done"
        if task["state"] == "done":
            # Visibility and corrections can change during a scan.
            task["total"] = task["scanned"]
        else:
            task["total"] = max(task["total"], task["scanned"] + 1)
        _write(db, task)


def run_batch(store):
    """Yield to foreground work after one page and at most one local extraction."""
    from . import members

    with store.db() as db:
        task = _read(db)
        if task["state"] not in _ACTIVE:
            return False
    try:
        with store.db() as db:
            profiles = members.profiles(db)
            rows = _read_batch(db, task)
            context = _turn_context(db, rows[:_BATCH])
            batch, clip, missing = _split_page(rows, *context[:2])
            if context[0] and len(batch) < min(_BATCH, len(rows)):
                context = _turn_context(db, batch)
        _process(store, task, rows, profiles, (batch, clip, missing, context))
        return True
    except Exception as exc:  # noqa: BLE001 - isolate failures without leaking private data
        log.warning("家庭成员补匹配中断，异常类型 %s", type(exc).__name__)
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            saved = _read(db)
            if saved["revision"] == task["revision"]:
                saved["state"] = "error"
                _write(db, saved)
        return False
