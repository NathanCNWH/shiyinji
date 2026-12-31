"""Durable day-scoped speaker reprocessing, one clip per idle review turn."""

import json
import logging
import secrets
from datetime import date

from fastapi import HTTPException

from . import remote_voice, speakers, turns
from .store import bounds

log = logging.getLogger("diary")
_ACTIVE = "rerun:active"
_PREFIX = "rerun:day:"
_METRICS = ("scanned", "splits", "added", "multiple", "matched", "protected", "skipped")


def available():
    return turns.enabled() and remote_voice.configured() and speakers.available()


def _active(db):
    row = db.execute(
        "SELECT stamp FROM recap_cursor WHERE day=?", (_ACTIVE,)
    ).fetchone()
    return row[0] if row else ""


def pending(db):
    return bool(_active(db))


def _get(db, day):
    row = db.execute(
        "SELECT stamp FROM recap_cursor WHERE day=?", (_PREFIX + day,)
    ).fetchone()
    return json.loads(row[0]) if row else None


def _save(db, task):
    task["revision"] = secrets.token_hex(10)
    db.execute(
        """INSERT INTO recap_cursor(day,stamp) VALUES(?,?)
           ON CONFLICT(day) DO UPDATE SET stamp=excluded.stamp""",
        (_PREFIX + task["day"], json.dumps(task, separators=(",", ":"))),
    )


def _public(task, day):
    result = dict.fromkeys(_METRICS, 0)
    result.update(
        available=available(),
        state="idle",
        day=day,
        revision="0",
        total=0,
        processed=0,
        failed=0,
    )
    if task:
        for key in ("day", "state", "revision", "total", *_METRICS):
            result[key] = task[key]
        result["processed"] = task["total"] - len(task["remaining"])
        result["failed"] = len(task["failures"])
    return result


def status(db, day):
    """While another date is busy, identify it instead of offering another run."""
    key = _active(db) or day.isoformat()
    return _public(_get(db, key), key)


def _targets(db, selected):
    lo, hi = bounds(selected)
    return [
        r[0]
        for r in db.execute(
            """SELECT c.id FROM clips c JOIN recordings r ON r.id=c.parent
               WHERE c.start_ms<? AND c.end_ms>? AND c.clean<>'' AND c.done=1
                 AND r.state='ready'
                 AND NOT EXISTS(SELECT 1 FROM clip_deletions d WHERE d.clip=c.id)
                 AND EXISTS(SELECT 1 FROM lines l WHERE l.clip=c.id
                     AND l.start_ms>=? AND l.start_ms<?
                     AND NOT EXISTS(SELECT 1 FROM line_deletions x WHERE x.line_id=l.id))
               ORDER BY c.start_ms,c.id""",
            (hi, lo, lo, hi),
        )
    ]


def schedule(store, day, *, retry=False):
    try:
        selected = date.fromisoformat(day)
        if selected == date.max or selected.isoformat() != day:
            raise ValueError
        bounds(selected)
    except (ValueError, TypeError, OverflowError, OSError):
        raise HTTPException(400, "请选择有效日期。") from None
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        active = _active(db)
        if active and active != day:
            raise HTTPException(409, f"{active} 的录音正在重跑，请等本次完成。")
        if active:
            return {"ok": True, "existing": True, "rerun": _public(_get(db, day), day)}
        if not available():
            raise HTTPException(409, "当前服务器未启用说话人分段或讲话人模型不可用。")
        if retry:
            task = _get(db, day)
            if not task or not task["failures"]:
                raise HTTPException(409, "当天没有待重试的录音。")
            task["remaining"] = task["failures"]
            task["failures"] = []
            task["state"] = "queued"
        else:
            ids = _targets(db, selected)
            if not ids:
                raise HTTPException(409, "当天没有已完成转写且可重跑的录音。")
            task = dict.fromkeys(_METRICS, 0)
            task.update(
                day=day, state="queued", total=len(ids), remaining=ids, failures=[]
            )
        _save(db, task)
        db.execute("INSERT INTO recap_cursor(day,stamp) VALUES(?,?)", (_ACTIVE, day))
        return {"ok": True, "existing": False, "rerun": _public(task, day)}


def install(app, store):
    @app.post("/api/day/{day}/rerun")
    def rerun(day: str, data: dict):
        if (
            data.get("confirm") is not True
            or set(data) - {"confirm", "retry"}
            or type(data.get("retry", False)) is not bool
        ):
            raise HTTPException(400, "请先确认重跑日期和范围。")
        return schedule(store(), day, retry=data.get("retry", False))


def _advance(db, task, stats):
    cid = task["remaining"].pop(0)
    if stats is None:
        task["failures"].append(cid)
    else:
        for key in _METRICS:
            task[key] += stats.get(key, 0)
    if task["remaining"]:
        task["state"] = "running"
    else:
        task["state"] = "error" if task["failures"] else "done"
        db.execute(
            "DELETE FROM recap_cursor WHERE day=? AND stamp=?", (_ACTIVE, task["day"])
        )
    _save(db, task)


def run_one(store):
    """No network during writes. Crash recovery continues at the first uncommitted clip."""
    with store.db() as db:
        day = _active(db)
        if not day:
            return False
        task = _get(db, day)
    from . import turn_reprocess

    cid = task["remaining"][0]
    revision = task["revision"]
    try:
        if not available():
            raise RuntimeError("speaker processing unavailable")
        with remote_voice.relay_client() as client:
            prepared = turn_reprocess.prepare(
                store, cid, *bounds(date.fromisoformat(day)), client=client
            )
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = _get(db, day)
            if _active(db) != day or current["revision"] != revision:
                return True
            stats = turn_reprocess.apply(db, prepared)
            _advance(db, current, stats)
    # Isolate a failed clip. Never log audio, credentials, text or response bodies.
    except Exception as exc:  # noqa: BLE001
        log.warning("录音重跑未完成，已保留该段，异常类型 %s", type(exc).__name__)
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = _get(db, day)
            if _active(db) == day and current["revision"] == revision:
                _advance(db, current, None)
    return True
