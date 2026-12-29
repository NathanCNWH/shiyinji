"""Offline maintenance. Never invoked by the web API or the server startup path."""

import argparse
import hashlib
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from . import external_db, storage
from .storage import ACTIVE, MEDIA, PENDING, StorageError
from .store import schema


def _layout():
    with external_db.schema_model(schema()) as model:
        return {
            table: [r[1] for r in model.execute(f"PRAGMA table_info({table})")]
            for table in external_db.tables(model)
        }


@contextmanager
def _open(plan, state, *, write=False):
    if plan.engine != "sqlite":
        with external_db.connection(plan) as db:
            db.verify(schema())
            yield db
        return
    uri = plan.database_path(state).as_uri() + ("?mode=rw" if write else "?mode=ro")
    db = sqlite3.connect(uri, uri=True, timeout=5)
    try:
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
    finally:
        db.close()


def _same_database(a, b, state):
    if a.engine != b.engine:
        return False
    if a.engine == "sqlite":
        return a.database_path(state).resolve() == b.database_path(state).resolve()
    return (a.host, a.port, a.database) == (b.host, b.port, b.database)


def prepare(plan, state):
    """Only create an empty schema. Never repair or drop a pre-existing target."""
    storage._require_local_path(plan, state)
    root = Path(plan.root)
    if not root.is_dir():
        raise StorageError("请先由管理员创建或挂载目标媒体目录。")
    for name in MEDIA:
        (root / name).mkdir(exist_ok=True)
    if plan.engine == "sqlite":
        target = plan.database_path(state)
        if target.exists():
            storage._check(plan, state)
            return
        target.touch(mode=0o600, exist_ok=False)
        con = sqlite3.connect(target)
        try:
            con.executescript(schema())
        finally:
            con.close()
    else:
        with external_db.connection(plan) as db:
            external_db.initialize(db, schema())


def _rows(db, table, columns):
    fields = ",".join(columns)
    order = ""
    if table in external_db.QUEUE_TABLES:
        order = " ORDER BY rowid"
    return db.execute(f"SELECT {fields} FROM {table}" + order)


def _digest(db, table, columns):
    # Only keep one hash per row in memory, not a second copy of the diary.
    return sorted(
        hashlib.sha256(repr(tuple(row)).encode()).digest()
        for row in _rows(db, table, columns)
    )


def _verify(source, target, layout):
    for table, columns in layout.items():
        if _digest(source, table, columns) != _digest(target, table, columns):
            raise StorageError("源库和目标库的内容不一致，未切换。")


def copy_database(active, plan, state):
    """Optional explicit, offline SQLite export into a prepared, empty target."""
    if active.engine != "sqlite" or _same_database(active, plan, state):
        raise StorageError("仅支持从 SQLite 向另一个空库复制，未执行。")
    layout = _layout()
    with _open(active, state) as source, _open(plan, state, write=True) as target:
        if any(
            target.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
            for table in layout
        ):
            raise StorageError("目标库已有记录，不会覆盖。")
        for table, columns in layout.items():
            marks = ",".join("?" for _ in columns)
            target.executemany(
                f"INSERT INTO {table}({','.join(columns)}) VALUES({marks})",
                (tuple(row) for row in _rows(source, table, columns)),
            )
        if plan.engine == "postgresql":
            for table in external_db.AUTO:
                target.raw(f"""SELECT setval(pg_get_serial_sequence('{table}', 'id'),
                     COALESCE(MAX(id),0)+1,false) FROM {table}""")
        _verify(source, target, layout)


def _media(root, target):
    if root.resolve() == target.resolve():
        return
    for folder in MEDIA:
        dest = target / folder
        if not dest.is_dir():
            raise StorageError("目标媒体目录结构不完整。")
        for old in (root / folder).rglob("*"):
            if old.is_symlink():
                raise StorageError("媒体目录含符号链接，请管理员先核对。")
            if not old.is_file():
                continue
            new = target / old.relative_to(root)
            if (
                not new.is_file()
                or not new.resolve().is_relative_to(target.resolve())
                or new.stat().st_size != old.stat().st_size
            ):
                raise StorageError("目标媒体有缺失，请先停服复制录音和高光。")
            with old.open("rb") as a, new.open("rb") as b:
                if (
                    hashlib.file_digest(a, "sha256").digest()
                    != hashlib.file_digest(b, "sha256").digest()
                ):
                    raise StorageError("目标媒体校验未通过，未切换。")


def activate(active, plan, state):
    storage._check(plan, state)
    _media(Path(active.root), Path(plan.root))
    with _open(active, state) as source, _open(plan, state) as target:
        _verify(source, target, _layout())
    if storage._read(state / PENDING) != plan:
        raise StorageError("审核期间待选方案有变化，请重新确认。")
    # No live service reload. The CLI never changes the Android/Web token or model files.
    storage._save(state / "storage-previous.json", active)
    storage._save(state / ACTIVE, plan)


def execute(action, state, confirmation=""):
    state = Path(state).resolve()
    plan = storage._read(state / PENDING)
    if plan is None:
        raise StorageError("当前没有待审核的存储方案。")
    if action == "fingerprint":
        return plan.fingerprint()
    storage._authorize(plan, confirmation)
    storage._require_local_path(plan, state)
    if action == "check":
        storage._check(plan, state)
        return "目录与数据库连接验证通过，未切换。"
    if action == "prepare":
        prepare(plan, state)
        return "空库及目录准备完成，未切换。"
    active = storage.current(state)
    if action == "copy-db":
        copy_database(active, plan, state)
        return "SQLite 数据已经复制并逐表核对，未切换。"
    if action == "activate":
        activate(active, plan, state)
        return "切换清单已写入，重启服务后生效。"
    raise StorageError("未知操作。")


def main():
    parser = argparse.ArgumentParser(description="拾音记管理员离线存储工具")
    parser.add_argument(
        "action", choices=("fingerprint", "check", "prepare", "copy-db", "activate")
    )
    parser.add_argument("--data-dir", required=True, type=Path)
    parser.add_argument(
        "--confirm", default="", help="核对服务器上的待选方案后填写其 SHA-256"
    )
    args = parser.parse_args()
    try:
        print(execute(args.action, args.data_dir, args.confirm))
    except StorageError as exc:
        parser.exit(1, f"{exc}\n")
    except (OSError, sqlite3.Error, ValueError):
        parser.exit(1, "操作中止，请检查本地文件、数据库结构和权限。未自动回退。\n")
