"""Handset resources shared with the web service. Never expose settings secrets."""

import array
import functools
import json
import math
import re
import sys
import time
import wave
from datetime import timedelta

from fastapi import HTTPException, Request

from . import devices, retention, review
from .store import bounds

SCHEMA = """
CREATE TABLE IF NOT EXISTS line_deletions(
 line_id INTEGER PRIMARY KEY REFERENCES lines(id) ON DELETE CASCADE, deleted_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS diary_preferences(
 id INTEGER PRIMARY KEY, interval_hours INTEGER NOT NULL,times_json TEXT NOT NULL,style TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS recap_cursor(day TEXT PRIMARY KEY, stamp TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS recorder_access(
 device TEXT PRIMARY KEY REFERENCES recorders(id) ON DELETE CASCADE, allowed INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS clip_deletions(clip TEXT PRIMARY KEY REFERENCES clips(id) ON DELETE CASCADE, deleted_at INTEGER NOT NULL);
"""
PREFIX = "/api/device/diary/"
# A paired recorder can never fetch API keys, re-pair other devices or edit access.
GET = re.compile(
    r"timeline|"
    r"(?:android/latest|day(?:/status)?|records(?:/lines)?|trash|hidden|members|handset|favorites|preferences|storage|audio/(?:line/[0-9]+|[a-f0-9-]+/(?:clean|highlight)))"
)
POST = re.compile(
    r"line/[0-9]+/mark|highlight/[a-f0-9]+/remove|refine/clip/[a-f0-9-]+|"
    r"members/rematch|day/\d{4}-\d\d-\d\d/rerun|"
    r"(?:clip/[a-f0-9-]+/(?:delete|restore)|retry/[a-f0-9]+|handset|preferences|storage(?:/check)?|day/\d{4}-\d\d-\d\d/run|line/[0-9]+/(?:text|speaker|delete|restore)|highlight/[a-f0-9]+/favorite|refine/(?:line/[0-9]+|highlight/[a-f0-9]+)|members(?:/[0-9]+(?:/delete|/samples(?:/[0-9]+/remove)?)?)?|speakers/[a-f0-9-]+)"
)


def authenticate(store, request, tail):
    if not (
        GET
        if request.method == "GET"
        else POST
        if request.method == "POST"
        else re.compile("(?!)")
    ).fullmatch(tail):
        raise HTTPException(403, "该操作需要在服务器上完成。")
    bearer = request.headers.get("Authorization", "")
    token = bearer[7:] if bearer.startswith("Bearer ") else ""
    with store.db() as db:
        r = db.execute(
            """SELECT r.id,r.name,a.allowed FROM recorders r LEFT JOIN recorder_access a
                ON a.device=r.id WHERE r.digest=?""",
            (devices.digest(token),),
        ).fetchone()
    if not token or not r:
        raise HTTPException(401, "请重新配对设备。")
    # LAN mode already permits access from every device on the trusted network.
    if not (bool(store.lan_host) if r["allowed"] is None else r["allowed"]):
        raise HTTPException(403, "请在日记网页的手机录音列表中允许本机访问日记。")
    request.state.recorder = r["id"]


def preferences(db):
    row = db.execute("SELECT * FROM diary_preferences WHERE id=1").fetchone()
    if not row:
        return {"interval": 0, "times": ["07:00"], "style": "mix"}
    return {
        "interval": row["interval_hours"],
        "times": json.loads(row["times_json"]),
        "style": row["style"],
    }


def schedule_limit(config, current):
    """Most recent completed window, in Beijing time. Keep old 07:00/yesterday behavior."""
    hours = config["interval"]
    today = current.replace(hour=0, minute=0, second=0, microsecond=0)
    if hours:
        slot = today + timedelta(hours=(current.hour // hours) * hours)
        return int(slot.timestamp() * 1000)
    points = [
        today + timedelta(hours=int(v[:2]), minutes=int(v[3:])) for v in config["times"]
    ]
    slot = max(t if t <= current else t - timedelta(days=1) for t in points)
    if config["times"] == ["07:00"]:
        return bounds(slot.date())[0]
    return int(slot.timestamp() * 1000)


@functools.lru_cache(maxsize=512)
def _bars(path, stamp, size):
    del stamp, size
    with wave.open(path, "rb") as src:
        if (
            src.getnchannels() != 1
            or src.getsampwidth() != 2
            or not 0 < src.getnframes() <= 16000 * 120
        ):
            return []
        total = src.getnframes()
        levels = []
        for i in range(45):
            ns = total * (i + 1) // 45 - total * i // 45
            vals = array.array("h", src.readframes(ns))
            if sys.byteorder != "little":
                vals.byteswap()
            # Sample at fixed intervals within each window for lightweight phone lists.
            vals = vals[::8]
            levels.append(math.sqrt(sum(n * n for n in vals) / max(1, len(vals))))
    scale = max(max(levels), 1)
    return [round(x / scale, 3) for x in levels]


def waveforms(store, items):
    for h in items:
        try:
            path = store.root / "highlights" / h["day"] / (h["id"] + ".wav")
            stat = path.stat()
            h["peaks"] = _bars(str(path), stat.st_mtime_ns, stat.st_size)
        except (OSError, wave.Error, EOFError, ValueError):
            h["peaks"] = []


def install(app, store):
    @app.get("/api/handset")
    def handset(request: Request):
        did = getattr(request.state, "recorder", None)
        with store().db() as db:
            row = db.execute("SELECT name FROM recorders WHERE id=?", (did,)).fetchone()
            if not row:
                raise HTTPException(401, "请在手机里查看。")
            return {"name": row["name"], "preferences": preferences(db)}

    @app.post("/api/handset")
    def rename(request: Request, data: dict):
        did = getattr(request.state, "recorder", None)
        if not did:
            raise HTTPException(401, "请从已配对设备修改。")
        name = data.get("name")
        if (
            not isinstance(name, str)
            or not 0 < len(name.strip()) <= 32
            or not name.isprintable()
        ):
            raise HTTPException(400, "请填写不超过 32 字的设备名称。")
        with store().db() as db:
            db.execute("UPDATE recorders SET name=? WHERE id=?", (name.strip(), did))
        return {"ok": True}

    @app.post("/api/recorders/{did}/access")
    def access(did: str, data: dict):
        if type(data.get("allowed")) is not bool:
            raise HTTPException(400, "请检查授权状态。")
        with store().db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM recorders WHERE id=?", (did,)).fetchone():
                raise HTTPException(404, "设备不存在。")
            db.execute("DELETE FROM recorder_access WHERE device=?", (did,))
            db.execute(
                "INSERT INTO recorder_access(device,allowed) VALUES(?,?)",
                (did, int(data["allowed"])),
            )
        return {"ok": True}

    @app.get("/api/preferences")
    def read_prefs():
        with store().db() as db:
            return preferences(db)

    @app.post("/api/preferences")
    def update_prefs(data: dict):
        if not data or set(data) - {"interval", "times", "style"}:
            raise HTTPException(400, "未知设置项。")
        with store().db() as db:
            db.execute("BEGIN IMMEDIATE")
            pref = preferences(db)
            pref.update(data)
            interval, times, style = pref["interval"], pref["times"], pref["style"]
            if (
                type(interval) is not int
                or interval not in (0, 1, 3, 6, 12)
                or style not in ("mix", "green", "gold")
                or not isinstance(times, list)
                or not 1 <= len(times) <= 8
                or not all(
                    isinstance(t, str)
                    and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", t)
                    for t in times
                )
            ):
                raise HTTPException(400, "请选择有效的整理频率、北京时间和卡片样式。")
            db.execute("DELETE FROM diary_preferences WHERE id=1")
            db.execute(
                "INSERT INTO diary_preferences(id,interval_hours,times_json,style) VALUES(1,?,?,?)",
                (interval, json.dumps(sorted(set(times))), style),
            )
            return preferences(db)

    @app.get("/api/favorites")
    def favorites():
        with store().db() as db:
            items = [
                dict(h)
                for h in db.execute(
                    "SELECT * FROM highlights WHERE favorite=1 ORDER BY start_ms DESC"
                )
            ]
            review.decorate(db, [], items)
            from .highlights import decorate as decorate_highlights

            decorate_highlights(db, items)
        waveforms(store(), items)
        return {"highlights": items}

    def toggle(lid, body, hide):
        if body.get("confirm") is not True:
            raise HTTPException(400, "请确认这条记录。")
        if not 0 < lid < 2**63:
            raise HTTPException(400, "无效的语句编号。")
        with store().db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute(
                "SELECT 1 FROM lines WHERE id=? AND clip NOT IN (SELECT clip FROM clip_deletions)",
                (lid,),
            ).fetchone():
                raise HTTPException(404, "找不到语句。")
            if db.execute(
                "SELECT 1 FROM line_deletions WHERE line_id=? AND deleted_at=0",
                (lid,),
            ).fetchone():
                raise HTTPException(410, "这条无效转写已清理。")
            if hide:
                db.execute(
                    "INSERT OR IGNORE INTO line_deletions(line_id,deleted_at) VALUES(?,?)",
                    (lid, int(time.time())),
                )
                db.execute(
                    """UPDATE refinements SET state='error',error='该句已移除，任务已取消。'
                        WHERE kind='line' AND target=? AND state IN ('queued','working')""",
                    (str(lid),),
                )
            else:
                db.execute("DELETE FROM line_deletions WHERE line_id=?", (lid,))
        return {"ok": True}

    def toggle_clip(cid, body, hide):
        if body.get("confirm") is not True:
            raise HTTPException(400, "请确认选中的录音片段。")
        with store().db() as db:
            db.execute("BEGIN IMMEDIATE")
            clip = db.execute(
                """SELECT c.done,c.parent,c.clean,c.original,x.deleted_at
                   FROM clips c LEFT JOIN clip_deletions x ON x.clip=c.id
                   WHERE c.id=?""",
                (cid,),
            ).fetchone()
            if not clip:
                raise HTTPException(404, "找不到这段录音。")
            removed = clip["deleted_at"]
            if removed is not None and (removed == 0 or removed <= retention.cutoff()):
                raise HTTPException(410, "这段录音已过保留期，无法恢复。")
            if hide and not clip["done"]:
                raise HTTPException(409, "请等待这段录音处理完成后再移除。")
            # Pre-0.9 clients promise to retain the file indefinitely.
            if hide and (
                type(body.get("retention_days")) is not int
                or body["retention_days"] != 30
            ):
                raise HTTPException(
                    409,
                    "新版回收站将在 30 天后清理音频。请刷新网页或更新安卓应用后重新确认。",
                )
            if hide:
                # One tombstone per clip, separate from earlier per-sentence decisions.
                db.execute(
                    "INSERT OR IGNORE INTO clip_deletions(clip,deleted_at) VALUES(?,?)",
                    (cid, int(time.time())),
                )
                affected = [("clip", cid)]
                affected.extend(
                    ("line", str(r["id"]))
                    for r in db.execute("SELECT id FROM lines WHERE clip=?", (cid,))
                )
                db.executemany(
                    """UPDATE refinements SET state='error',error='所属片段已移除，未自动重试。'
                    WHERE kind=? AND target=? AND state IN ('queued','working')""",
                    affected,
                )
                db.execute(
                    "DELETE FROM speaker_jobs WHERE clip=? AND state='queued'", (cid,)
                )
                db.execute("DELETE FROM member_rematch WHERE clip=?", (cid,))
            elif removed is not None:
                if not retention.restorable(store().root, clip):
                    raise HTTPException(
                        409, "录音文件缺失或不可用，请检查存储后再恢复。"
                    )
                db.execute("DELETE FROM clip_deletions WHERE clip=?", (cid,))
        return {"ok": True}

    @app.post("/api/clip/{cid}/delete")
    def hide_clip(cid: str, data: dict):
        return toggle_clip(cid, data, True)

    @app.post("/api/clip/{cid}/restore")
    def restore_clip(cid: str, data: dict):
        return toggle_clip(cid, data, False)

    @app.post("/api/line/{lid}/delete")
    def hide(lid: int, data: dict):
        return toggle(lid, data, True)

    @app.post("/api/line/{lid}/restore")
    def restore(lid: int, data: dict):
        return toggle(lid, data, False)
