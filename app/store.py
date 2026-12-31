"""Local state: one worker, isolated projects and short, explicit transactions."""

import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import storage

TZ = ZoneInfo("Asia/Shanghai")


def now():
    return datetime.now(TZ)


def bounds(day):
    start = datetime.combine(day, time.min, tzinfo=TZ)
    return int(start.timestamp() * 1000), int(
        (start + timedelta(days=1)).timestamp() * 1000
    )


def day_of(ts):
    return datetime.fromtimestamp(ts / 1000, TZ).date().isoformat()


SCHEMA = """
CREATE TABLE IF NOT EXISTS recordings(
 id TEXT PRIMARY KEY, name TEXT NOT NULL, start_ms INTEGER NOT NULL, mode TEXT NOT NULL,
 state TEXT NOT NULL, error TEXT DEFAULT '', created TEXT NOT NULL, fingerprint TEXT UNIQUE,
 raw_ms INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS clips(
 id TEXT PRIMARY KEY, parent TEXT NOT NULL REFERENCES recordings(id), start_ms INTEGER NOT NULL,
 end_ms INTEGER NOT NULL, original TEXT NOT NULL, clean TEXT NOT NULL, done INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS clip_time ON clips(start_ms,end_ms);
CREATE TABLE IF NOT EXISTS lines(
 id INTEGER PRIMARY KEY, clip TEXT NOT NULL REFERENCES clips(id),
 start_ms INTEGER NOT NULL, end_ms INTEGER NOT NULL, speaker TEXT NOT NULL, text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS lines_time ON lines(start_ms);
CREATE TABLE IF NOT EXISTS daily(
 day TEXT PRIMARY KEY, state TEXT NOT NULL, error TEXT DEFAULT '', stamp INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS highlights(
 id TEXT PRIMARY KEY, day TEXT NOT NULL, clip TEXT NOT NULL REFERENCES clips(id),
 start_ms INTEGER NOT NULL, end_ms INTEGER NOT NULL, title TEXT NOT NULL,
 category TEXT NOT NULL, reason TEXT NOT NULL, quote TEXT NOT NULL, favorite INTEGER DEFAULT 0,
 first_line INTEGER NOT NULL, last_line INTEGER NOT NULL, active INTEGER DEFAULT 1
);
CREATE INDEX IF NOT EXISTS high_day ON highlights(day);
"""


def schema():
    from . import compare, devices, diary_ext, members, review, speakers

    return (
        SCHEMA
        + devices.SCHEMA
        + compare.SCHEMA
        + review.SCHEMA
        + speakers.SCHEMA
        + members.SCHEMA
        + diary_ext.SCHEMA
        + members.IDENTITY_SCHEMA
    )


@dataclass
class Store:
    root: Path

    def __post_init__(self):
        self.state_root = self.root.resolve()
        self.state_root.mkdir(parents=True, exist_ok=True)
        self.storage = storage.current(self.state_root)
        self.root = Path(self.storage.root)
        self.managed_storage = (self.state_root / storage.ACTIVE).is_file()
        if not self.managed_storage:
            for d in storage.MEDIA:
                (self.root / d).mkdir(parents=True, exist_ok=True)
        self.lan_host = os.environ.get("DIARY_LAN_HOST", "").strip()
        self.auth = os.environ.get("DIARY_ACCESS_KEY", "").strip()
        if not self.lan_host and not self.auth:
            key = self.state_root / "access-key.txt"
            if not key.exists():
                fd = os.open(key, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as file:
                    file.write(secrets.token_urlsafe(24))
                    # Allow the owner of a pre-created NAS bind mount to read the key.
                    if hasattr(os, "fchown") and os.geteuid() == 0:
                        mount = self.state_root.stat()
                        os.fchown(file.fileno(), mount.st_uid, mount.st_gid)
            self.auth = key.read_text("utf-8").strip()
        if not self.lan_host and len(self.auth) < 12:
            raise RuntimeError("访问码至少需要 12 个字符")
        with self.db() as db:
            if self.storage.engine == "sqlite":
                if (
                    self.managed_storage
                    and not db.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='recordings'"
                    ).fetchone()
                ):
                    raise storage.StorageError("目标不是已准备好的日记库，已停止启动。")
                db.execute("PRAGMA journal_mode=WAL")
                db.executescript(schema())
            else:
                db.recover(schema())
            db.execute(
                "UPDATE recordings SET state='queued' WHERE state IN ('working','transcribing','matching')"
            )
            db.execute("UPDATE daily SET state='queued' WHERE state='working'")
        for p in (self.root / "inbox").glob("*.part"):
            if not self.managed_storage or (
                len(p.stem) == 24 and all(c in "0123456789abcdef" for c in p.stem)
            ):
                p.unlink(missing_ok=True)

    @contextmanager
    def db(self):
        if self.storage.engine != "sqlite":
            from .external_db import connection

            with connection(self.storage) as db:
                yield db
            return
        path = self.storage.database_path(self.state_root)
        # Only the default install may create a missing database. A missing
        # configured target must not silently start an empty local diary.
        if self.managed_storage:
            con = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=15)
        else:
            con = sqlite3.connect(path, timeout=15)
        try:
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA foreign_keys=ON")
            with con:
                yield con
        finally:
            con.close()

    def config(self):
        # Keys stay in private settings and go only to their configured provider.
        keys = (
            "DASHSCOPE_API_KEY",
            "LLM_BASE_URL",
            "LLM_MODEL",
            "LLM_API_KEY",
            "LLM_FALLBACK_BASE_URL",
            "LLM_FALLBACK_MODEL",
            "LLM_FALLBACK_API_KEY",
        )
        file = self.state_root / "models.json"
        cfg = json.loads(file.read_text("utf-8-sig")) if file.exists() else {}
        return {
            k: os.getenv(k, "").strip() or str(cfg.get(k, "")).strip() for k in keys
        }

    def save_config(self, updates):
        f = self.state_root / "models.json"
        old = json.loads(f.read_text("utf-8-sig")) if f.exists() else {}
        tmp = f.with_suffix(".part")
        with open(tmp, "w", encoding="utf8") as fd:
            os.chmod(tmp, 0o600)
            json.dump({**old, **updates}, fd, ensure_ascii=False)
        os.replace(tmp, f)


def providers(cfg):
    return tuple(
        tuple(cfg[p + k] for k in ("BASE_URL", "API_KEY", "MODEL"))
        for p in ("LLM_", "LLM_FALLBACK_")
    )
