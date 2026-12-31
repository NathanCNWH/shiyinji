"""Exercise the startup migration without a running server or any real diary data."""

import re

import pytest

from app import external_db as db
from app import members
from app.storage import StorageError
from app.store import schema

CURRENT = schema()
TARGET = CURRENT.removesuffix(members.IDENTITY_SCHEMA)
OLD = re.sub(r"CREATE TABLE IF NOT EXISTS clip_deletions\s*\([^;]+;", "", TARGET)


class Catalog(db.Database):
    """SQLite-backed fixture. Only vendor-specific catalogue lookups are emulated."""

    def __init__(self, engine, connection):
        super().__init__(connection, engine)
        self.created = []
        self.bad_fk = False

    def raw(self, sql, params=()):
        if "FROM information_schema.tables" in sql:
            return self.connection.execute(
                "SELECT name, 'BASE TABLE' FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        if "FROM information_schema.columns" in sql:
            return self.connection.execute(
                """SELECT name, CASE WHEN type='BIGINT' THEN 'bigint'
                     WHEN type='TEXT' THEN 'text' ELSE 'varchar' END,
                     CASE WHEN pk=1 OR "notnull"=1 THEN 'NO' ELSE 'YES' END,
                     CASE WHEN type='VARCHAR(160)' THEN 160 WHEN type='VARCHAR(1024)' THEN 1024 END
                     FROM pragma_table_info(?) ORDER BY cid""",
                params,
            )
        if "FROM information_schema.table_constraints" in sql:
            return self.connection.execute(
                "SELECT name FROM pragma_table_info(?) WHERE pk=1", params
            )
        if "FROM information_schema.key_column_usage" in sql:
            return self.connection.execute(
                """SELECT "from","table","to",on_delete FROM pragma_foreign_key_list(?)""",
                params,
            )
        if sql.startswith("CREATE TABLE"):
            self.created.append(sql)
            sql = sql.partition(" ENGINE=")[0]
            if self.bad_fk:
                sql = sql.replace("ON DELETE CASCADE", "ON DELETE RESTRICT")
        return self.connection.execute(
            sql.replace(" FOR UPDATE", "").replace("%s", "?"), params
        )


@pytest.fixture(params=["postgresql", "mysql"])
def legacy(request):
    assert db.layout_id(OLD) == db.LAYOUT_06
    with db.schema_model(OLD) as con:
        con.execute("PRAGMA foreign_keys=ON")
        con.execute(
            "CREATE TABLE diary_layout(slot INTEGER PRIMARY KEY,signature TEXT NOT NULL)"
        )
        con.execute("INSERT INTO diary_layout VALUES(1,?)", (db.LAYOUT_06,))
        con.execute("""INSERT INTO recordings(id,name,start_ms,mode,state,created)
                       VALUES('rec','fixture',0,'clean','ready','')""")
        con.execute("INSERT INTO clips VALUES('one','rec',0,100,'','clean.wav',1)")
        con.execute("INSERT INTO clips VALUES('two','rec',100,200,'','clean.wav',1)")
        con.execute("INSERT INTO lines VALUES(5,'one',0,100,'?', 'fixture')")
        con.execute("INSERT INTO line_deletions VALUES(5,1)")
        con.commit()
        yield Catalog(request.param, con)


def test_only_known_layout_is_migrated_once(legacy):
    with pytest.raises(StorageError):
        legacy.verify(TARGET)
    assert not legacy.created  # read-only checks must never migrate
    assert legacy.upgrade(TARGET) is True
    assert len(legacy.created) == 1
    ddl = legacy.created[0]
    assert (
        "clip_deletions" in ddl and "PRIMARY KEY" in ddl and "ON DELETE CASCADE" in ddl
    )
    assert ("VARCHAR(160)" in ddl) == (legacy.engine == "mysql")
    legacy.verify(TARGET)
    assert legacy.execute("SELECT * FROM clip_deletions").fetchall() == []
    legacy.execute(
        "INSERT INTO clip_deletions(clip,deleted_at) VALUES(?,?)", ("two", 20000000000)
    )
    legacy.recover(TARGET)
    assert legacy.upgrade(TARGET) is False
    assert len(legacy.created) == 1
    assert legacy.execute("SELECT * FROM clip_deletions").fetchall() == [
        ("two", 20000000000)
    ]
    legacy.execute("DELETE FROM clips WHERE id=?", ("two",))
    assert legacy.execute("SELECT * FROM clip_deletions").fetchall() == []
    assert legacy.execute("SELECT * FROM line_deletions").fetchall() == [(5, 1)]


@pytest.mark.parametrize(
    "damage",
    [
        "UPDATE diary_layout SET signature='different'",
        "INSERT INTO diary_layout VALUES(2,'unexpected')",
        "CREATE TABLE other_diary(id TEXT)",
        "CREATE TABLE clip_deletions(clip TEXT,unexpected INTEGER)",
        "DROP TABLE speaker_jobs",
    ],
)
def test_unknown_layout_or_preexisting_table_remains_untouched(legacy, damage):
    legacy.connection.execute(damage)
    before = list(legacy.connection.iterdump())
    with pytest.raises(StorageError):
        legacy.upgrade(TARGET)
    assert list(legacy.connection.iterdump()) == before
    assert not legacy.created


def test_reject_new_schema_with_unrelated_changes(legacy):
    with pytest.raises(StorageError):
        legacy.upgrade(TARGET + "CREATE TABLE extra(id TEXT);")
    with pytest.raises(StorageError):
        legacy.upgrade(TARGET.replace("clip_deletions(", "clip_deletions(other TEXT,"))
    legacy.verify(OLD)
    assert not legacy.created


def test_failed_foreign_key_verification_does_not_advance_signature(legacy):
    legacy.bad_fk = True
    with pytest.raises(StorageError, match="外键"):
        legacy.upgrade(TARGET)
    legacy.verify(OLD)
    # Simulate MySQL's implicit DDL commit: the table remains, so a second
    # attempt must reject this partial migration instead of adopting it.
    with pytest.raises(StorageError, match="表清单"):
        legacy.upgrade(TARGET)
    legacy.verify(OLD)
    assert len(legacy.created) == 1


@pytest.mark.parametrize("from_011", [True, False])
def test_add_identity_tables_and_keep_existing_data(legacy, from_011):
    assert db.layout_id(CURRENT) == db.LAYOUT_012
    assert db.layout_id(TARGET) == db.LAYOUT_011
    if from_011:
        assert legacy.upgrade(TARGET)
        legacy.execute("INSERT INTO clip_deletions VALUES('two',1234)")
        legacy.created.clear()
    legacy.execute("INSERT INTO speaker_manual VALUES(5,'手动称呼')")
    legacy.connection.execute("INSERT INTO family_members(id,name) VALUES(8,'家人甲')")
    assert legacy.upgrade(CURRENT)
    assert len(legacy.created) == (2 if from_011 else 3)
    assert (
        "member_roles" in legacy.created[-2] and "manual_members" in legacy.created[-1]
    )
    legacy.recover(CURRENT)
    assert not legacy.upgrade(CURRENT)
    assert (
        legacy.execute("SELECT label FROM speaker_manual").fetchone()[0] == "手动称呼"
    )
    if from_011:
        assert legacy.execute("SELECT * FROM clip_deletions").fetchall() == [
            ("two", 1234)
        ]
    legacy.execute("INSERT INTO member_roles(member_id,role_code) VALUES(8,'孩子')")
    legacy.execute("INSERT INTO manual_members(line_id,member_id) VALUES(5,8)")
    legacy.execute("DELETE FROM family_members WHERE id=8")
    for table in ("member_roles", "manual_members"):
        assert not legacy.execute(f"SELECT 1 FROM {table}").fetchone()
    assert legacy.execute("SELECT * FROM speaker_manual").fetchall() == [
        (5, "手动称呼")
    ]
    with pytest.raises(StorageError):
        legacy.upgrade(TARGET)


def test_identity_migration_refuses_partial_or_unknown_target(legacy):
    assert legacy.upgrade(TARGET)
    with pytest.raises(StorageError):
        legacy.upgrade(CURRENT.replace("role_code TEXT", "role_code INTEGER"))
    legacy.execute("CREATE TABLE manual_members(line_id BIGINT)")
    with pytest.raises(StorageError, match="表清单"):
        legacy.upgrade(CURRENT)
    legacy.verify(TARGET)
    assert len(legacy.created) == 2


def test_identity_migration_does_not_sign_incomplete_install(legacy):
    assert legacy.upgrade(TARGET)
    legacy.bad_fk = True
    with pytest.raises(StorageError, match="外键"):
        legacy.upgrade(CURRENT)
    legacy.verify(TARGET)
    with pytest.raises(StorageError, match="表清单"):
        legacy.upgrade(CURRENT)
