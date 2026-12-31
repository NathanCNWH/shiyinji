"""Synthetic diary and isolated WAV paths. No live records, network or model access."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import (
    cloud,
    diary_ext,
    external_db,
    jobs,
    local_asr,
    members,
    remote_voice,
    retention,
    review,
)
from app.store import Store, schema

NOW = 1_800_000_000
DAYS = retention.RETENTION_SECONDS


@pytest.fixture
def diary(tmp_path, monkeypatch):
    monkeypatch.setenv("DIARY_ACCESS_KEY", "synthetic-only")
    monkeypatch.setenv("DIARY_LAN_HOST", "")
    monkeypatch.setenv("DIARY_LOCAL_ASR_ROOT", str(tmp_path / "unused"))
    return Store(tmp_path / "diary")


@pytest.fixture
def api(diary):
    app = FastAPI()
    diary_ext.install(app, lambda: diary)
    with TestClient(app) as client:
        yield client


def action(api, route):
    payload = {"confirm": True}
    if route.startswith("clip/") and route.endswith("/delete"):
        payload["retention_days"] = 30
    return api.post("/api/" + route, json=payload)


def insert(db, cid, *, text=None, done=1, original="", clean=None):
    db.execute(
        """INSERT OR IGNORE INTO recordings(id,name,start_ms,mode,state,created,fingerprint)
           VALUES('r','fixture',10,'clean','ready','','test-fingerprint')"""
    )
    db.execute(
        "INSERT INTO clips VALUES(?,'r',10,2010,?,?,?)",
        (cid, original, clean or f"{cid}/clean.wav", done),
    )
    if text is not None:
        return db.execute(
            "INSERT INTO lines(clip,start_ms,end_ms,speaker,text) VALUES(?,10,2010,'',?)",
            (cid, text),
        ).lastrowid


def track(diary, cid, name="clean.wav"):
    path = diary.root / "audio" / "r" / cid / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"synthetic")
    return path


def scalar(diary, sql):
    with diary.db() as db:
        return db.execute(sql).fetchone()[0]


def test_upgrade_grants_a_full_recovery_period_once_for_old_soft_deletions(diary):
    original = track(diary, "old")
    with diary.db() as db:
        insert(db, "old", text="合成原句")
        insert(db, "skip")
        db.execute("INSERT INTO clip_deletions VALUES('old',1),('skip',0)")
    retention.initialize(diary, NOW)
    retention.initialize(diary, NOW + DAYS - 1)
    assert scalar(diary, "SELECT deleted_at FROM clip_deletions WHERE clip='skip'") == 0
    assert scalar(diary, "SELECT deleted_at FROM clip_deletions WHERE clip='old'") == NOW
    assert not retention.purge_clip(diary, "old", NOW + DAYS - 1)
    assert original.is_file()
    assert retention.purge_clip(diary, "old", NOW + DAYS)


@pytest.mark.parametrize("text", ["System...", " S Y s, t e m！", "“系统”", "系，统。"])
def test_exact_placeholder(text):
    assert retention.placeholder(text)


@pytest.mark.parametrize(
    "text", ["系统升级", "system1", "a system", "SYSTÈM", "0", "…", "😃系统"]
)
def test_not_a_placeholder(text):
    assert not retention.placeholder(text)


def test_preview_is_read_only_and_restored_items_are_not_migrated_again(diary, api):
    a = track(diary, "a")
    b = track(diary, "b")
    with diary.db() as db:
        insert(db, "a")
        lid = insert(db, "b", text=" SySTem 。")
        edited = insert(db, "c", text="系统")
        db.execute(
            "INSERT INTO line_text_versions(line_id,version,text) VALUES(?,1,'确认文字')",
            (edited,),
        )
        insert(db, "d", text="这是系统。")
        insert(db, "e", done=0)
        insert(db, "f")
        db.execute(
            "INSERT INTO refinements(kind,target,state) VALUES('clip','f','done')"
        )
        insert(db, "g")
        db.execute(
            "INSERT INTO highlights VALUES('h','2026-12-30','g',10,2010,'','','','',1,1,1,1)"
        )
        insert(db, "h")
        db.execute("INSERT INTO trial_refs VALUES('h','历史对照')")
        insert(db, "i")
        db.execute("INSERT INTO clip_deletions VALUES('i',?)", (NOW - 100,))
        manual = insert(db, "j", text="系统")
        db.execute("INSERT INTO line_deletions VALUES(?,?)", (manual, NOW - 50))
    with diary.db() as db:
        db.execute("PRAGMA query_only=ON")
        before = retention.preview(db)
        assert before == {
            "initialized": False,
            "empty_clips": 1,
            "placeholder_lines": 1,
            "already_removed": 1,
            "already_hidden": 1,
        }
    assert retention.initialize(diary, NOW) == before
    assert scalar(diary, "SELECT deleted_at FROM clip_deletions WHERE clip='i'") == NOW
    assert scalar(diary, "SELECT deleted_at FROM clip_deletions WHERE clip='a'") == NOW
    assert (
        scalar(diary, f"SELECT deleted_at FROM line_deletions WHERE line_id={manual}")
        == NOW - 50
    )
    assert (
        scalar(diary, f"SELECT deleted_at FROM line_deletions WHERE line_id={lid}")
        == NOW
    )
    assert action(api, "clip/a/restore").is_success
    assert action(api, f"line/{lid}/restore").is_success
    assert retention.initialize(Store(diary.root), NOW + 500)["initialized"]
    assert scalar(diary, "SELECT COUNT(*) FROM clip_deletions") == 1
    assert scalar(diary, "SELECT COUNT(*) FROM line_deletions") == 1
    assert not retention.purge_clip(diary, "a", NOW + DAYS + 1)
    assert a.is_file() and b.is_file()


def test_per_clip_retention_and_favorite_and_sample_survive(diary, api, monkeypatch):
    clean, raw, other = (
        track(diary, "a"),
        track(diary, "a", "original.wav"),
        track(diary, "b"),
    )
    favorite = diary.root / "highlights" / "2026-12-30" / "h.wav"
    favorite.parent.mkdir(parents=True)
    favorite.write_bytes(b"independent")
    with diary.db() as db:
        lid = insert(db, "a", text="内容", original="a/original.wav")
        insert(db, "b", text="别的片段")
        db.execute(
            "INSERT INTO highlights VALUES('h','2026-12-30','a',10,2010,'','','','',1,?,?,1)",
            (lid, lid),
        )
        db.execute("INSERT INTO speaker_manual VALUES(?, '家人')", (lid,))
        db.execute("INSERT INTO family_members(id,name) VALUES(1,'家人')")
        db.execute(
            "INSERT INTO speaker_features VALUES(?,'version',2000,?,1)",
            (lid, b"feature"),
        )
        db.execute("INSERT INTO member_samples(line_id,member_id) VALUES(?,1)", (lid,))
        db.execute(
            "INSERT INTO line_text_versions(line_id,version,text) VALUES(?,1,'正文')",
            (lid,),
        )
    clock = [NOW]
    monkeypatch.setattr(retention.time, "time", lambda: clock[0])
    assert action(api, f"line/{lid}/delete").is_success
    assert not retention.purge_clip(diary, "a", NOW + DAYS + 1)
    assert clean.exists()
    assert action(api, "clip/a/delete").is_success
    clock[0] += 29 * 86400
    assert action(api, "clip/a/delete").is_success
    assert scalar(diary, "SELECT deleted_at FROM clip_deletions") == NOW
    assert not retention.purge_clip(diary, "a")
    assert action(api, "clip/a/restore").is_success
    assert scalar(diary, "SELECT COUNT(*) FROM line_deletions") == 1
    assert action(api, "clip/a/delete").is_success
    clock[0] += DAYS - 1
    assert not retention.purge_clip(diary, "a")
    assert clean.exists() and raw.exists()
    clock[0] += 1
    assert action(api, "clip/a/restore").status_code == 410
    assert retention.purge_clip(diary, "a")
    assert not retention.purge_clip(diary, "a")
    assert action(api, "clip/a/restore").status_code == 410
    assert not clean.exists() and not raw.exists()
    assert other.is_file() and favorite.read_bytes() == b"independent"
    assert scalar(diary, "SELECT fingerprint FROM recordings") == "test-fingerprint"
    assert scalar(diary, "SELECT COUNT(*) FROM highlights WHERE favorite=1") == 1
    for table in (
        "line_text_versions",
        "member_samples",
        "speaker_manual",
        "speaker_features",
    ):
        assert scalar(diary, f"SELECT COUNT(*) FROM {table}") == 1


def test_missing_track_cannot_be_restored_and_cleanup_is_idempotent(
    diary, api, monkeypatch
):
    monkeypatch.setattr(retention.time, "time", lambda: NOW)
    with diary.db() as db:
        insert(db, "a", text="词")
        db.execute("INSERT INTO clip_deletions VALUES('a',?)", (NOW,))
    assert action(api, "clip/a/restore").status_code == 409
    assert retention.purge_clip(diary, "a", NOW + DAYS)
    assert not retention.purge_clip(diary, "a", NOW + DAYS)


def test_release_retries_partial_io_failure_without_reviving_clip(diary, monkeypatch):
    with diary.db() as db:
        insert(db, "a", original="a/old.wav")
        db.execute("INSERT INTO clip_deletions VALUES('a',?)", (NOW,))
    clean, old = track(diary, "a"), track(diary, "a", "old.wav")
    original = retention._track
    calls = []

    def fail_second(audio, parts, *, remove=False):
        if remove:
            calls.append(parts)
            if len(calls) == 2:
                raise PermissionError("unavailable")
        return original(audio, parts, remove=remove)

    monkeypatch.setattr(retention, "_track", fail_second)
    assert not retention.purge_clip(diary, "a", NOW + DAYS)
    assert clean.exists() != old.exists()
    assert scalar(diary, "SELECT clean FROM clips") == "a/clean.wav"
    assert retention.purge_clip(diary, "a", NOW + DAYS)
    assert not clean.exists() and not old.exists()
    assert scalar(diary, "SELECT clean FROM clips") == ""


@pytest.mark.parametrize(
    "bad",
    [
        "../outside.wav",
        "/tmp/a.wav",
        "C:/audio.wav",
        "a/../b.wav",
        "a/not-a-wave.txt",
        "d\\x.wav",
    ],
)
def test_never_unlink_on_corrupt_metadata(diary, bad):
    clean = track(diary, "a")
    with diary.db() as db:
        insert(db, "a", original=bad)
        db.execute("INSERT INTO clip_deletions VALUES('a',?)", (NOW,))
    assert not retention.purge_clip(diary, "a", NOW + DAYS)
    assert clean.is_file()


def test_shared_wav_and_bounded_cleanup_cursor(diary, monkeypatch):
    monkeypatch.setattr(retention, "_BATCH", 1)
    shared, other = track(diary, "b"), track(diary, "c")
    with diary.db() as db:
        insert(db, "a", clean="b/clean.wav")
        insert(db, "b")
        insert(db, "c")
        db.execute("INSERT INTO clip_deletions VALUES('a',?)", (NOW,))
        db.execute("INSERT INTO clip_deletions VALUES('c',?)", (NOW,))
    assert retention.purge_batch(diary, now=NOW + DAYS) == "a"
    assert shared.exists() and other.exists()
    assert retention.purge_batch(diary, "a", now=NOW + DAYS) == "c"
    assert shared.exists() and not other.exists()
    assert retention.purge_batch(diary, "c", now=NOW + DAYS) == ""


def test_hardlinked_track_is_not_removed(diary):
    clean = track(diary, "a")
    other = clean.parent / "linked.wav"
    other.hardlink_to(clean)
    with diary.db() as db:
        insert(db, "a")
        db.execute("INSERT INTO clip_deletions VALUES('a',?)", (NOW,))
    assert not retention.purge_clip(diary, "a", NOW + DAYS)
    assert clean.is_file() and other.is_file()


def test_restore_cannot_race_an_expired_delete(diary, api, monkeypatch):
    clean = track(diary, "a")
    with diary.db() as db:
        insert(db, "a")
        db.execute("INSERT INTO clip_deletions VALUES('a',?)", (NOW - DAYS,))
    monkeypatch.setattr(retention.time, "time", lambda: NOW)
    entered, resume = Event(), Event()
    release = retention._release

    def wait_while_locked(*args):
        entered.set()
        assert resume.wait(5)
        return release(*args)

    monkeypatch.setattr(retention, "_release", wait_while_locked)
    with ThreadPoolExecutor(2) as pool:
        cleaner = pool.submit(retention.purge_clip, diary, "a")
        assert entered.wait(5)
        restore = pool.submit(action, api, "clip/a/restore")
        resume.set()
        assert cleaner.result(timeout=6)
        assert restore.result(timeout=6).status_code == 410
    assert not clean.exists()


def prepare_job(diary):
    file = track(diary, "a")
    with diary.db() as db:
        insert(db, "a", done=0)
        db.execute("UPDATE recordings SET state='queued'")
    return file


def fake_asr(monkeypatch, lines):
    monkeypatch.setattr(remote_voice, "enabled", lambda: True)
    monkeypatch.setattr(remote_voice, "ready", lambda: True)
    monkeypatch.setattr(review, "match", lambda *_: True)
    monkeypatch.setattr(
        local_asr,
        "transcribe",
        lambda _: [
            {
                "text": text,
                "speaker": "未确认",
                "start_ms": i * 300,
                "end_ms": i * 300 + 270,
            }
            for i, text in enumerate(lines)
        ],
    )


@pytest.mark.parametrize("empty", [[], ["..."], ["🫧", "，！？", "  "]])
def test_skip_successful_empty_clip_and_keep_dedup(diary, monkeypatch, empty):
    clean = prepare_job(diary)
    fake_asr(monkeypatch, empty)
    assert jobs.run_one(diary)
    assert not clean.exists()
    assert scalar(diary, "SELECT COUNT(*) FROM lines") == 0
    assert scalar(diary, "SELECT deleted_at FROM clip_deletions") == 0
    assert scalar(diary, "SELECT fingerprint FROM recordings") == "test-fingerprint"
    assert scalar(diary, "SELECT state FROM recordings") == "silent"
    assert not jobs.run_one(diary)


@pytest.mark.parametrize(
    "text",
    ["1", "好", "不", "是", "妈", "要", "对", "系统启动", "A", "嗯，行", "啊？不！"],
)
def test_even_one_letter_or_digit_preserves_the_source(diary, monkeypatch, text):
    clean = prepare_job(diary)
    fake_asr(monkeypatch, [text])
    assert jobs.run_one(diary)
    assert clean.exists()
    assert scalar(diary, "SELECT COUNT(*) FROM clip_deletions") == 0
    assert scalar(diary, "SELECT text FROM lines") == text


def test_new_placeholder_only_hidden_and_recoverable(diary, api, monkeypatch):
    retention.initialize(diary, NOW)
    clean = prepare_job(diary)
    fake_asr(monkeypatch, ["System！", "系 统。"])
    assert jobs.run_one(diary)
    assert scalar(diary, "SELECT COUNT(*) FROM line_deletions") == 2
    assert not retention.purge_clip(diary, "a", NOW + DAYS * 2)
    assert clean.exists()
    assert action(api, "line/1/restore").is_success
    retention.initialize(diary, NOW + DAYS * 2)
    assert scalar(diary, "SELECT COUNT(*) FROM line_deletions") == 1
    assert scalar(diary, "SELECT COUNT(*) FROM clip_deletions") == 0


@pytest.mark.parametrize(
    "error,state",
    [(remote_voice.Unavailable(), "queued"), (cloud.CloudError("格式错误"), "error")],
)
def test_outages_and_bad_audio_do_not_trigger_cleanup(diary, monkeypatch, error, state):
    clean = prepare_job(diary)
    fake_asr(monkeypatch, [])

    def failed(_):
        raise error

    monkeypatch.setattr(local_asr, "transcribe", failed)
    jobs.run_one(diary)
    assert clean.exists()
    assert scalar(diary, "SELECT COUNT(*) FROM clip_deletions") == 0
    assert scalar(diary, "SELECT state FROM recordings") == state


class Translated(external_db.Database):
    """Run vendor translations against a synthetic in-memory SQLite fixture."""

    def raw(self, sql, params=()):
        assert "?" not in sql
        if sql == "SELECT slot FROM diary_layout WHERE slot=1 FOR UPDATE":
            sql = "SELECT 1"
        return self.connection.execute(sql.replace("%s", "?"), params)


@pytest.mark.parametrize("engine", ["postgresql", "mysql"])
def test_retention_layout_unchanged_and_external_adapter_queries(engine, tmp_path):
    assert (
        external_db.layout_id(schema().removesuffix(members.IDENTITY_SCHEMA))
        == external_db.LAYOUT_011
    )
    assert external_db.layout_id(schema()) == external_db.LAYOUT_012
    with external_db.schema_model(schema()) as con:
        insert(con, "a")
        insert(con, "b", text="system.")
        insert(con, "c", text="嗯，嗯")
        insert(con, "d", text="呃……")
        con.execute(
            "INSERT INTO lines(clip,start_ms,end_ms,speaker,text) VALUES('d',1,2,'','好')"
        )
        con.commit()
        base = tmp_path / "media"
        (base / "audio").mkdir(parents=True)

        class Fixture:
            root = base

            @contextmanager
            def db(self):
                with con:
                    yield Translated(con, engine)

        store = Fixture()
        with store.db() as db:
            assert retention.preview(db)["empty_clips"] == 1
            plan = retention.preview_fillers(db)
            assert plan["trash_clips"] == plan["hide_lines"] == 1
        assert retention.initialize(store, NOW)["placeholder_lines"] == 1
        assert retention.initialize(store, NOW)["initialized"]
        assert retention.purge_clip(store, "a", NOW + DAYS)
        assert not retention.purge_clip(store, "b", NOW + DAYS)
        assert retention.purge_clip(store, "c", NOW + DAYS)
        assert not retention.purge_clip(store, "d", NOW + DAYS)
        with store.db() as db:
            assert retention.preview_fillers(db)["initialized"]
            assert db.execute("SELECT COUNT(*) FROM line_deletions").fetchone()[0] == 2


def test_large_migration_one_time_and_no_effect_on_recaps(diary):
    with diary.db() as db:
        insert(db, "a")
        db.executemany(
            "INSERT INTO lines(clip,start_ms,end_ms,speaker,text) VALUES('a',?,?,?,?)",
            [(i, i + 1, "未确认", "system!") for i in range(2169)],
        )
        db.execute("INSERT INTO recap_cursor(day,stamp) VALUES('2026-12-30','{}')")
    assert retention.initialize(diary, NOW)["placeholder_lines"] == 2169
    assert scalar(diary, "SELECT COUNT(*) FROM line_deletions") == 2169
    assert scalar(diary, "SELECT COUNT(*) FROM clip_deletions") == 0
    assert (
        scalar(diary, "SELECT stamp FROM recap_cursor WHERE day='2026-12-30'") == "{}"
    )
    assert retention.initialize(diary, NOW + 10)["placeholder_lines"] == 0


def test_empty_one_of_two_clips_keeps_its_sibling_ready(diary, monkeypatch):
    empty = prepare_job(diary)
    other = track(diary, "b")
    with diary.db() as db:
        insert(db, "b", done=0)
    fake_asr(monkeypatch, [])

    def draft(path):
        if path == empty:
            return []
        assert path == other
        return [{"text": "好。", "speaker": "未确认", "start_ms": 0, "end_ms": 1200}]

    monkeypatch.setattr(local_asr, "transcribe", draft)
    assert jobs.run_one(diary)
    assert not empty.exists() and other.is_file()
    assert scalar(diary, "SELECT state FROM recordings") == "ready"
    assert scalar(diary, "SELECT clip FROM lines") == "b"
    assert scalar(diary, "SELECT clip FROM clip_deletions") == "a"
    assert scalar(diary, "SELECT COUNT(*) FROM speaker_jobs") == 1


def test_invalid_timing_is_error_not_successful_silence(diary, monkeypatch):
    file = prepare_job(diary)
    fake_asr(monkeypatch, [])
    monkeypatch.setattr(
        local_asr,
        "transcribe",
        lambda _: [{"text": "字", "speaker": "未确认", "start_ms": 115, "end_ms": 14}],
    )
    assert jobs.run_one(diary)
    assert file.is_file() and scalar(diary, "SELECT done FROM clips") == 0
    assert scalar(diary, "SELECT COUNT(*) FROM clip_deletions") == 0
    assert scalar(diary, "SELECT state FROM recordings") == "error"


@pytest.mark.parametrize(
    "value", ["嗯", "嗯嗯", "嗯，嗯", "啊 ！唔…噢", "呃、额、哎、哼、哦。"]
)
def test_new_all_filler_draft_skips_audio_with_no_cloud_review(
    diary, monkeypatch, value
):
    file = prepare_job(diary)
    fake_asr(monkeypatch, [value, "  ", "！？", "哦。"])
    monkeypatch.setattr(
        review, "match", lambda *_: pytest.fail("unexpected speaker job")
    )
    assert jobs.run_one(diary)
    assert not file.exists()
    assert scalar(diary, "SELECT COUNT(*) FROM lines") == 0
    assert scalar(diary, "SELECT deleted_at FROM clip_deletions") == 0
    assert scalar(diary, "SELECT state FROM recordings") == "silent"
    assert scalar(diary, "SELECT fingerprint FROM recordings") == "test-fingerprint"
    assert scalar(diary, "SELECT COUNT(*) FROM refinements") == 0
    assert scalar(diary, "SELECT COUNT(*) FROM speaker_jobs") == 0


@pytest.mark.parametrize(
    "value",
    [
        "",
        "…",
        "0",
        "嗯啊呀",
        "哦！你来了",
        "嗯42",
        "啊A",
        "额外",
        "system",
        "系统",
        "嗯🌟",
    ],
)
def test_filler_matching_requires_only_the_exact_allowlist(value):
    assert not retention.filler(value)


def test_mixed_draft_keeps_times_and_only_visible_words_go_to_highlights(
    diary, api, monkeypatch
):
    retention.initialize(diary, NOW)
    file = prepare_job(diary)
    fake_asr(monkeypatch, ["嗯，嗯", "好", "哦", "啊！你来啦？", "1"])
    assert jobs.run_one(diary)
    assert file.exists()
    with diary.db() as db:
        assert list(
            map(tuple, db.execute("SELECT start_ms,end_ms,text FROM lines ORDER BY id"))
        ) == [
            (10, 280, "嗯，嗯"),
            (310, 580, "好"),
            (610, 880, "哦"),
            (910, 1180, "啊！你来啦？"),
            (1210, 1480, "1"),
        ]
        assert sorted(
            row[0] for row in db.execute("SELECT line_id FROM line_deletions")
        ) == [1, 3]
        assert not db.execute("SELECT 1 FROM clip_deletions").fetchone()
    picked = []
    monkeypatch.setattr(jobs, "providers", lambda _: (["fake"], []))
    monkeypatch.setattr(
        cloud, "pick", lambda rows, *_: picked.extend(r["text"] for r in rows) or []
    )
    assert jobs.render_day(diary, "1970-01-01") == "empty"
    assert picked == ["好", "啊！你来啦？", "1"]
    assert action(api, "line/1/restore").is_success
    retention.initialize(Store(diary.root), NOW + 3 * DAYS)
    picked.clear()
    jobs.render_day(diary, "1970-01-01")
    assert picked == ["嗯，嗯", "好", "啊！你来啦？", "1"]


def test_new_system_plus_fillers_never_destroys_audio(diary, api, monkeypatch):
    retention.initialize(diary, NOW)
    file = prepare_job(diary)
    fake_asr(monkeypatch, ["嗯嗯", "system.", "呃", "系 统"])
    assert jobs.run_one(diary)
    assert scalar(diary, "SELECT COUNT(*) FROM line_deletions") == 4
    assert scalar(diary, "SELECT COUNT(*) FROM clip_deletions") == 0
    assert action(api, "line/1/restore").is_success
    assert action(api, "line/2/restore").is_success
    retention.initialize(Store(diary.root), NOW + 2 * DAYS)
    assert not retention.purge_clip(diary, "a", NOW + 2 * DAYS)
    assert file.exists()
    assert scalar(diary, "SELECT COUNT(*) FROM line_deletions") == 2


def add_line(db, cid, text):
    return db.execute(
        "INSERT INTO lines(clip,start_ms,end_ms,speaker,text) VALUES(?,1010,1510,'未确认',?)",
        (cid, text),
    ).lastrowid


def test_filler_preview_with_old_migration_recycle_restore_and_restart(
    diary, api, monkeypatch
):
    first, second, third = [track(diary, c) for c in ("a", "b", "c")]
    with diary.db() as db:
        db.execute("INSERT INTO recap_cursor VALUES('retention1','300')")
        first_lid = insert(db, "a", text="嗯")
        second_lid = add_line(db, "a", "嗯，嗯")
        db.execute("INSERT INTO speaker_jobs(clip,state) VALUES('a','done')")
        hidden = insert(db, "b", text="系统")
        db.execute("INSERT INTO line_deletions VALUES(?,300)", (hidden,))
        filler = add_line(db, "b", "呃")
        restored = insert(db, "c", text="system.")
        add_line(db, "c", "哎")
    with diary.db() as db:
        db.execute("PRAGMA query_only=ON")
        assert retention.preview_fillers(db) == {
            "initialized": False,
            "trash_clips": 1,
            "trash_lines": 2,
            "hide_clips": 2,
            "hide_lines": 2,
            "protected_lines": 0,
        }
    retention.initialize(diary, NOW)
    with diary.db() as db:
        assert list(
            map(tuple, db.execute("SELECT clip,deleted_at FROM clip_deletions"))
        ) == [("a", NOW)]
        assert not db.execute(
            "SELECT 1 FROM line_deletions WHERE line_id IN (?,?,?)",
            (first_lid, second_lid, restored),
        ).fetchone()
        assert (
            db.execute(
                "SELECT deleted_at FROM line_deletions WHERE line_id=?", (hidden,)
            ).fetchone()[0]
            == 300
        )
        assert db.execute("SELECT COUNT(*) FROM line_deletions").fetchone()[0] == 3
    assert first.exists() and second.exists() and third.exists()
    assert not retention.purge_clip(diary, "a", NOW + DAYS - 1)
    monkeypatch.setattr(retention.time, "time", lambda: NOW + DAYS - 1)
    assert action(api, "clip/a/restore").is_success
    assert action(api, f"line/{filler}/restore").is_success
    retention.initialize(Store(diary.root), NOW + DAYS * 3)
    with diary.db() as db:
        assert retention.preview_fillers(db)["initialized"]
        assert not db.execute("SELECT 1 FROM clip_deletions").fetchone()
        assert db.execute("SELECT COUNT(*) FROM line_deletions").fetchone()[0] == 2
        assert [
            r[0]
            for r in db.execute(
                "SELECT text FROM lines WHERE clip='a' AND id NOT IN (SELECT line_id FROM line_deletions) ORDER BY id"
            )
        ] == ["嗯", "嗯，嗯"]
    assert not retention.purge_clip(diary, "a", NOW + DAYS * 3)
    assert first.exists() and second.exists() and third.exists()


@pytest.mark.parametrize(
    "kind",
    [
        "hidden",
        "edit",
        "manual",
        "sample",
        "match",
        "exclusion",
        "review_line",
        "review_clip",
        "highlight",
        "favorite",
        "comparison",
        "reference",
        "rematch",
        "speaker_waiting",
    ],
)
def test_historical_protected_filler_never_recycled(diary, kind):
    audio = track(diary, "a")
    with diary.db() as db:
        lid = insert(db, "a", text="嗯")
        if kind == "hidden":
            db.execute("INSERT INTO line_deletions VALUES(?,300)", (lid,))
        if kind == "edit":
            db.execute(
                "INSERT INTO line_text_versions(line_id,version,text) VALUES(?,1,'改过')",
                (lid,),
            )
        if kind == "manual":
            db.execute("INSERT INTO speaker_manual VALUES(?,'家人')", (lid,))
        if kind in ("sample", "match"):
            db.execute("INSERT INTO family_members(id,name) VALUES(1,'家人')")
            db.execute(
                "INSERT INTO speaker_features VALUES(?,'version',2000,?,1)",
                (lid, b"feature"),
            )
            table = "member_samples" if kind == "sample" else "member_matches"
            db.execute(f"INSERT INTO {table}(line_id,member_id) VALUES(?,1)", (lid,))
        if kind == "exclusion":
            db.execute("INSERT INTO member_exclusions VALUES(?)", (lid,))
        if kind in ("review_line", "review_clip"):
            db.execute(
                "INSERT INTO refinements(kind,target,state,result) VALUES(?,?,'done','[]')",
                ("line", str(lid)) if kind == "review_line" else ("clip", "a"),
            )
        if kind in ("highlight", "favorite"):
            db.execute(
                "INSERT INTO highlights VALUES('h','2026-12-30','a',10,2010,'','','','',?,?,?,1)",
                (int(kind == "favorite"), lid, lid),
            )
        if kind == "comparison":
            db.execute(
                "INSERT INTO trials(clip,engine,track,state) VALUES('a','qwen','clean','done')"
            )
        if kind == "reference":
            db.execute("INSERT INTO trial_refs VALUES('a','参考')")
        if kind == "rematch":
            db.execute("INSERT INTO member_rematch VALUES('a')")
        if kind == "speaker_waiting":
            db.execute("INSERT INTO speaker_jobs(clip,state) VALUES('a','queued')")
        result = retention.preview_fillers(db)
        assert (
            result["protected_lines"] == 1
            and result["trash_clips"] == result["hide_lines"] == 0
        )
    retention.initialize(diary, NOW)
    assert scalar(diary, "SELECT COUNT(*) FROM clip_deletions") == 0
    assert scalar(diary, "SELECT COUNT(*) FROM line_deletions") == int(kind == "hidden")
    assert not retention.purge_clip(diary, "a", NOW + DAYS)
    assert audio.exists()


@pytest.mark.parametrize(
    "state", ["queued", "waiting", "error", "working", "matching", "transcribing"]
)
def test_legacy_unsuccessful_or_partial_recording_untouched(diary, state):
    with diary.db() as db:
        insert(db, "a", text="啊")
        db.execute("UPDATE recordings SET state=?", (state,))
    retention.initialize(diary, NOW)
    assert scalar(diary, "SELECT COUNT(*) FROM clip_deletions") == 0
    assert scalar(diary, "SELECT COUNT(*) FROM line_deletions") == 0


def test_existing_manual_deletions_never_restarted(diary):
    with diary.db() as db:
        # A database already using the 30-day policy must keep its original expiry.
        db.execute("INSERT INTO recap_cursor VALUES('retention1','100')")
        old = insert(db, "a", text="嗯")
        db.execute("INSERT INTO line_deletions VALUES(?,222)", (old,))
        visible = add_line(db, "a", "嗯嗯")
        insert(db, "b", text="哦")
        db.execute("INSERT INTO clip_deletions VALUES('b',333)")
    retention.initialize(diary, NOW)
    assert scalar(diary, "SELECT COUNT(*) FROM clip_deletions") == 1
    assert scalar(diary, "SELECT deleted_at FROM clip_deletions WHERE clip='b'") == 333
    assert (
        scalar(diary, f"SELECT deleted_at FROM line_deletions WHERE line_id={old}")
        == 222
    )
    assert (
        scalar(diary, f"SELECT deleted_at FROM line_deletions WHERE line_id={visible}")
        == NOW
    )


@pytest.mark.parametrize("value", ["。", "！", "…", "。 ， ", "...", "  «» ", "……？！"])
def test_punctuation_only(value):
    assert retention.only_punctuation(value)


@pytest.mark.parametrize(
    "value", ["", " ", "？不。", "1。", "🎵", "好", "A!", "有人吗？", "嗯。"]
)
def test_punctuation_does_not_match_real_content(value):
    assert not retention.only_punctuation(value)


def test_punctuation_preflight_trash_hide_restore_and_idempotency(diary, api):
    retention.initialize(diary, NOW - 900)
    track(diary, "a")
    track(diary, "b")
    with diary.db() as db:
        db.execute("DELETE FROM recap_cursor WHERE day='punct1'")
        lid = insert(db, "a", text="。")
        second = insert(db, "b", text="！")
        db.execute(
            "INSERT INTO lines(clip,start_ms,end_ms,speaker,text) VALUES('b',1010,1910,'','好。')"
        )
        third = insert(db, "c", text="。")
        db.execute(
            "INSERT INTO line_text_versions(line_id,version,text) VALUES(?,1,'用户修订')",
            (third,),
        )
        manual = insert(db, "d", text="…")
        db.execute(
            "INSERT INTO speaker_manual(line_id,label) VALUES(?,'手工')", (manual,)
        )
        insert(db, "e", text="。", done=0)
        marked = insert(db, "f", text="系统")
        db.execute(
            "INSERT INTO line_deletions(line_id,deleted_at) VALUES(?,?)",
            (marked, NOW - 300),
        )
        other = db.execute(
            "INSERT INTO lines(clip,start_ms,end_ms,speaker,text) VALUES('f',1010,1910,'','。')"
        ).lastrowid
        insert(db, "g", text="。")
        db.execute(
            "INSERT INTO highlights VALUES('h','2026-12-30','g',10,2010,'','','','',1,1,2,1)"
        )
        db.execute("PRAGMA query_only=ON")
        counts = retention.preview_punctuation(db)
        assert counts["trash_clips"] == counts["trash_lines"] == 1
        assert counts["hide_clips"] == counts["hide_lines"] == 2
        assert counts["protected_lines"] == 3
    retention.initialize(diary, NOW)
    with diary.db() as db:
        assert list(map(tuple, db.execute("SELECT * FROM clip_deletions"))) == [
            ("a", NOW)
        ]
        assert {r[0] for r in db.execute("SELECT line_id FROM line_deletions")} == {
            second,
            marked,
            other,
        }
        assert (
            db.execute("SELECT text FROM lines WHERE id=?", (lid,)).fetchone()[0]
            == "。"
        )
    assert action(api, "clip/a/restore").is_success
    assert action(api, f"line/{second}/restore").is_success
    retention.initialize(diary, NOW + 1)
    assert scalar(diary, "SELECT COUNT(*) FROM clip_deletions") == 0
    assert scalar(diary, "SELECT COUNT(*) FROM line_deletions") == 2
    assert (diary.root / "audio/r/a/clean.wav").is_file()


@pytest.mark.parametrize('text',[
    '<asr_text>', '<ASR_TEXT>system', '<asr_text> system。', '<|endoftext|>Human:',
    ' <|endoftext|> HUMAN： ', 'Huh.', 'HMM...', 'hmm！', 'Hmm。'
])
def test_stray_asr_controls_and_isolated_english_fillers(text):
    assert retention.asr_artifact(text)


@pytest.mark.parametrize('text',[
    '系统', 'system', '提到了一个系统。', '提纲', '提出', '不', '我没听懂 Huh.',
    'Huh, really?', 'Hmm 你好', 'H.M.M.', 'human:', 'assistant', '<asrtext>',
    '<asr_text>系统需要更新', '<|endoftext|>Human: 有人吗？', 'Humming', '100'
])
def test_artifact_filter_does_not_delete_meaningful_sentences(text):
    assert not retention.asr_artifact(text)


def test_new_artifacts_disappear_without_storing_or_trashing_only_draft(diary, monkeypatch):
    clean=prepare_job(diary)
    fake_asr(monkeypatch,['<asr_text>', 'Hmm.', '<|endoftext|>Human:', 'Huh.'])
    assert jobs.run_one(diary)
    assert not clean.exists()
    assert scalar(diary,'SELECT COUNT(*) FROM lines')==0
    assert scalar(diary,'SELECT deleted_at FROM clip_deletions')==0
    assert scalar(diary,'SELECT state FROM recordings')=='silent'


def test_new_mixed_draft_preserves_real_text_and_reversible_system(diary, monkeypatch):
    clean=prepare_job(diary)
    fake_asr(monkeypatch,['<asr_text>system', 'Huh.', '系统','提到了一个系统。'])
    assert jobs.run_one(diary)
    assert clean.is_file()
    with diary.db() as db:
        assert [r[0] for r in db.execute('SELECT text FROM lines ORDER BY id')]==['系统','提到了一个系统。']
        assert db.execute('SELECT deleted_at FROM line_deletions').fetchone()[0]>0


def test_mixed_and_whole_artifact_cleanup_is_idempotent_and_not_recoverable(diary,api):
    files=[track(diary,cid) for cid in ['a','b','c']]
    with diary.db() as db:
        insert(db,'a',text='<asr_text>')
        mixed=insert(db,'b',text=' Hmm. ')
        normal=insert(db,'c',text='提到了一个系统。')
        db.execute("INSERT INTO lines(clip,start_ms,end_ms,speaker,text) VALUES('b',20,1010,'','好呀。')")
        before=db.total_changes
        report=retention.preview_artifacts(db)
        assert db.total_changes==before and report['trash_clips']==report['hide_lines']==1
    assert all(p.exists() for p in files)
    report=retention.remove_artifacts(diary)
    assert report['released']==1 and report['pending_release']==0
    assert not files[0].exists() and files[1].exists() and files[2].exists()
    with diary.db() as db:
        assert db.execute("SELECT deleted_at FROM clip_deletions WHERE clip='a'").fetchone()[0]==0
        assert db.execute("SELECT deleted_at FROM line_deletions WHERE line_id=?",(mixed,)).fetchone()[0]==0
        assert db.execute("SELECT text FROM lines WHERE id=?",(normal,)).fetchone()[0]=='提到了一个系统。'
        assert db.execute("SELECT state FROM recordings").fetchone()[0]=='ready'
        assert db.execute("SELECT text FROM lines WHERE clip='b' AND id<>?",(mixed,)).fetchone()[0]=='好呀。'
    assert action(api,f'line/{mixed}/restore').status_code==410
    assert action(api,'clip/a/restore').status_code==410
    assert retention.remove_artifacts(diary)['initialized']


def test_artifact_cleanup_respects_all_sources_and_manual_decisions(diary):
    import json
    with diary.db() as db:
        marked=insert(db,'marked',text='<asr_text>')
        db.execute("INSERT INTO recap_cursor VALUES(?,?)",(f'mark:1970-01-01:{marked}','1'))
        edited=insert(db,'edited',text='<asr_text>system')
        db.execute("INSERT INTO line_text_versions(line_id,version,text) VALUES(?,1,'真话')",(edited,))
        manual=insert(db,'manual',text='Huh.')
        db.execute("INSERT INTO speaker_manual VALUES(?,'已更正')",(manual,))
        sample=insert(db,'sample',text='Hmm.')
        db.execute("INSERT INTO family_members(name) VALUES('测试')")
        db.execute("INSERT INTO speaker_features(line_id,signature,voiced_ms) VALUES(?,'a',2200)",(sample,))
        db.execute("INSERT INTO member_samples(line_id,member_id) VALUES(?,1)",(sample,))
        first=insert(db,'one',text='Huh.')
        second=insert(db,'two',text='<asr_text>')
        db.execute("""INSERT INTO highlights(id,day,clip,start_ms,end_ms,title,category,reason,quote,first_line,last_line)
          VALUES('abc','1970-01-01','one',10,2010,'x','x','x','x',?,?)""",(first,second))
        db.execute("INSERT INTO recap_cursor VALUES('sources:abc',?)",(json.dumps([{'clip':'one'},{'clip':'two'}]),))
    report=retention.remove_artifacts(diary)
    assert report['released']==report['hide_lines']==0
    assert report['protected_lines']==6
    assert scalar(diary,'SELECT COUNT(*) FROM member_samples')==1
    assert scalar(diary,'SELECT COUNT(*) FROM clip_deletions')==0


def test_artifact_cleanup_shared_audio_keeps_remaining_owner(diary):
    p=track(diary,'a')
    with diary.db() as db:
        insert(db,'a',text='Huh.')
        insert(db,'b',text='这里还有其他发言',clean='a/clean.wav')
    retention.remove_artifacts(diary)
    assert p.is_file()
    assert scalar(diary,"SELECT clean FROM clips WHERE id='b'")=='a/clean.wav'


def test_cleanup_protects_highlight_range_but_not_an_unrelated_line(diary):
    wav=track(diary,"x")
    with diary.db() as db:
        first=insert(db,"x",text='说了件有趣的事')
        linked=db.execute("INSERT INTO lines(clip,start_ms,end_ms,speaker,text) VALUES('x',400,800,'','Hmm.')").lastrowid
        stray=db.execute("INSERT INTO lines(clip,start_ms,end_ms,speaker,text) VALUES('x',1200,1600,'','<asr_text>')").lastrowid
        db.execute("""INSERT INTO highlights(id,day,clip,start_ms,end_ms,title,category,reason,quote,first_line,last_line)
           VALUES('ff','1970-01-01','x',10,800,'t','c','r','q',?,?)""",(first,linked))
    summary=retention.remove_artifacts(diary)
    assert summary["protected_lines"]==summary["hide_lines"]==1 and wav.is_file()
    assert scalar(diary,"SELECT line_id FROM line_deletions")==stray
    assert scalar(diary,"SELECT count(*) FROM highlights")==1
