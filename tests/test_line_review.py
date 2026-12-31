"""Sentence review with synthetic, distinguishable PCM and no live providers."""

import io
import wave
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from app import cloud, jobs, main, remote_voice, review, speakers
from app.store import TZ, Store

DAY = "2026-03-01"
BASE = int(datetime(2026, 3, 1, 23, 59, 59, tzinfo=TZ).timestamp()) * 1000 + 687
# The middle line crosses midnight. Only the last millisecond is partial.
WINDOWS = [(0, 173), (173, 421), (421, 1321)]
PCM = b"\x09\x00" * (173 * 16) + b"\x24\x00" * (248 * 16) + b"\xd4\x00" * (900 * 16 - 7)
AUTH = {"confirm": True}
REVIEW = "/api/refine/line/2"
EDIT = "/api/line/2/text"


def write(path, pcm, hz=16000):
    with wave.open(str(path), "wb") as w:
        w.setparams((1, 2, hz, 0, "NONE", ""))
        w.writeframes(pcm)


def clean(store):
    return store.root / "audio/import/000001/clean.wav"


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("DIARY_LAN_HOST", "")
    monkeypatch.setenv("DIARY_ACCESS_KEY", "synthetic-web-password")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "synthetic-test-asr")
    for prefix in ("LLM_", "LLM_FALLBACK_"):
        for field in ("BASE_URL", "API_KEY", "MODEL"):
            monkeypatch.setenv(prefix + field, "")
    monkeypatch.setattr(speakers, "available", lambda: False)
    monkeypatch.setattr(remote_voice, "enabled", lambda: False)
    monkeypatch.setattr(cloud, "transcribe", Mock(return_value=[]))
    monkeypatch.setattr(cloud, "pick", Mock(return_value=[]))
    monkeypatch.setattr(
        httpx.HTTPTransport, "handle_request", lambda *_: pytest.fail("network")
    )
    with TestClient(
        main.application(tmp_path, worker=False), headers={"X-Diary": "1"}
    ) as client:
        assert client.post(
            "/api/login", json={"key": "synthetic-web-password"}
        ).is_success
        store = client.app.state.store
        track = clean(store)
        track.parent.mkdir(parents=True)
        write(track, PCM)
        write(track.with_name("original.wav"), b"\xff\x7f" * (1321 * 16))
        with store.db() as db:
            db.execute(
                """INSERT INTO recordings(id,name,start_ms,mode,state,created)
                          VALUES('import','synthetic',?,'clean','ready','test')""",
                (BASE - 3000,),
            )
            db.execute(
                """INSERT INTO clips(id,parent,start_ms,end_ms,original,clean,done)
                          VALUES('clip','import',?,?,'000001/original.wav','000001/clean.wav',1)""",
                (BASE, BASE + 1321),
            )
            db.executemany(
                """INSERT INTO lines(id,clip,start_ms,end_ms,speaker,text)
                            VALUES(?,'clip',?,?,'原编号',?)""",
                [
                    (i, BASE + start, BASE + end, f"初稿{i}")
                    for i, (start, end) in enumerate(WINDOWS, 1)
                ],
            )
            db.execute("INSERT INTO speaker_manual(line_id,label) VALUES(2,'手工称呼')")
            db.execute(
                """INSERT INTO highlights VALUES('star',?,'clip',?,?,'标题','类别',
                          '原因','收藏原文',1,1,2,1)""",
                (DAY, BASE, BASE + 421),
            )
        yield client


def line(api):
    day = api.get("/api/day", params={"day": DAY}).json()
    return next(row for row in day["lines"] if row["id"] == 2)


def submit(api):
    response = api.post(REVIEW, json=AUTH)
    assert response.is_success, response.text
    return response


@pytest.mark.parametrize("lid", [1, 2, 3])
def test_preview_is_byte_identical_to_only_the_selected_clean_interval(api, lid):
    store = api.app.state.store
    start, end = WINDOWS[lid - 1]
    response = api.get(f"/api/audio/line/{lid}")
    assert response.is_success and response.headers["content-type"].startswith(
        "audio/wav"
    )
    assert "no-store" in response.headers["cache-control"]
    with wave.open(io.BytesIO(response.content), "rb") as w:
        assert w.getparams()[:3] == (1, 2, 16000)
        assert w.readframes(w.getnframes()) == PCM[start * 32 : end * 32]
    cloud.transcribe.assert_not_called()
    assert not review.run_one(store)
    sent = []

    def collect(path, key):
        sent.append((path, path.read_bytes()))
        return []

    cloud.transcribe.side_effect = collect
    assert api.post(f"/api/refine/line/{lid}", json=AUTH).is_success
    assert review.run_one(store)
    ((path, sent_bytes),) = sent
    assert sent_bytes == response.content and not path.exists()
    assert not list((store.root / "inbox").iterdir())
    assert clean(store).is_file() and clean(store).with_name("original.wav").is_file()


def test_local_listen_without_key_confirmation_validation_and_login(api, monkeypatch):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "")
    assert api.get("/api/audio/line/2").is_success
    assert api.post(REVIEW, json=AUTH).status_code == 409
    monkeypatch.setenv("DASHSCOPE_API_KEY", "synthetic-test-asr")
    for bad in ({}, {"confirm": 1}, {"confirm": "true"}, {"confirm": False}):
        assert api.post(REVIEW, json=bad).status_code == 400
    for key in ("0", "02", "-1", "2.0", "２", str(2**63), "9" * 100):
        assert api.post("/api/refine/line/" + key, json=AUTH).status_code == 400
        assert api.get("/api/audio/line/" + key).status_code == 400
    assert api.post("/api/refine/line/54321", json=AUTH).status_code == 404
    assert (
        api.post(
            "/api/line/54321/text", json={"version": 0, "text": "新稿"}
        ).status_code
        == 404
    )
    assert api.post("/api/logout").is_success
    assert api.get("/api/audio/line/2").status_code == 401
    assert api.post(REVIEW, json=AUTH).status_code == 401
    assert api.post(EDIT, json={"text": "新稿", "version": 0}).status_code == 401
    assert not review.run_one(api.app.state.store)
    cloud.transcribe.assert_not_called()


@pytest.mark.parametrize(
    "mode",
    [
        "lost",
        "unready",
        "reversed",
        "fractional",
        "early",
        "late",
        "short",
        "rate",
        "alias",
        "outside",
    ],
)
def test_invalid_bounds_and_files_never_fall_back_to_full_or_original(api, mode):
    store = api.app.state.store
    path = clean(store)
    with store.db() as db:
        if mode == "lost":
            path.unlink()
        elif mode == "unready":
            db.execute("UPDATE clips SET done=0")
        elif mode == "reversed":
            db.execute("UPDATE lines SET end_ms=start_ms WHERE id=2")
        elif mode == "fractional":
            db.execute("UPDATE lines SET start_ms=start_ms+0.25 WHERE id=2")
        elif mode == "early":
            db.execute("UPDATE lines SET start_ms=? WHERE id=2", (BASE - 1,))
        elif mode == "late":
            db.execute("UPDATE lines SET end_ms=? WHERE id=2", (BASE + 1322,))
        elif mode == "short":
            write(path, PCM[: 420 * 32])
        elif mode == "rate":
            write(path, PCM, hz=8000)
        elif mode == "alias":
            db.execute("UPDATE clips SET clean=original")
        elif mode == "outside":
            write(store.root / "audio/wrong.wav", PCM)
            db.execute("UPDATE clips SET clean='../wrong.wav'")
    assert api.get("/api/audio/line/2").status_code in (400, 404)
    assert api.post(REVIEW, json=AUTH).status_code in (400, 404)
    assert not review.run_one(store)
    cloud.transcribe.assert_not_called()


def test_worker_revalidates_after_queue_and_deletes_temporary_wav_on_error(api, caplog):
    store = api.app.state.store
    submit(api)
    path = clean(store)
    path.unlink()
    assert review.run_one(store)
    cloud.transcribe.assert_not_called()
    assert line(api)["refine"]["state"] == "error"
    write(path, PCM)
    submit(api)
    cloud.transcribe.side_effect = OSError("private-audio-data")
    assert review.run_one(store)
    assert not cloud.transcribe.call_args.args[0].exists()
    assert not list((store.root / "inbox").iterdir())
    assert "private-audio-data" not in str(line(api)) + caplog.text
    assert not review.run_one(store)


def test_idempotent_candidate_preserves_edit_identity_and_favorite(api):
    store = api.app.state.store
    original = line(api)
    assert original["text"] == original["initial_text"] == "初稿2"
    assert original["text_version"] == 0 and original["refine"] == {}
    submit(api)
    submit(api)
    assert line(api)["refine"]["state"] == "queued"

    def reply(path, key):
        # Simulate editing while the provider is still working, then a late result.
        assert line(api)["refine"]["state"] == "working"
        submit(api)
        assert api.post(EDIT, json={"text": " 手写稿  ", "version": 0}).json() == {
            "ok": True
        }
        return [
            {
                "start_ms": 5,
                "end_ms": 75,
                "text": "第一部分",
                "speaker": "错误云端编号",
            },
            {
                "start_ms": 75,
                "end_ms": 310,
                "text": "第二部分",
                "speaker": "错误云端编号",
            },
        ]

    cloud.transcribe.side_effect = reply
    assert review.run_one(store)
    submit(api)
    assert not review.run_one(store)
    assert cloud.transcribe.call_count == 1
    current = line(api)
    assert current["id"] == original["id"] and current["speaker"] == "手工称呼"
    assert current["text"] == "手写稿" and current["text_version"] == 1
    candidate = current["refine"]
    assert candidate["state"] == "done" and candidate["text"] == "第一部分\n第二部分"
    assert candidate["lines"] == [
        {"text": "第一部分", "start_ms": BASE + 178, "end_ms": BASE + 248},
        {"text": "第二部分", "start_ms": BASE + 248, "end_ms": BASE + 421},
    ]
    assert api.post(EDIT, json={"version": 0, "text": "旧页面"}).status_code == 409
    assert api.post(EDIT, json={"version": 1, "text": candidate["text"]}).is_success
    updated = line(api)
    assert updated["initial_text"] == "初稿2" and updated["text"] == candidate["text"]
    assert updated["text_version"] == 2 and updated["refine"] == candidate
    with store.db() as db:
        assert db.execute("SELECT text FROM lines WHERE id=2").fetchone()[0] == "初稿2"
        history = db.execute(
            "SELECT version,text FROM line_text_versions WHERE line_id=2 ORDER BY version"
        )
        assert [tuple(row) for row in history] == [
            (0, "初稿2"),
            (1, "手写稿"),
            (2, candidate["text"]),
        ]
        assert tuple(
            db.execute(
                "SELECT quote,favorite,first_line,last_line FROM highlights"
            ).fetchone()
        ) == ("收藏原文", 1, 1, 2)
        assert db.execute("SELECT COUNT(*) FROM refinements").fetchone()[0] == 1
        selected = [{"id": 2, "text": "初稿2", "recording_id": "clip"}]
        review.effective_texts(db, selected)
        assert selected == [
            {"id": 2, "text": candidate["text"], "recording_id": "clip"}
        ]


def test_downtime_no_automatic_resubmission_and_explicit_retry(api):
    store = api.app.state.store
    submit(api)
    with store.db() as db:
        db.execute("UPDATE refinements SET state='working'")
    restarted = Store(store.root)
    assert not review.run_one(restarted)
    assert line(api)["refine"]["state"] == "error"
    cloud.transcribe.assert_not_called()
    submit(api)
    assert review.run_one(restarted)
    assert line(api)["refine"]["state"] == "done"
    assert cloud.transcribe.call_count == 1


def test_versions_trim_limit_and_competing_editors(api):
    for bad in (
        {"text": ""},
        {"text": "\t  "},
        {"text": "太" * 2001},
        {"text": 12},
        {"version": False},
        {"version": "0"},
        {"version": -1},
    ):
        assert (
            api.post(EDIT, json={"version": 0, "text": "样本", **bad}).status_code
            == 400
        )
    assert api.post(EDIT, json={"text": "缺版本"}).status_code == 400
    assert api.post(EDIT, json={"version": 0}).status_code == 400
    assert api.post(EDIT, json={"version": 0, "text": "初稿2"}).is_success
    assert line(api)["text_version"] == 0
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(
            pool.map(
                lambda t: api.post(EDIT, json={"version": 0, "text": t}).status_code,
                ["新甲", "新乙"],
            )
        )
    assert sorted(statuses) == [200, 409]
    assert api.post(EDIT, json={"version": 1, "text": "图" * 2000}).is_success
    assert line(api)["text_version"] == 2
    cloud.transcribe.assert_not_called()


def test_day_summary_only_gets_effective_text_not_rejected_candidate(api):
    store = api.app.state.store
    store.save_config(
        {
            "LLM_BASE_URL": "https://example.invalid/v1",
            "LLM_MODEL": "mock",
            "LLM_API_KEY": "test-key",
        }
    )
    submit(api)
    cloud.transcribe.return_value = [
        {"start_ms": 0, "end_ms": 10, "text": "未采纳的内容"}
    ]
    assert review.run_one(store)
    assert api.post(EDIT, json={"version": 0, "text": "实际采用"}).is_success
    jobs.render_day(store, DAY)
    row = next(x for x in cloud.pick.call_args.args[0] if x["id"] == 2)
    assert row["text"] == "实际采用"
    assert not {"initial_text", "text_version", "refine"}.intersection(row)


def test_batches_do_not_drop_or_mix_edits_or_review_results(api):
    store = api.app.state.store
    with store.db() as db:
        db.executemany(
            """INSERT INTO lines(id,clip,start_ms,end_ms,speaker,text)
               VALUES(?,'clip',?,?,'未确认','初稿')""",
            [(i, BASE, BASE + 1) for i in range(4, 1004)],
        )
        db.execute(
            """INSERT INTO refinements(kind,target,state)
               VALUES ('line','801','queued'),('clip','401','working')"""
        )
    assert api.post(
        "/api/line/401/text", json={"version": 0, "text": "修改"}
    ).is_success
    rows = [{"id": i} for i in range(1, 1004)]
    with store.db() as db:
        review.decorate_lines(db, rows)
    assert rows[400]["text"] == "修改" and rows[400]["refine"] == {}
    assert rows[800]["text"] == "初稿" and rows[800]["refine"]["state"] == "queued"
    assert rows[-1]["text_version"] == 0


def test_hearing_boost_is_only_for_listening_and_does_not_change_source(api):
    st = api.app.state.store
    path = clean(st)
    before = path.read_bytes()
    url = "/api/audio/line/1"
    plain = api.get(url)
    enhanced = api.get(url + "?enhance=1")
    assert enhanced.status_code == 200 and enhanced.headers["accept-ranges"] == "bytes"
    assert "no-store" in enhanced.headers["cache-control"]
    assert (
        len(plain.content)
        == len(enhanced.content)
        == int(enhanced.headers["content-length"])
    )
    with wave.open(io.BytesIO(enhanced.content)) as f:
        assert f.getnframes() == 173 * 16
        assert f.readframes(f.getnframes()) == (9 * 32).to_bytes(2, "little") * (
            173 * 16
        )
    assert plain.content == api.get(url + "?enhance=0").content
    assert (
        api.get("/api/audio/clip/original?enhance=1").content
        == path.with_name("original.wav").read_bytes()
    )
    assert path.read_bytes() == before
    assert sorted(p.name for p in path.parent.iterdir()) == [
        "clean.wav",
        "original.wav",
    ]
    assert api.post("/api/refine/line/1", json=AUTH).is_success
    captured = []
    cloud.transcribe.side_effect = lambda p, key: captured.append(p.read_bytes()) or []
    assert review.run_one(st)
    assert captured == [plain.content]


@pytest.mark.parametrize(
    "url",
    [
        "/api/audio/line/3",
        "/api/audio/line/3?enhance=1",
        "/api/audio/clip/clean?enhance=1",
    ],
)
def test_preview_single_range_seeks_match_full_read_even_mid_sample(api, url):
    en = api.get(url)
    assert en.status_code == 200
    total = len(en.content)
    assert total == int(en.headers["content-length"])
    assert en.content[:4] == b"RIFF"
    for value, lo, hi in [
        ("0-1", 0, 2),
        ("0-43", 0, 44),
        ("41-50", 41, 51),
        ("99-777", 99, 778),
        ("16033-16068", 16033, 16069),
        ("16046-", 16046, total),
        ("-51", total - 51, total),
        ("5-9999999", 5, total),
        ("0-", 0, total),
    ]:
        response = api.get(url, headers={"Range": "bytes=" + value})
        assert response.status_code == 206
        assert response.headers["Content-Range"] == f"bytes {lo}-{hi - 1}/{total}"
        assert int(response.headers["content-length"]) == hi - lo
        assert response.content == en.content[lo:hi]
    for invalid in ("-0", "1-0", f"{total}-", "bad"):
        response = api.get(url, headers={"Range": "bytes=" + invalid})
        assert response.status_code == 416
        assert response.headers["Content-Range"] == "bytes */" + str(total)
    ignored = api.get(url, headers={"Range": "bytes=0-1", "If-Range": "old"})
    assert ignored.status_code == 200 and ignored.content == en.content


def test_preview_gain_avoids_clipping_and_does_not_change_silence_or_normal_blocks(api):
    import struct

    path = clean(api.app.state.store)
    blocks = [0, 15, 2600, -32768, 27800, 40]
    samples = [n for n in blocks for _ in range(8000)] + [1]
    samples[-3100] = -28000
    src = struct.pack(f"<{len(samples)}h", *samples)
    write(path, src)
    url = "/api/audio/clip/clean?enhance=1"
    result = api.get(url)
    assert result.is_success
    with wave.open(io.BytesIO(result.content)) as f:
        assert f.getnframes() == len(samples)
        out = struct.unpack(f"<{len(samples)}h", f.readframes(f.getnframes()))
    assert not any(out[:8000])
    assert out[12000] == 15 * 32
    assert list(out[16000:40000]) == samples[16000:40000]
    assert -28500 <= min(out[40000:]) <= -28000
    assert 0 < out[-1] <= 32
    assert (
        api.get(url, headers={"Range": "bytes=48033-96045"}).content
        == result.content[48033:96046]
    )
    path.write_bytes(path.read_bytes()[:-20])
    assert api.get(url).status_code == 400


def test_preview_does_not_allow_bypassing_hidden_or_recycled_items(api):
    assert api.post("/api/line/1/delete", json=AUTH).is_success
    assert api.get("/api/audio/line/1?enhance=1").status_code == 404
    assert api.post(
        "/api/clip/clip/delete", json={"confirm": True, "retention_days": 30}
    ).is_success
    assert api.get("/api/audio/clip/clean?enhance=1").status_code == 404
    assert api.get("/api/audio/line/2?enhance=1").status_code == 404


@pytest.mark.parametrize(
    "url",
    [
        "/api/audio/line/3",
        "/api/audio/clip/clean",
        "/api/audio/clip/original",
        "/api/audio/star/highlight",
    ],
)
def test_compact_listen_has_consistent_ranges_and_no_files(api, url):
    import shutil

    if not shutil.which("ffmpeg"):
        pytest.skip("No ffmpeg")
    store = api.app.state.store
    source = clean(store)
    saved = source.read_bytes()
    if "highlight" in url:
        high = store.root / "highlights" / DAY / "star.wav"
        high.parent.mkdir(exist_ok=True, parents=True)
        high.write_bytes(saved)
    old = api.get(url)
    assert old.is_success and old.content.startswith(b"RIFF")
    path = url + "?format=mp3"
    encoded = api.get(path)
    assert (
        encoded.status_code == 200 and encoded.headers["content-type"] == "audio/mpeg"
    )
    assert (
        encoded.content.startswith(b"\xff")
        and len(encoded.content) < len(old.content) // 3
    )
    assert encoded.headers["accept-ranges"] == "bytes"
    assert "no-store" in encoded.headers["cache-control"]
    piece = api.get(path, headers={"Range": "bytes=135-310"})
    assert piece.status_code == 206 and piece.content == encoded.content[135:311]
    assert piece.headers["content-range"] == f"bytes 135-310/{len(encoded.content)}"
    assert api.get(path, headers={"Range": "bytes=9999999-"}).status_code == 416
    assert api.get(url + "?format=wav").content == old.content
    assert api.get(url + "?format=other").status_code == 422
    assert source.read_bytes() == saved and not list(store.root.rglob("*.mp3"))
    assert not cloud.transcribe.called


def test_compact_boost_is_not_cached_and_original_is_untouched(api, monkeypatch):
    from app import playback

    source = clean(api.app.state.store)
    saved = source.read_bytes()
    inputs = []

    def encode(cmd, **kwargs):
        inputs.append(kwargs["input"])
        assert "pipe:0" in cmd and "pipe:1" in cmd and "-nostdin" in cmd
        return Mock(stdout=b"\xff\xf3" + bytes(444))

    monkeypatch.setattr(playback.subprocess, "run", encode)
    src = "/api/audio/line/1?enhance=1&format=mp3"
    assert api.get(src).is_success and api.get(src).is_success
    assert len(inputs) == 2 and inputs[0] == inputs[1]
    assert inputs[0] == (9 * 32).to_bytes(2, "little") * (173 * 16)
    assert api.get("/api/audio/line/1?format=mp3").is_success
    assert inputs[-1] == PCM[: 173 * 32]
    assert source.read_bytes() == saved
    assert api.post("/api/line/1/delete", json=AUTH).is_success
    assert api.get(src).status_code == 404 and len(inputs) == 3


def test_unavailable_codec_falls_back_without_losing_gain_or_range(api, monkeypatch):
    from app import playback

    run = Mock(side_effect=FileNotFoundError())
    monkeypatch.setattr(playback.subprocess, "run", run)
    for key in ("line/1", "clip/clean"):
        raw = f"/api/audio/{key}?enhance=1"
        pcm = api.get(raw).content
        r = api.get(raw + "&format=mp3", headers={"Range": "bytes=0-199"})
        assert r.status_code == 206 and r.headers["content-type"] == "audio/wav"
        assert r.content == pcm[:200]
    run.side_effect = None
    run.return_value = Mock(stdout=b"")
    assert api.get("/api/audio/clip/original?format=mp3").content.startswith(b"RIFF")
    monkeypatch.setattr(playback, "_ENCODERS", Mock(acquire=Mock(return_value=False)))
    assert api.get("/api/audio/line/2?format=mp3").content.startswith(b"RIFF")
    assert run.call_count == 3
