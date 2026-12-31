"""Short-lived pairing. Access to the diary is separate from upload access."""

import hashlib
import json
import os
import re
import secrets
import time
import zipfile
from datetime import datetime
from pathlib import Path

from fastapi import Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

from .store import TZ

SCHEMA = """
CREATE TABLE IF NOT EXISTS recorders(
 id TEXT PRIMARY KEY, name TEXT NOT NULL, digest TEXT UNIQUE NOT NULL,
 last_seen INTEGER DEFAULT 0, mode TEXT DEFAULT '', pending INTEGER DEFAULT 0,
 battery INTEGER DEFAULT -1, state TEXT DEFAULT 'paired'
);
CREATE TABLE IF NOT EXISTS incoming(
 recording TEXT PRIMARY KEY REFERENCES recordings(id),
 device TEXT NOT NULL, source TEXT NOT NULL, kind TEXT NOT NULL
);
"""

APK = Path(
    os.environ.get("DIARY_APK", Path(__file__).parent / "static" / "voice-diary.apk")
)
MODES = ("MIC", "UNPROCESSED", "VOICE_RECOGNITION")


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def android_metadata(apk):
    """Read the metadata embedded by our build; never rely on a filename/version sidecar."""
    try:
        with apk.open("rb") as f:
            size = os.fstat(f.fileno()).st_size
            if not 0 < size <= 64 * 1024 * 1024:
                raise ValueError
            with zipfile.ZipFile(f) as z:
                meta = z.getinfo("assets/diary-update.json")
                if meta.file_size > 2048 or meta.flag_bits & 1:
                    raise ValueError
                obj = json.loads(z.read(meta))
            if (
                not isinstance(obj, dict)
                or obj.get("package") != "cn.family.voicediary"
            ):
                raise ValueError
            code = obj.get("version_code")
            version = obj.get("version_name")
            if (
                type(code) is not int
                or not 0 < code <= 2100000000
                or not isinstance(version, str)
                or not re.fullmatch(r"[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}", version)
            ):
                raise ValueError
            f.seek(0)
            return {
                "package": obj["package"],
                "version_code": code,
                "version_name": version,
                "size": size,
                "sha256": hashlib.file_digest(f, "sha256").hexdigest(),
            }
    except (
        OSError,
        KeyError,
        ValueError,
        zipfile.BadZipFile,
        RuntimeError,
        RecursionError,
    ):
        raise HTTPException(404, "服务器上还没有可用的新版安装包。") from None


def install(app, store, lock, upload):
    pairing = {}

    def authenticate(request):
        bearer = request.headers.get("Authorization", "")
        if bearer.startswith("Bearer "):
            with store().db() as db:
                result = db.execute(
                    "SELECT * FROM recorders WHERE digest=?", (digest(bearer[7:]),)
                ).fetchone()
            if result:
                return result
        raise HTTPException(401, "请重新配对设备。")

    @app.get("/api/android/latest")
    def latest():
        return android_metadata(APK)

    @app.get("/download/android")
    def apk():
        if not APK.exists():
            raise HTTPException(404, "此环境尚未安装安卓包。")
        return FileResponse(
            APK,
            media_type="application/vnd.android.package-archive",
            filename=APK.name,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/recorders")
    def devices():
        with store().db() as db:
            rows = db.execute(
                "SELECT id,name,last_seen,mode,pending,battery,state FROM recorders ORDER BY last_seen DESC"
            )
            access = {
                row["device"]: bool(row["allowed"])
                for row in db.execute("SELECT * FROM recorder_access")
            }
            return {
                "devices": [
                    dict(r, diary_access=access.get(r["id"], bool(store().lan_host)))
                    for r in rows
                ],
                "apk": APK.exists(),
            }

    @app.post("/api/recorders/new")
    def new_pair():
        with lock:
            code = f"{secrets.randbelow(10**8):08}"
            pairing.update(code=code, expires=time.time() + 600, tries=0)
        return {"code": code}

    @app.post("/api/recorders/{id}/revoke")
    def revoke(id: str):
        with store().db() as db:
            db.execute("DELETE FROM recorders WHERE id=?", (id,))
        return {"ok": True}

    @app.post("/api/device/pair")
    def connect(data: dict):
        code = str(data.get("code", "")).strip()
        with lock:
            pairing["tries"] = pairing.get("tries", 0) + 1
            if (
                pairing.get("expires", 0) < time.time()
                or pairing["tries"] > 8
                or not code.isascii()
                or not secrets.compare_digest(pairing["code"], code)
            ):
                raise HTTPException(401, "配对码不正确或已失效。")
            pairing.clear()
            token = secrets.token_urlsafe(32)
            name = str(data.get("name", "")).strip()[:40] or "家庭手机"
            with store().db() as db:
                db.execute(
                    "INSERT INTO recorders(id,name,digest,last_seen) VALUES(?,?,?,?)",
                    (secrets.token_hex(12), name, digest(token), int(time.time())),
                )
        return {"token": token}

    @app.post("/api/device/status")
    def status(request: Request, data: dict):
        dev = authenticate(request)
        state = data.get("state")
        mode = data.get("mode", "")
        pending = data.get("pending", 0)
        battery = data.get("battery", -1)
        if (
            state not in ("listening", "recording", "paused", "stopped", "error", "waiting")
            or mode not in (*MODES, "")
            or type(pending) != int
            or not 0 <= pending <= 100000
            or type(battery) != int
            or not -1 <= battery <= 100
        ):
            raise HTTPException(400, "设备状态无效")
        with store().db() as db:
            db.execute(
                "UPDATE recorders SET last_seen=?,state=?,mode=?,pending=?,battery=? WHERE id=?",
                (int(time.time()), state, mode, pending, battery, dev["id"]),
            )
        return {"ok": True}

    @app.post("/api/device/audio")
    def send(
        request: Request,
        file: UploadFile,
        started_ms: int = Form(),
        source: str = Form(),
        kind: str = Form(),
    ):
        dev = authenticate(request)
        if (
            source not in MODES
            or kind not in ("manual", "continuous")
            or not 946684800000 <= started_ms <= 4102444800000
        ):
            raise HTTPException(400, "录音参数无效")
        if file.size is not None and file.size > 40 * 1024 * 1024:
            raise HTTPException(413, "请分段录制。")
        label = "试录" if kind == "manual" else "常驻"
        file.filename = f"{dev['name']} · {label} · {source}"
        result = upload(
            file,
            datetime.fromtimestamp(started_ms / 1000, TZ).isoformat(),
            "clean",
            device=(dev["id"], source, kind),
        )
        return {**result, "accepted": True}
