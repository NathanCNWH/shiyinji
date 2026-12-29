"""Read-only storage discovery and a pending plan, separate from admin activation.

The web path never opens a client-provided filesystem or database target unless
an administrator first approved that exact plan on the server.
"""

import hashlib
import hmac
import ipaddress
import json
import os
import re
import sqlite3
import tempfile
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath

from fastapi import HTTPException

PENDING = "storage-pending.json"
ACTIVE = "storage-active.json"
MEDIA = ("inbox", "audio", "highlights")


class StorageError(ValueError):
    """Safe to display. Never include paths, server responses or credentials."""


def _path(value):
    # Lexical checks only: resolving an unapproved UNC path would already do I/O.
    win = PureWindowsPath(value)
    if not value or "://" in value or "@" in value or any(c in value for c in '?*"<>|'):
        raise StorageError("请填写服务器上的完整文件路径，不支持网址或账号信息。")
    if not (PurePosixPath(value).is_absolute() or win.is_absolute()):
        raise StorageError("请使用服务器的绝对路径。")
    if (
        ".." in win.parts
        or value.startswith(("\\\\.\\", "\\\\?\\"))
        or ":" in value[2:]
    ):
        raise StorageError("目录包含无效字符或上级路径。")
    return value


@dataclass(frozen=True)
class Plan:
    location: str
    root: str
    host_dir: str = ""
    engine: str = "sqlite"
    sqlite: str = "diary.sqlite"
    host: str = ""
    port: int = 0
    database: str = ""
    user: str = ""

    @classmethod
    def parse(cls, data):
        if not isinstance(data, dict) or set(data) - cls.__dataclass_fields__.keys():
            raise StorageError("设置含非预期字段，请勿发送密码、密钥或连接串。")
        for k, v in data.items():
            if k == "port":
                if type(v) is not int or not 0 <= v <= 65535:
                    raise StorageError("数据库端口无效。")
            elif not isinstance(v, str) or len(v) > 1024 or not v.isprintable():
                raise StorageError("设置格式错误，请检查输入长度和特殊字符。")
        clean = {k: v.strip() if isinstance(v, str) else v for k, v in data.items()}
        if clean.get("location") not in {"local", "nas", "docker"} or clean.get(
            "engine"
        ) not in {"sqlite", "mysql", "postgresql"}:
            raise StorageError("请选择支持的存储方式和数据库。")
        _path(clean.get("root", ""))
        if clean["location"] == "docker":
            if not PurePosixPath(clean["root"]).is_absolute():
                raise StorageError("请填写容器内的绝对路径。")
            if clean.get("host_dir"):
                _path(clean["host_dir"])
        else:
            clean["host_dir"] = ""
        if clean["engine"] == "sqlite":
            name = clean.get("sqlite") or "diary.sqlite"
            if name.startswith(("//", "\\\\")) or PureWindowsPath(
                name
            ).suffix.lower() not in {".db", ".sqlite", ".sqlite3"}:
                raise StorageError("SQLite 请使用本地 .sqlite、.sqlite3 或 .db 文件。")
            if "/" in name or "\\" in name:
                _path(name)
            elif any(c in name for c in ':?*"<>|@'):
                raise StorageError("SQLite 文件名无效。")
            clean.update(host="", port=0, database="", user="", sqlite=name)
        else:
            host = clean.get("host", "")
            try:
                ipaddress.ip_address(host)
            except ValueError:
                if len(host) > 253 or not all(
                    re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", x)
                    for x in host.split(".")
                ):
                    raise StorageError("请填写数据库主机名或 IP 地址。") from None
            if not clean.get("port"):
                raise StorageError("请填写数据库端口（1 至 65535）。")
            if not all(
                re.fullmatch(r"[\w.-]{1,64}", clean.get(k, ""))
                for k in ("database", "user")
            ):
                raise StorageError("请填写库名与用户名，不接受连接串。")
            clean["sqlite"] = ""
        return cls(**clean)

    def fingerprint(self):
        return hashlib.sha256(
            json.dumps(asdict(self), sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()

    def database_path(self, state):
        # A filename is relative to private local state, not to the media mount.
        return state / self.sqlite


def _read(path):
    try:
        with path.open(encoding="utf-8") as f:
            return Plan.parse(json.load(f))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError):
        raise StorageError("管理员存储配置损坏或不可读，已停止处理。") from None


def _save(path, plan):
    temp = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", dir=path.parent, encoding="utf-8", delete=False
        ) as f:
            temp = Path(f.name)
            json.dump(asdict(plan), f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    except OSError:
        raise StorageError("无法保存存储方案，请检查服务器配置目录权限。") from None
    finally:
        if temp:
            temp.unlink(missing_ok=True)


def current(state):
    plan = _read(state / ACTIVE)
    if plan is None:
        return Plan("docker" if Path("/.dockerenv").is_file() else "local", str(state))
    _require_local_path(plan, state)
    if not all((Path(plan.root) / d).is_dir() for d in MEDIA):
        raise StorageError("已启用的媒体目录不可用，请恢复挂载。")
    if plan.engine == "sqlite" and not plan.database_path(state).is_file():
        raise StorageError("已启用的 SQLite 数据库不存在，不会创建空库。")
    return plan


def _require_local_path(plan, state):
    if plan.root.startswith(("//", "\\")):
        raise StorageError("请先将网络共享映射到本地盘符或挂载目录。")
    if not Path(plan.root).is_absolute() or (
        plan.engine == "sqlite"
        and not Path(plan.sqlite).is_absolute()
        and Path(plan.sqlite).name != plan.sqlite
    ):
        raise StorageError("候选路径不适用于当前服务器操作系统。")
    if (
        plan.engine == "sqlite"
        and plan.location == "nas"
        and plan.database_path(state).is_relative_to(Path(plan.root))
    ):
        raise StorageError("SQLite 文件必须留在本机磁盘，请把媒体和数据库分开存储。")


def _authorize(plan, digest):
    if not plan or not hmac.compare_digest(
        plan.fingerprint().encode(), digest.encode()
    ):
        raise StorageError("请先由服务器管理员核对并批准这份待切换方案。")


def _check(plan, state):
    """No CREATE, migrations, queue changes, credential echoes or write probes."""
    _require_local_path(plan, state)
    root = Path(plan.root)
    if not root.is_dir() or not os.access(root, os.R_OK | os.W_OK | os.X_OK):
        raise StorageError("媒体目录不存在或当前服务无权访问，请检查挂载。")
    if plan.engine == "sqlite":
        target = plan.database_path(state)
        if not target.is_file():
            raise StorageError("未找到目标 SQLite 文件，请先由管理员准备数据库。")
        try:
            with closing(
                sqlite3.connect(target.as_uri() + "?mode=ro", uri=True, timeout=4)
            ) as db:
                db.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()

        except sqlite3.Error:
            raise StorageError("无法读取目标 SQLite 数据库。") from None
    else:
        from .external_db import probe

        probe(plan)


def install(app, store):
    def status(plan):
        if plan == store().storage:
            plan = None
        return {
            "active": asdict(store().storage),
            "pending": asdict(plan) if plan else None,
            "fingerprint": plan.fingerprint() if plan else "",
        }

    @app.get("/api/storage")
    def get_storage():
        try:
            return status(_read(store().state_root / PENDING))
        except StorageError as e:
            raise HTTPException(409, str(e)) from None

    @app.post("/api/storage")
    def stage_storage(data: dict):
        try:
            plan = Plan.parse(data)
            _save(store().state_root / PENDING, plan)
            return status(plan)
        except StorageError as e:
            raise HTTPException(400, str(e)) from None

    @app.post("/api/storage/check")
    def check_storage(data: dict | None = None):
        if data:
            raise HTTPException(400, "请先保存待切换方案，验证时不接收其他连接参数。")
        state = store().state_root
        try:
            plan = _read(state / PENDING)
            _authorize(plan, os.getenv("DIARY_STORAGE_APPROVED_SHA256", ""))
        except StorageError as e:
            raise HTTPException(403, str(e)) from None
        try:
            _check(plan, state)
            return {"ok": True, **status(plan)}
        except (StorageError, OSError):
            raise HTTPException(
                409, "未能验证获批的目录或数据库，请管理员检查授权和连接。"
            ) from None


if __name__ == "__main__":
    from .storage_admin import main

    main()
