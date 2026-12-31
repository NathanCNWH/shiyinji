"""DB-API adapters for the diary's fixed SQL vocabulary.

Table/constraint definitions are compiled from the same empty in-memory schema
used by SQLite. No SQL, connection strings or passwords come from an HTTP query.
"""

import hashlib
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime

from .storage import StorageError

QUEUE_TABLES = {"recordings", "speaker_jobs", "refinements"}
AUTO = {"family_members", "lines"}
TEXT_KEYS = {
    "id",
    "clip",
    "device",
    "parent",
    "recording",
    "highlight",
    "engine",
    "track",
    "day",
    "target",
    "kind",
    "fingerprint",
    "digest",
}
LONG = {"text", "transcript", "quote", "result", "reason", "times_json", "stamp"}
REQUIRED = "外部数据库未准备好或与程序版本不匹配。"
DAY = re.compile(
    r"date\(\s*([\w.]+)\s*/\s*1000\s*,\s*'unixepoch'\s*,\s*'\+8 hours'\s*\)",
    re.IGNORECASE,
)


def _client(plan):
    password = os.getenv("DIARY_DB_PASSWORD")
    if not password:
        raise StorageError("外部数据库密码须由服务器管理员设置。")
    ca = os.getenv("DIARY_DB_SSL_CA")
    # TLS is the default even on private networks. Local development without
    # TLS requires a separate administrator opt-in and literal loopback address.
    local = (
        plan.host in {"127.0.0.1", "::1"}
        and os.getenv("DIARY_DB_LOOPBACK_PLAIN") == "1"
    )
    args = {
        "host": plan.host,
        "port": plan.port,
        "user": plan.user,
        "password": password,
        "connect_timeout": 6,
    }
    try:
        if plan.engine == "mysql":
            import pymysql

            return pymysql.connect(
                **args,
                database=plan.database,
                charset="utf8mb4",
                autocommit=False,
                ssl_disabled=local,
                ssl_verify_identity=not local,
                ssl_verify_cert=not local,
                ssl_ca=ca or None,
                read_timeout=40,
                write_timeout=40,
                local_infile=False,
                binary_prefix=True,
                client_flag=pymysql.constants.CLIENT.FOUND_ROWS,
                init_command="SET SESSION time_zone='+08:00', SESSION transaction_isolation='READ-COMMITTED'",
            )
        if plan.engine == "postgresql":
            import psycopg

            kwargs = {} if local else {"sslrootcert": ca or "system"}
            return psycopg.connect(
                **args,
                dbname=plan.database,
                sslmode="disable" if local else "verify-full",
                options="-c statement_timeout=40000 -c lock_timeout=15000 -c search_path=public",
                **kwargs,
            )
    except ImportError:
        raise StorageError("目标数据库驱动未安装。") from None
    except Exception:  # noqa: BLE001 - driver errors may include connection details
        raise StorageError("外部数据库连接失败，请检查授权、网络和证书。") from None
    raise StorageError("不支持的数据库。")


def _rewrite_conflict(sql, mysql):
    insert = re.match(
        r"INSERT (OR IGNORE )?INTO (\w+)\s*\(([^)]+)\)", sql, re.IGNORECASE
    )
    if not insert:
        return sql
    ignore, table, columns = insert.groups()
    if ignore:
        sql = sql.replace("OR IGNORE ", "", 1)
        if not mysql:
            return sql + " ON CONFLICT DO NOTHING"
        first = columns.split(",")[0].strip()
        return sql + f" ON DUPLICATE KEY UPDATE {first}={table}.{first}"
    match = re.search(
        r"\s+ON CONFLICT\s*\([^)]+\)\s+DO UPDATE SET\s+", sql, re.IGNORECASE
    )
    if not match:
        return sql
    actions, _, condition = sql[match.end() :].partition(" WHERE ")
    if not mysql:
        if condition.startswith("state"):
            return sql[: match.end()] + actions + " WHERE " + table + "." + condition
        return sql
    # MySQL evaluates assignments from left to right. Test the original value
    # before assigning the condition column itself (state or signature).
    fields = []
    for assignment in actions.split(","):
        column, value = map(str.strip, assignment.split("=", 1))
        value = re.sub(r"excluded\.(\w+)", r"VALUES(\1)", value)
        if condition:
            guard = re.sub(r"excluded\.(\w+)", r"VALUES(\1)", condition)
            if guard.startswith("state"):
                guard = table + "." + guard
            value = f"IF({guard},{value},{table}.{column})"
        fields.append((column, value))
    fields.sort(key=lambda item: item[0] in {"state", "signature"})
    return (
        sql[: match.start()]
        + " ON DUPLICATE KEY UPDATE "
        + ",".join(f"{k}={v}" for k, v in fields)
    )


def sql_for(engine, sql):
    """Translate only fixed application queries. Values remain DB-API parameters."""
    mysql = engine == "mysql"
    sql = " ".join(sql.split())
    if sql == "BEGIN IMMEDIATE":
        return "SELECT slot FROM diary_layout WHERE slot=1 FOR UPDATE"
    if sql == "BEGIN":
        return "SELECT 1"
    if "FROM sqlite_master" in sql and "name='family_members'" in sql:
        schema = "DATABASE()" if mysql else "current_schema()"
        return f"SELECT 1 FROM information_schema.tables WHERE table_schema={schema} AND table_name='family_members'"
    sql = DAY.sub(
        r"CAST(DATE(FROM_UNIXTIME(\1/1000)) AS CHAR)"
        if mysql
        else r"to_char(to_timestamp(\1/1000.0) AT TIME ZONE INTERVAL '+08:00','YYYY-MM-DD')",
        sql,
    )
    sql = re.sub(r"\browid\b", "diary_queue_no", sql)
    sql = sql.replace(
        "INTO member_exclusions VALUES", "INTO member_exclusions(line_id) VALUES"
    )
    sql = sql.replace(
        "INTO speaker_manual VALUES", "INTO speaker_manual(line_id,label) VALUES"
    )
    sql = _rewrite_conflict(sql, mysql)
    if mysql:
        sql = re.sub(r"\blines\b", "`lines`", sql)
    elif sql.startswith(("INSERT INTO family_members(", "INSERT INTO lines(")):
        sql += " RETURNING id"
    return sql.replace("%", "%%").replace("?", "%s")


class Row(tuple):
    """Preserve sqlite3.Row's name, index and tuple iteration conventions."""

    def __new__(cls, fields, values):
        row = super().__new__(
            cls,
            (
                v.strftime("%Y-%m-%d %H:%M:%S") if isinstance(v, datetime) else v
                for v in values
            ),
        )
        row.fields = fields
        return row

    def keys(self):
        return self.fields

    def __getitem__(self, key):
        return super().__getitem__(
            self.fields.index(key) if isinstance(key, str) else key
        )


class Cursor:
    def __init__(self, cursor, returning=False):
        self.cursor = cursor
        self.fields = tuple(d[0] for d in cursor.description or ())
        self.rowcount = cursor.rowcount
        self.lastrowid = getattr(cursor, "lastrowid", None)
        if returning:
            row = cursor.fetchone()
            self.lastrowid = row[0] if row else None

    def fetchone(self):
        raw = self.cursor.fetchone()
        return Row(self.fields, raw) if raw is not None else None

    def __iter__(self):
        for raw in self.cursor:
            yield Row(self.fields, raw)

    def fetchall(self):
        return list(self)


class Database:
    def __init__(self, con, engine):
        self.connection = con
        self.engine = engine

    def raw(self, sql, params=()):
        cur = self.connection.cursor()
        cur.execute(sql, params or None)
        return cur

    def execute(self, sql, params=()):
        statement = sql_for(self.engine, sql)
        values = tuple(int(x) if type(x) is bool else x for x in params)
        cur = self.raw(statement, values)
        return Cursor(cur, statement.endswith(" RETURNING id"))

    def executemany(self, sql, rows):
        # The diary uses this for short batches (usually 1-5 highlights). Use
        # execute so the exact same conflict and ID rules apply for every row.
        for row in rows:
            self.execute(sql, row)

    def verify(self, script):
        row = self.execute("SELECT signature FROM diary_layout WHERE slot=1").fetchone()
        if not row or row[0] != layout_id(script):
            raise StorageError(REQUIRED)

    def upgrade(self, script) -> bool:
        """Only add the exact tables missing from known layouts.

        Use a dedicated startup connection. MySQL commits DDL independently,
        so a conflicting or partial installation is never adopted silently.
        """
        target = layout_id(script)
        rows = self.execute(
            "SELECT slot,signature FROM diary_layout FOR UPDATE"
        ).fetchall()
        if len(rows) != 1 or rows[0][0] != 1:
            raise StorageError(REQUIRED)
        previous = rows[0][1]
        if previous == target:
            return False
        if self.engine not in ("mysql", "postgresql"):
            raise StorageError(REQUIRED)
        migrations = {
            (LAYOUT_06, LAYOUT_011): ("clip_deletions",),
            (LAYOUT_06, LAYOUT_012): (
                "clip_deletions",
                "member_roles",
                "manual_members",
            ),
            (LAYOUT_011, LAYOUT_012): ("member_roles", "manual_members"),
        }
        missing = migrations.get((previous, target))
        if not missing:
            raise StorageError(REQUIRED)
        with schema_model(script) as model:
            _require_upgrade(self, model, missing)
            for table in missing:
                _tables(self, model, only=table)
                _verify_added_table(self, table)
        result = self.execute(
            "UPDATE diary_layout SET signature=? WHERE slot=1 AND signature=?",
            (target, previous),
        )
        if result.rowcount != 1:
            raise StorageError(REQUIRED)
        self.verify(script)
        return True

    def recover(self, script):
        self.upgrade(script)
        self.verify(script)
        for statement in startup_updates(script):
            self.execute(statement)


@contextmanager
def connection(plan):
    con = _client(plan)
    try:
        yield Database(con, plan.engine)
        con.commit()
    except Exception as exc:
        con.rollback()
        if exc.__class__.__module__.split(".")[0] in ("pymysql", "psycopg"):
            raise StorageError("数据库操作未完成，事务已回滚。") from None
        raise
    finally:
        con.close()


def probe(plan):
    with connection(plan) as db:
        if db.execute("SELECT 1").fetchone()[0] != 1:
            raise StorageError("数据库验证未通过。")


def startup_updates(script):
    buf = ""
    for line in script.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            statement = buf.strip()
            if statement.startswith("UPDATE "):
                yield statement
            buf = ""


def layout_id(script):
    # Include DDL only; recovery text and formatting aren't storage changes.
    with schema_model(script) as model:
        return _schema_id(model)


def _schema_id(model):
    rows = model.execute(
        """SELECT sql FROM sqlite_master WHERE sql IS NOT NULL
           AND name NOT LIKE 'sqlite_%' ORDER BY name""",
    )
    definition = "\n".join(" ".join(sql.split()) for (sql,) in rows)
    return hashlib.sha256(definition.encode()).hexdigest()


# Independently computed from version 230b89721cc1c287f0b712f51ea8a7bd295b375e.
LAYOUT_06 = "ed5957cb0ab6d6c791a2416ffc9a59e53575f9563fd2f8a08a2ed81141c36141"
# The fingerprints include every DDL statement, so unrelated changes cannot
# accidentally be adopted by one of the additive migrations above.
LAYOUT_011 = "584123b69f969d0fa8876dc42ac6c5aa721411fd3d99c869ad538dc92369fc91"
LAYOUT_012 = "1e698db02f97463db7a59d6abfed1d55526b24abc6ba77b431e11f4fa1feced7"


def _require_upgrade(db, model, missing):
    """Preflight both the proposed change and the actual dedicated database."""
    owner = "DATABASE()" if db.engine == "mysql" else "current_schema()"
    actual = dict(
        db.execute(
            "SELECT table_name,table_type FROM information_schema.tables WHERE table_schema="
            + owner
        )
    )
    expected = {name: "BASE TABLE" for name in tables(model) if name not in missing}
    expected["diary_layout"] = "BASE TABLE"
    if actual != expected:
        raise StorageError("原库表清单不匹配，请检查是否已有同名表或升级曾中断。")


def _verify_added_table(db, table):
    """Verify a new, empty table, its two columns, primary key and cascading FKs."""
    mysql = db.engine == "mysql"
    owner = "DATABASE()" if mysql else "current_schema()"
    clip = ("clip", "varchar", "NO", 160) if mysql else ("clip", "text", "NO", None)
    role = (
        ("role_code", "varchar", "NO", 1024)
        if mysql
        else ("role_code", "text", "NO", None)
    )
    member = ("member_id", "bigint", "NO", None)
    profile_fk = ("member_id", "family_members", "id", "CASCADE")
    expected, references = {
        "clip_deletions": (
            [clip, ("deleted_at", "bigint", "NO", None)],
            [("clip", "clips", "id", "CASCADE")],
        ),
        "member_roles": ([member, role], [profile_fk]),
        "manual_members": (
            [("line_id", "bigint", "NO", None), member],
            [("line_id", "speaker_manual", "line_id", "CASCADE"), profile_fk],
        ),
    }[table]
    columns = list(
        db.execute(
            f"""SELECT column_name,data_type,is_nullable,character_maximum_length
            FROM information_schema.columns WHERE table_schema={owner}
            AND table_name=? ORDER BY ordinal_position""",
            (table,),
        )
    )
    if columns != expected:
        raise StorageError("新增表的字段校验失败，未升级结构版本。")
    primary = list(
        db.execute(
            f"""SELECT k.column_name FROM information_schema.table_constraints t
            JOIN information_schema.key_column_usage k
            ON k.table_schema=t.table_schema AND k.table_name=t.table_name
            AND k.constraint_name=t.constraint_name
            WHERE t.table_schema={owner} AND t.table_name=?
            AND t.constraint_type='PRIMARY KEY'""",
            (table,),
        )
    )
    if mysql:
        foreign = db.execute(
            """
            SELECT k.column_name,k.referenced_table_name,k.referenced_column_name,r.delete_rule
            FROM information_schema.key_column_usage k
            JOIN information_schema.referential_constraints r
            ON r.constraint_schema=k.constraint_schema AND r.constraint_name=k.constraint_name
            AND r.table_name=k.table_name
            WHERE k.table_schema=DATABASE() AND k.table_name=?
              AND k.referenced_table_schema=DATABASE()""",
            (table,),
        )
    else:
        foreign = db.execute(
            """
            SELECT k.column_name,p.table_name,p.column_name,r.delete_rule
            FROM information_schema.key_column_usage k
            JOIN information_schema.referential_constraints r
            ON r.constraint_schema=k.constraint_schema AND r.constraint_name=k.constraint_name
            JOIN information_schema.constraint_column_usage p
            ON p.constraint_schema=r.constraint_schema AND p.constraint_name=r.constraint_name
            WHERE k.table_schema=current_schema() AND k.table_name=?
              AND p.table_schema=current_schema()""",
            (table,),
        )
    if (
        primary != [(expected[0][0],)]
        or sorted(foreign) != sorted(references)
        or db.execute(f"SELECT 1 FROM {quoted(db, table)} LIMIT 1").fetchone()
    ):
        raise StorageError("新增表的主键、外键或初始内容校验失败，未升级结构版本。")


@contextmanager
def schema_model(script):
    db = sqlite3.connect(":memory:")
    try:
        db.executescript(script)
        yield db
    finally:
        db.close()


def tables(model):
    return [
        r[0]
        for r in model.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY rowid"
        )
    ]


def quoted(db, name):
    if not re.fullmatch(r"[a-z_][a-z_0-9]*", name):
        raise StorageError("不支持的表字段。")
    quote = "`" if db.engine == "mysql" else '"'
    return quote + name + quote


def _column(db, table, row):
    """Map indexed SQLite text to comparable keys and epoch fields to 64-bit integers."""
    _, name, kind, required, default, pk = row
    mysql = db.engine == "mysql"
    generated = table in AUTO and name == "id"
    if generated:
        native = (
            "BIGINT AUTO_INCREMENT"
            if mysql
            else "BIGINT GENERATED BY DEFAULT AS IDENTITY"
        )
    elif kind == "INTEGER":
        native = "BIGINT"
    elif kind == "BLOB":
        native = "BLOB" if mysql else "BYTEA"
    elif default == "CURRENT_TIMESTAMP":
        native = "TIMESTAMP"
    elif kind == "TEXT":
        if not mysql:
            native = "TEXT"
        elif name in LONG:
            native = "LONGTEXT"
        else:
            native = "VARCHAR(160)" if name in TEXT_KEYS or pk else "VARCHAR(1024)"
    else:
        raise StorageError("数据库存在未支持的字段类型。")
    result = quoted(db, name) + " " + native
    if required and not generated:
        result += " NOT NULL"
    if default is not None:
        if default.lower() == "unixepoch()":
            default = (
                "(UNIX_TIMESTAMP())"
                if mysql
                else "(EXTRACT(EPOCH FROM CURRENT_TIMESTAMP)::bigint)"
            )
        elif mysql and native == "LONGTEXT":
            default = f"({default})"
        result += " DEFAULT " + default
    return result


def _tables(db, model, *, only=None):
    """Create the full empty schema, or only the allowlisted incremental table."""
    mysql = db.engine == "mysql"

    def q(name):
        return quoted(db, name)

    for table in tables(model):
        if only is not None and table != only:
            continue
        cols = list(model.execute(f"PRAGMA table_info({table})"))
        defs = [_column(db, table, r) for r in cols]
        pk = sorted((row[5], row[1]) for row in cols if row[5])
        if pk:
            defs.append("PRIMARY KEY(" + ",".join(q(name) for _, name in pk) + ")")
        if table in QUEUE_TABLES:
            identity = "AUTO_INCREMENT" if mysql else "GENERATED BY DEFAULT AS IDENTITY"
            defs.append("diary_queue_no BIGINT " + identity + " UNIQUE")
        for fk in model.execute(f"PRAGMA foreign_key_list({table})"):
            defs.append(
                f"FOREIGN KEY({q(fk[3])}) REFERENCES {q(fk[2])}({q(fk[4])}) ON DELETE {fk[6]}"
            )
        attrs = (
            " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin"
            if mysql
            else ""
        )
        db.raw(f"CREATE TABLE {q(table)} (" + ",".join(defs) + ")" + attrs)
        for _, index, unique, origin, _ in model.execute(f"PRAGMA index_list({table})"):
            if origin == "pk":
                continue
            index_cols = [x[2] for x in model.execute(f"PRAGMA index_info({index})")]
            fields = ",".join(q(name) for name in index_cols)
            # Auto-index names generated by SQLite are not portable.
            idx = table + "_" + index_cols[0] + "_uniq" if origin == "u" else index
            db.raw(
                f"CREATE {'UNIQUE ' if unique else ''}INDEX {q(idx)} ON {q(table)}({fields})"
            )


def _triggers(db, model):
    """Translate only the local membership enrollment/invalidation triggers."""
    mysql = db.engine == "mysql"
    for name, table, ddl in model.execute(
        "SELECT name,tbl_name,sql FROM sqlite_master WHERE type='trigger'"
    ):
        header, body = ddl.split("BEGIN", 1)
        body = body.rsplit("END", 1)[0]
        event = header.split("AFTER ")[1].split()[0]
        cond = header.partition("WHEN ")[2].strip()
        if mysql:
            if cond:
                cond = cond.replace(
                    "OLD.embedding IS NOT NEW.embedding",
                    "NOT (OLD.embedding <=> NEW.embedding)",
                )
                body = "IF " + cond + " THEN " + body + " END IF;"
            db.raw(
                f"CREATE TRIGGER {name} AFTER {event} ON {table} FOR EACH ROW BEGIN {body} END"
            )
        else:
            if cond:
                cond = (
                    "WHEN ("
                    + cond.replace(
                        "IS NOT NEW.embedding", "IS DISTINCT FROM NEW.embedding"
                    )
                    + ")"
                )
            db.raw(
                f"CREATE FUNCTION {name}_event() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN {body} RETURN NULL; END; $$"
            )
            db.raw(
                f"CREATE TRIGGER {name} AFTER {event} ON {table} FOR EACH ROW {cond} EXECUTE FUNCTION {name}_event()"
            )


def initialize(db, script):
    """No destructive DDL. Partial MySQL DDL is never marked usable."""
    owner = "DATABASE()" if db.engine == "mysql" else "current_schema()"
    existing = db.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema=" + owner
    ).fetchall()
    if existing:
        raise StorageError("目标数据库必须为空。已存在的表不会被覆盖或删除。")
    with schema_model(script) as model:
        _tables(db, model)
        _triggers(db, model)
    db.execute(
        "CREATE TABLE diary_layout(slot BIGINT PRIMARY KEY,signature VARCHAR(64) NOT NULL)"
    )
    db.execute("INSERT INTO diary_layout VALUES(1,?)", (layout_id(script),))
