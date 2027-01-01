import hashlib
import hmac
import logging
import os
import secrets
import shutil
import threading
import time
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, Form, HTTPException, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.middleware.gzip import GZipMiddleware

from . import (
    cloud,
    compare,
    devices,
    diary_ext,
    highlight_asr,
    jobs,
    local_asr,
    member_backfill,
    members,
    playback,
    records,
    rerun,
    retention,
    review,
    speakers,
    storage,
    turns,
)
from .store import TZ, Store, bounds, day_of, now, providers

for logger in ("httpx", "httpcore"):
    logging.getLogger(logger).setLevel(logging.WARNING)

STATIC = Path(__file__).parent / "static"
MAX_BYTES = 1024**3


def fail(message, status=400):
    raise HTTPException(status, message)


def application(root=None, worker=True):
    @asynccontextmanager
    async def lifespan(app):
        state = app.state
        state.store = Store(Path(root or os.environ.get("DATA_DIR", "data")))
        state.sessions = {}
        state.attempts = {}
        event = threading.Event()
        threads = []
        if worker:
            retention.initialize(state.store)
            if os.getenv("DIARY_PURGE_ASR_ARTIFACTS") == "1":
                cleaned = retention.remove_artifacts(state.store)
                if not cleaned["initialized"]:
                    logging.getLogger("diary").info("异常初稿清理完成 %s",cleaned)
            member_backfill.initialize(state.store)
            highlight_asr.initialize(state.store)
            with state.store.db() as db:
                review.queue_previous_conversations(db)
            for lane in ("voice", "review", "daily"):
                thread = threading.Thread(
                    name=f"diary-{lane}",
                    target=jobs.loop,
                    args=(state.store, event, lane),
                    daemon=True,
                )
                thread.start()
                threads.append(thread)
            if highlight_asr.enabled():
                thread = threading.Thread(target=highlight_asr.loop,
                    args=(state.store,event),name="diary-highlight-asr",daemon=True)
                thread.start()
                threads.append(thread)
        try:
            yield
        finally:
            event.set()
            if worker:
                local_asr.shutdown()
            deadline = time.monotonic() + 4
            for thread in threads:
                thread.join(timeout=max(0, deadline - time.monotonic()))

    app = FastAPI(lifespan=lifespan, openapi_url=None, docs_url=None, redoc_url=None)
    app.add_middleware(GZipMiddleware, minimum_size=2048, compresslevel=3)
    lock = threading.Lock()

    def store():
        return app.state.store

    @app.exception_handler(RequestValidationError)
    async def invalid(req, exc):
        return JSONResponse({"detail": "请检查文件、录音日期或表单格式。"}, 422)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        lan = store().lan_host
        if lan and request.url.hostname not in {lan, "127.0.0.1", "localhost"}:
            return JSONResponse({"detail": "请使用家庭内网地址。"}, 403)
        mobile = path.startswith(diary_ext.PREFIX)
        if mobile:
            tail = path[len(diary_ext.PREFIX) :]
            try:
                await run_in_threadpool(diary_ext.authenticate, store(), request, tail)
            except HTTPException as err:
                return JSONResponse({"detail": err.detail}, err.status_code)
            request.scope["path"] = "/api/" + tail
            request.scope["raw_path"] = request.scope["path"].encode("ascii")
        if (
            not lan
            and path.startswith("/api/")
            and path not in ("/api/login", "/api/health")
            and not path.startswith("/api/device/")
            and app.state.sessions.get(request.cookies.get("voice_sid"), 0)
            < time.time()
        ):
            return JSONResponse({"detail": "请先输入家庭访问码。"}, 401)
        if request.method not in ("GET", "HEAD"):
            origin = request.headers.get("origin")
            if (
                path.startswith("/api/device/")
                and int(request.headers.get("content-length", "0")) > 41 * 1024 * 1024
            ):
                return JSONResponse({"detail": "片段过长"}, 413)
            if request.headers.get("x-diary") != "1" or (
                origin and urlsplit(origin).netloc != request.headers.get("host")
            ):
                return JSONResponse({"detail": "此请求来源未获允许。"}, 403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
        )
        return response

    @app.get("/")
    def home():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/api/health")
    def health():
        ff = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
        with store().db() as db:
            db.execute("SELECT 1")
        return JSONResponse(
            {
                "status": "ok" if ff else "missing_ffmpeg",
                "version": "0.17.1",
                "auto_highlight_asr": highlight_asr.enabled(),
                "speaker_turns": turns.enabled(),
                "voice_route": local_asr.route(),
                "voice_compute": local_asr.status(),
            },
            200 if ff else 503,
        )

    @app.post("/api/login")
    def login(data: dict, request: Request, response: Response):
        if store().lan_host:
            return {"ok": True}
        ip = request.client.host if request.client else ""
        with lock:
            n = time.time()
            recent = [x for x in app.state.attempts.get(ip, []) if x > n - 60]
            if len(recent) >= 10:
                fail("尝试过于频繁，一分钟后再试。", 429)
            if not hmac.compare_digest(
                str(data.get("key", "")).strip().encode(), store().auth.encode()
            ):
                app.state.attempts[ip] = recent + [n]
                fail("访问码不正确，请核对后再试。", 401)
            app.state.attempts.pop(ip, None)
            sid = secrets.token_urlsafe(32)
            app.state.sessions = {k: v for k, v in app.state.sessions.items() if v > n}
            app.state.sessions[sid] = n + 7 * 86400
        response.set_cookie(
            "voice_sid",
            sid,
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https",
            max_age=7 * 86400,
        )
        return {"ok": True}

    @app.post("/api/logout")
    def logout(request: Request, response: Response):
        app.state.sessions.pop(request.cookies.get("voice_sid"), None)
        response.delete_cookie("voice_sid")
        return {"ok": True}

    @app.get("/api/config")
    def read_config():
        cfg = store().config()
        return {
            "values": {
                k: (v if k.endswith(("_BASE_URL", "_MODEL")) else bool(v))
                for k, v in cfg.items()
            },
            "fixed": [k for k in cfg if os.getenv(k, "").strip()],
        }

    @app.post("/api/config")
    def update_config(data: dict):
        with lock:
            old = store().config()
            updates = {
                k: str(v).strip()
                for k, v in data.items()
                if k in old and v is not None and not os.getenv(k, "").strip()
            }
            if any(len(v) > 2048 or "\n" in v or "\r" in v for v in updates.values()):
                fail("配置内容过长或含有换行。")
            cfg = {**old, **updates}
            for pre in ("LLM_", "LLM_FALLBACK_"):
                url = cfg[pre + "BASE_URL"]
                if not url and not cfg[pre + "MODEL"] and not cfg[pre + "API_KEY"]:
                    continue
                try:
                    parsed = urlsplit(url)
                    valid = (
                        parsed.scheme in ("https", "http")
                        and parsed.hostname
                        and not parsed.query
                        and not parsed.fragment
                        and parsed.username is None
                    )
                except ValueError:
                    valid = False
                if not valid or not cfg[pre + "API_KEY"] or not cfg[pre + "MODEL"]:
                    fail("请补齐模型地址、模型 ID 和密钥，或整组留空。")
                if (
                    old[pre + "API_KEY"]
                    and old[pre + "BASE_URL"] != url
                    and not updates.get(pre + "API_KEY")
                ):
                    fail("更换服务地址需要重新输入对应的密钥。")
            if all(providers(cfg)[1]) and not all(providers(cfg)[0]):
                fail("请先设置主用文字模型。")
            store().save_config(updates)
        return {"ok": True}

    @app.post("/api/import")
    def upload(file: UploadFile, started: str = Form(), mode: str = Form("clean")):
        return ingest(file, started, mode)

    def ingest(file, started, mode, device=None):
        if mode != "clean":
            fail("新录音只存降噪版，请刷新后再导入。")
        try:
            dt = datetime.fromisoformat(started)
            if not 2000 <= dt.year <= 2099:
                raise ValueError
            if not dt.tzinfo:
                dt = dt.replace(tzinfo=TZ)
            ts = int(dt.timestamp() * 1000)
        except (ValueError, OverflowError):
            fail("录音时间无效。")
        name = (file.filename or "录音").replace("\\", "/").split("/")[-1][:180]
        rid = secrets.token_hex(12)
        folder = store().root / "inbox"
        tmp = folder / (rid + ".part")
        total = 0
        h = hashlib.sha256(f"{ts}:{mode}:".encode())
        if device:
            h.update(repr(device).encode())
        try:
            with tmp.open("xb") as output:
                while buf := file.file.read(1024**2):
                    total += len(buf)
                    if total > MAX_BYTES:
                        fail("单次导入不能超过 1 GB。", 413)
                    h.update(buf)
                    output.write(buf)
            if not total:
                fail("录音文件是空的。")
            with lock, store().db() as db:
                prev = db.execute(
                    "SELECT id FROM recordings WHERE fingerprint=?", (h.hexdigest(),)
                ).fetchone()
                if prev:
                    return {"id": prev[0], "day": day_of(ts), "duplicate": True}
                tmp.replace(folder / rid)
                db.execute(
                    "INSERT INTO recordings(id,name,start_ms,mode,state,created,fingerprint) VALUES(?,?,?,?,?,?,?)",
                    (rid, name, ts, mode, "queued", now().isoformat(), h.hexdigest()),
                )
                if device:
                    db.execute("INSERT INTO incoming VALUES(?,?,?,?)", (rid, *device))
                    db.execute(
                        "UPDATE recorders SET last_seen=? WHERE id=?",
                        (int(time.time()), device[0]),
                    )
            return {"id": rid, "day": day_of(ts), "duplicate": False}
        finally:
            tmp.unlink(missing_ok=True)

    @app.post("/api/retry/{rid}")
    def retry(rid: str):
        with store().db() as db:
            cur = db.execute(
                "UPDATE recordings SET state='queued',error='' WHERE id=? AND state IN ('error','waiting')",
                (rid,),
            )
            if not cur.rowcount:
                fail("任务不存在或正在处理中。", 409)
        return {"ok": True}

    @app.post("/api/day/{day}/run")
    def run(day: date):
        with store().db() as db:
            jobs.plan_day(db, day.isoformat(), True)
        return {"ok": True}

    @app.post("/api/highlight/{hid}/favorite")
    def favorite(hid: str, data: dict):
        if type(data.get("favorite")) != bool:
            fail("收藏参数无效。")
        with store().db() as db:
            if not db.execute(
                "UPDATE highlights SET favorite=? WHERE id=?",
                (int(data["favorite"]), hid),
            ).rowcount:
                fail("找不到这条高光。", 404)
        return {"ok": True}

    # The exact sentence preview takes precedence over the general clip route.
    review.install(app, store)
    highlight_asr.install(app, store)

    @app.get("/api/audio/{cid}/{mode}")
    def serve(
        cid: str,
        mode: str,
        request: Request,
        enhance: bool = False,
        format: Literal["wav", "mp3"] = "wav",
    ):
        with store().db() as db:
            if mode == "highlight":
                row = db.execute(
                    "SELECT day FROM highlights WHERE id=?", (cid,)
                ).fetchone()
                path = (
                    store().root / "highlights" / row["day"] / (cid + ".wav")
                    if row
                    else None
                )
            elif mode in ("original", "clean"):
                row = db.execute(
                    "SELECT * FROM clips WHERE id=? AND id NOT IN (SELECT clip FROM clip_deletions)",
                    (cid,),
                ).fetchone()
                path = (
                    store().root / "audio" / row["parent"] / row[mode]
                    if row and row[mode]
                    else None
                )
            else:
                path = None
        if not path or not path.is_file():
            fail("找不到对应音频。", 404)
        if mode == "clean" and (enhance or format == "mp3"):
            try:
                path = review._clean_path(store(), row)
            except cloud.CloudError:
                fail("找不到对应音频。", 404)
        return playback.listen(
            request, path, enhance=mode == "clean" and enhance, compact=format == "mp3"
        )

    @app.get("/api/day")
    def get_day(day: date | None = None, view: str = "full"):
        d = day or now().date()
        if view == "summary":
            return records.summary(store(), d)
        if view != "full":
            fail("不支持的日记视图。", 422)
        a, b = bounds(d)
        cfg = store().config()
        with store().db() as db:

            def rows(query, *args):
                return [dict(r) for r in db.execute(query, args)]

            days = records.calendar(db)
            recs = rows(
                """SELECT id,name,start_ms,state,error,mode,raw_ms FROM recordings
                WHERE (start_ms>=? AND start_ms<?) OR id IN (SELECT parent FROM clips WHERE end_ms>? AND start_ms<?)
                ORDER BY start_ms""",
                a,
                b,
                a,
                b,
            )
            clips = rows(
                """SELECT c.id,c.parent,c.start_ms,c.end_ms,c.done,c.original<>'' AS has_original,
                CASE WHEN t.clip IS NULL THEN 'qwen' ELSE 'local' END AS engine,
                COALESCE(j.state,'') AS speaker_state,COALESCE(j.error,'') AS speaker_error,
                x.deleted_at AS removed_at, c.clean<>'' AS has_file
                FROM clips c LEFT JOIN local_transcripts t ON t.clip=c.id
                LEFT JOIN speaker_jobs j ON j.clip=c.id LEFT JOIN clip_deletions x ON x.clip=c.id
                WHERE c.end_ms>? AND c.start_ms<? ORDER BY c.start_ms,c.id""",
                a,
                b,
            )
            # Bound by the exact recorded clip, independent of upload order or session grouping.
            names = {r["id"]: r["name"] for r in recs}
            groups = speakers._groups(db, d.isoformat())
            counts = records.clip_counts(db, a, b)
            cutoff = retention.cutoff()
            removed_parents = set()
            hidden_clips = []
            for c in clips:
                c["line_count"] = counts.get(c["id"], (0, 0, 0))[1]
                has_file = c.pop("has_file")
                c["visible_line_count"] = c["line_count"]
                c["session_id"] = (
                    d.isoformat() + "/" + groups.get(c["id"], [c["id"]])[0]
                )
                if c["removed_at"] is not None:
                    removed_parents.add(c["parent"])
                    if has_file and c["removed_at"] > cutoff:
                        hidden_clips.append(
                            {**c, "name": names.get(c["parent"], "录音")}
                        )
            hidden_clips.sort(
                key=lambda h: (h["removed_at"], h["start_ms"]), reverse=True
            )
            clips = [c for c in clips if c["removed_at"] is None]
            hidden_only = removed_parents - {c["parent"] for c in clips}
            recs = [r for r in recs if r["id"] not in hidden_only]
            lines = rows(
                "SELECT * FROM lines WHERE start_ms>=? AND start_ms<? AND id NOT IN (SELECT line_id FROM line_deletions) AND clip NOT IN (SELECT clip FROM clip_deletions) ORDER BY start_ms,id",
                a,
                b,
            )
            highlights = rows(
                """SELECT * FROM highlights WHERE day=? AND (favorite=1 OR active=1)
                ORDER BY start_ms""",
                d.isoformat(),
            )
            hidden = rows(
                """SELECT l.id,l.clip,l.start_ms,l.end_ms,l.speaker,l.text FROM lines l
                         JOIN line_deletions d ON l.id=d.line_id WHERE d.deleted_at>0 AND l.start_ms>=? AND l.start_ms<? AND l.clip NOT IN (SELECT clip FROM clip_deletions) ORDER BY d.deleted_at DESC,l.id DESC""",
                a,
                b,
            )
            review.effective_texts(db, hidden)
            preferences = diary_ext.preferences(db)
            review.decorate_lines(db, lines)
            speakers.annotate(db, lines)
            review.decorate(db, clips, highlights)
            from .highlights import decorate as decorate_highlights

            decorate_highlights(db, highlights)
            daily = rows("SELECT * FROM daily WHERE day=?", d.isoformat())
        diary_ext.waveforms(store(), highlights)
        return {
            "lan": bool(store().lan_host),
            "day": d.isoformat(),
            "today": now().date().isoformat(),
            "days": days,
            "auto_highlight_asr": highlight_asr.enabled(),
            "asr": local_asr.configured(),
            "voice_route": local_asr.route(),
            "voice_compute": local_asr.status(),
            "cloud_asr": bool(cfg["DASHSCOPE_API_KEY"]),
            "family": True,
            "speaker_ready": speakers.available(),
            "llm": all(providers(cfg)[0]),
            "daily": daily[0] if daily else {},
            "recordings": recs,
            "clips": clips,
            "lines": lines,
            "hidden": hidden,
            "hidden_clips": hidden_clips,
            "clip_delete": True,
            "preferences": preferences,
            "highlights": highlights,
        }

    records.install(app, store)
    rerun.install(app, store)
    devices.install(app, store, lock, ingest)
    compare.install(app, store)
    members.install(app, store)
    diary_ext.install(app, store)
    storage.install(app, store)
    return app


app = application()
