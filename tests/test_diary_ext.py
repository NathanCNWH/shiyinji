"""Native client to server regression tests. Use no credentials or real recordings."""

import wave
from datetime import datetime
from io import BytesIO

import pytest
from fastapi.testclient import TestClient

from app import cloud, diary_ext, jobs, local_asr, main, remote_voice, speakers
from app.store import TZ

P = "/api/device/diary/"
D = "2026-12-29"
T = int(datetime.fromisoformat(D + "T08:14:00+08:00").timestamp() * 1000)


def wav():
    output = BytesIO()
    with wave.open(output, "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", ""))
        f.writeframes(b"\x07\x00" * 80000)
    return output.getvalue()


def choose(rows, *_):
    assert rows
    return [
        {
            "start_id": rows[0]["id"],
            "end_id": rows[0]["id"],
            "title": "一次对话",
            "category": "日常",
            "reason": "值得回听",
        }
    ]


@pytest.fixture
def handset(tmp_path, monkeypatch):
    monkeypatch.setenv("DIARY_LAN_HOST", "127.0.0.1")
    monkeypatch.setattr(remote_voice, "enabled", lambda: True)
    monkeypatch.setattr(remote_voice, "ready", lambda: True)
    monkeypatch.setattr(remote_voice, "configured", lambda: True)
    monkeypatch.setattr(
        local_asr,
        "transcribe",
        lambda p: [
            {"start_ms": 100, "end_ms": 1500, "text": "手心", "speaker": "待确认"},
            {
                "start_ms": 1700,
                "end_ms": 4050,
                "text": "小手拉大手",
                "speaker": "待确认",
            },
        ],
    )
    monkeypatch.setattr(speakers, "analyze", lambda *args: None)
    monkeypatch.setattr(cloud, "pick", choose)
    for k in ["LLM_MODEL", "LLM_BASE_URL", "LLM_API_KEY", "DASHSCOPE_API_KEY"]:
        monkeypatch.setenv(k, "fake-only")
    with TestClient(
        main.application(tmp_path, worker=False),
        base_url="http://127.0.0.1",
        headers={"X-Diary": "1"},
    ) as web:
        code = web.post("/api/recorders/new").json()["code"]
        token = web.post(
            "/api/device/pair", json={"code": code, "name": "legacy"}
        ).json()["token"]
        web.headers["Authorization"] = "Bearer " + token
        yield web


def upload(c, t=T):
    sent = c.post(
        "/api/device/audio",
        data={"started_ms": t, "source": "MIC", "kind": "continuous"},
        files={"file": ("capture.wav", wav(), "audio/wav")},
    )
    assert sent.is_success, sent.text
    if not sent.json()["duplicate"]:
        assert jobs.run_one(c.app.state.store)
    return sent.json()["id"]


def read(c):
    r = c.get(P + "day?day=" + D)
    assert r.is_success, r.text
    return r.json()


def test_preserved_legacy_token_scope_and_revoke(handset):
    c = handset
    assert c.get(P + "handset").json()["name"] == "legacy"
    assert c.get(P + "day", headers={"Authorization": ""}).status_code == 401
    assert c.get(P + "config").status_code == 403
    assert c.post(P + "recorders/new", json={}).status_code == 403
    assert c.post(P + "handset", json={"name": "客厅"}).is_success
    dev = c.get("/api/recorders").json()["devices"][0]
    assert dev["name"] == "客厅" and dev["diary_access"] is True
    assert c.post(
        "/api/recorders/" + dev["id"] + "/access", json={"allowed": False}
    ).is_success
    assert c.get(P + "day").status_code == 403
    rid = upload(c)
    assert c.post(
        "/api/recorders/" + dev["id"] + "/access", json={"allowed": True}
    ).is_success
    assert read(c)["recordings"][0]["id"] == rid
    assert c.post("/api/recorders/" + dev["id"] + "/revoke").is_success
    assert c.get(P + "handset").status_code == 401


def test_upload_only_server_needs_explicit_diary_access(tmp_path, monkeypatch):
    monkeypatch.delenv("DIARY_LAN_HOST", raising=False)
    monkeypatch.setenv("DIARY_ACCESS_KEY", "testing-secret-only")
    with TestClient(
        main.application(tmp_path, worker=False), headers={"X-Diary": "1"}
    ) as c:
        c.post("/api/login", json={"key": "testing-secret-only"})
        code = c.post("/api/recorders/new").json()["code"]
        key = c.post("/api/device/pair", json={"name": "a", "code": code}).json()[
            "token"
        ]
        dev = c.get("/api/recorders").json()["devices"][0]
        assert dev["diary_access"] is False
        hd = {"Authorization": "Bearer " + key}
        assert c.get(P + "day", headers=hd).status_code == 403
        assert c.post(
            "/api/recorders/" + dev["id"] + "/access", json={"allowed": True}
        ).is_success
        c.cookies.clear()
        assert c.get(P + "day", headers=hd).is_success
        assert c.get("/api/day", headers=hd).status_code == 401


def test_native_story_serve_and_recovery(handset, monkeypatch):
    c = handset
    rid = upload(c)
    assert upload(c) == rid
    st = c.app.state.store
    data = read(c)
    assert data["family"] and data["preferences"]["style"] == "mix"
    lid = data["lines"][0]["id"]
    line = P + "line/" + str(lid)
    assert c.post(line + "/text", json={"text": "另一句", "version": 0}).is_success
    assert c.post(P + "day/" + D + "/run", json={}).is_success
    assert jobs.run_one(st)
    high = read(c)["highlights"][0]
    assert high["quote"] == "另一句" and len(high["peaks"]) == 45
    key = high["id"]
    assert c.post(
        P + "highlight/" + key + "/favorite", json={"favorite": True}
    ).is_success
    assert c.get(
        P + "audio/" + key + "/highlight", headers={"Accept-Encoding": "identity"}
    ).content.startswith(b"RIFF")
    assert c.get(P + "audio/line/" + str(lid)).content.startswith(b"RIFF")
    assert c.get(P + "favorites").json()["highlights"][0]["id"] == key
    assert c.post(P + "refine/line/" + str(lid), json={"confirm": True}).is_success

    def no_upload(*_):
        pytest.fail("Deleted recording sent")

    monkeypatch.setattr(cloud, "transcribe", no_upload)
    assert c.post(line + "/delete", json={}).status_code == 400
    for _ in range(2):
        assert c.post(line + "/delete", json={"confirm": True}).is_success
    assert not jobs.run_one(st)
    after = read(c)
    assert len(after["lines"]) == 1 and after["hidden"][0]["text"] == "另一句"
    assert after["highlights"][0]["id"] == key
    assert not c.post(line + "/text", json={"text": "xx", "version": 1}).is_success
    assert c.get(P + "audio/line/" + str(lid)).status_code == 404
    assert not c.post(P + "refine/line/" + str(lid), json={"confirm": True}).is_success
    assert c.post(line + "/restore", json={"confirm": True}).is_success
    assert read(c)["lines"][0]["text"] == "另一句"
    assert not read(c)["hidden"]


def test_mobile_storage_stage_never_activates_or_leaks(handset):
    c = handset
    before = c.get(P + "storage").json()
    assert before["active"]["engine"] == "sqlite"
    plan = dict(
        before["active"],
        location="nas",
        root=r"\\NAS\share\voice",
        engine="postgresql",
        host="database.example",
        port=5432,
        database="diary",
        user="diary",
    )
    assert (
        c.post(P + "storage", json=dict(plan, password="do-not-save")).status_code
        == 400
    )
    r = c.post(P + "storage", json=plan)
    assert r.is_success, r.text
    assert (
        r.json()["pending"]["host"] == "database.example"
        and r.json()["active"] == before["active"]
    )
    assert c.post(P + "storage/check", json={}).status_code == 403
    assert c.app.state.store.root == c.app.state.store.state_root


@pytest.mark.parametrize("interval,expected", [(1, 17), (3, 15), (6, 12), (12, 12)])
def test_schedule_boundaries(handset, interval, expected):
    c = handset
    saved = c.post(P + "preferences", json={"interval": interval, "style": "gold"})
    assert saved.is_success
    t = datetime(2026, 12, 29, 17, 25, tzinfo=TZ)
    assert (
        datetime.fromtimestamp(
            diary_ext.schedule_limit(saved.json(), t) / 1000, TZ
        ).hour
        == expected
    )
    assert read(c)["preferences"]["style"] == "gold"


def test_fixed_and_invalid_frequencies(handset):
    c = handset
    assert c.post(
        P + "preferences", json={"times": ["08:00", "11:45"], "interval": 0}
    ).is_success
    prefs = c.get(P + "preferences").json()
    t = datetime(2026, 12, 29, 11, 30, tzinfo=TZ)
    assert diary_ext.schedule_limit(prefs, t) == int(
        t.replace(hour=8, minute=0).timestamp() * 1000
    )
    for body in [
        {"times": []},
        {"times": ["24:00"]},
        {"interval": 2},
        {"interval": True},
        {"style": "invalid"},
    ]:
        assert c.post(P + "preferences", json=body).status_code == 400


def test_incremental_recap_no_duplicate_or_deleted_text(handset, monkeypatch):
    c = handset
    st = c.app.state.store
    sent = []

    def collect(rows, *args):
        sent.append([x["text"] for x in rows])
        return choose(rows)

    monkeypatch.setattr(cloud, "pick", collect)
    assert c.post(P + "preferences", json={"interval": 1}).is_success
    upload(c)

    def at(hour):
        monkeypatch.setattr(
            jobs, "now", lambda: datetime(2026, 12, 29, hour, 5, tzinfo=TZ)
        )
        jobs.enqueue_due(st)
        while jobs.run_one(st):
            pass

    at(9)
    at(9)
    at(10)
    assert len(sent) == 1
    upload(c, T + 3 * 3600 * 1000)
    lid = read(c)["lines"][-2]["id"]
    assert c.post(P + f"line/{lid}/delete", json={"confirm": True}).is_success
    at(11)
    assert len(sent) == 1
    at(12)
    at(12)
    assert sent == [["手心", "小手拉大手"], ["小手拉大手"]]
    assert len(read(c)["highlights"]) == 2
    assert c.post(P + f"line/{lid}/restore", json={"confirm": True}).is_success
    at(13)
    assert sent[-1] == ["手心", "小手拉大手"]


def test_hide_only_selected_clip_and_restore_preserves_manual_deletions(
    handset, monkeypatch
):
    c = handset
    st = c.app.state.store
    upload(c)
    upload(c, T + 5000)
    day = read(c)
    first, second = day["clips"]
    assert day["clip_delete"] and first["session_id"] == second["session_id"]
    assert first["line_count"] == first["visible_line_count"] == 2
    assert c.post(P + "day/" + D + "/run", json={}).is_success
    assert jobs.run_one(st)
    high = read(c)["highlights"][0]
    assert c.post(
        P + "highlight/" + high["id"] + "/favorite", json={"favorite": True}
    ).is_success
    line1, line2 = day["lines"][:2]
    path = P + "clip/" + first["id"]
    assert c.post(
        P + "line/" + str(line1["id"]) + "/delete", json={"confirm": True}
    ).is_success
    assert read(c)["clips"][0]["line_count"] == 1
    for kind in [f"line/{line2['id']}", f"clip/{first['id']}"]:
        assert c.post("/api/refine/" + kind, json={"confirm": True}).status_code == 200
    assert c.post(path + "/delete", json={"confirm": False}).status_code == 400
    for legacy in ({"confirm": True}, {"confirm": True, "retention_days": 7}):
        assert c.post(path + "/delete", json=legacy).status_code == 409
    assert not read(c)["hidden_clips"]
    for _ in range(2):
        assert c.post(
            path + "/delete", json={"confirm": True, "retention_days": 30}
        ).is_success
    assert not jobs.run_one(st)
    after = read(c)
    assert [x["id"] for x in after["clips"]] == [second["id"]]
    assert len(after["recordings"]) == 1
    assert after["hidden"] == []
    assert after["hidden_clips"][0]["id"] == first["id"]
    assert len(after["lines"]) == 2 and all(
        x["clip"] == second["id"] for x in after["lines"]
    )
    assert c.get(P + f"audio/{first['id']}/clean").status_code == 404
    assert c.get(P + f"audio/line/{line2['id']}").status_code == 404
    assert (
        c.post(
            P + f"line/{line2['id']}/text", json={"text": "x", "version": 0}
        ).status_code
        == 404
    )
    assert c.get(P + "favorites").json()["highlights"][0]["id"] == high["id"]
    assert c.get(P + f"audio/{high['id']}/highlight").is_success
    seen = []

    def capture(rows, *_):
        seen.extend(x["id"] for x in rows)
        return choose(rows)

    monkeypatch.setattr(cloud, "pick", capture)
    assert c.post(P + "day/" + D + "/run", json={}).is_success
    assert jobs.run_one(st)
    assert seen == [r["id"] for r in after["lines"]]
    assert c.post(path + "/restore", json={"confirm": True}).is_success
    restored = read(c)
    assert len(restored["lines"]) == 3 and restored["hidden"][0]["id"] == line1["id"]
    assert not restored["hidden_clips"]
    assert c.get(P + f"audio/{first['id']}/clean").is_success
    assert c.post(
        P + "line/" + str(line1["id"]) + "/restore", json={"confirm": True}
    ).is_success
    assert len(read(c)["lines"]) == 4


def test_clip_across_midnight_is_one_unit_and_untouched_neighbors(handset):
    c = handset
    t = int(datetime.fromisoformat(D + "T23:59:58.500+08:00").timestamp() * 1000)
    upload(c, t)
    today = read(c)
    other = P + "day?day=2026-12-30"
    assert today["clips"][0]["line_count"] == 2
    cid = today["clips"][0]["id"]
    assert c.post(
        P + "clip/" + cid + "/delete", json={"confirm": True, "retention_days": 30}
    ).is_success
    for d in [read(c), c.get(other).json()]:
        assert not d["clips"] and not d["lines"] and not d["recordings"]
        assert d["hidden_clips"][0]["id"] == cid
    assert c.post(P + "clip/" + cid + "/restore", json={"confirm": True}).is_success
    assert len(read(c)["lines"]) == len(c.get(other).json()["lines"]) == 1


def test_handset_compact_audio_only_for_authorized_requests(handset):
    c = handset
    upload(c)
    first = read(c)["lines"][0]
    for path in [f"line/{first['id']}", f"{first['clip']}/clean"]:
        endpoint = P + "audio/" + path + "?enhance=1&format=mp3"
        assert c.get(endpoint, headers={"Authorization": ""}).status_code == 401
        res = c.get(endpoint)
        assert res.status_code == 200 and res.headers["content-type"] == "audio/mpeg"
        count = int(res.headers["content-length"])
        assert len(res.content) == count
        chunk = c.get(endpoint, headers={"Range": "bytes=100-431"})
        assert chunk.status_code == 206 and chunk.content == res.content[100:432]
        assert chunk.headers["Content-Range"] == f"bytes 100-431/{count}"
        assert c.get(P + "audio/" + path).content.startswith(b"RIFF")
    assert c.get(P + f"audio/{first['clip']}/original?format=mp3").status_code == 403


def test_clip_not_ready_and_unknown_target(handset):
    c = handset
    upload(c)
    cid = read(c)["clips"][0]["id"]
    with c.app.state.store.db() as db:
        db.execute("UPDATE clips SET done=0")
    assert (
        c.post(P + "clip/" + cid + "/delete", json={"confirm": True}).status_code == 409
    )
    assert c.post(P + "clip/ab-1/delete", json={"confirm": True}).status_code == 404
    assert not c.post(
        P + "clip/" + cid + "/delete",
        json={"confirm": True},
        headers={"Authorization": ""},
    ).is_success


def test_apk_metadata_follows_only_installed_artifact(handset, tmp_path, monkeypatch):
    import hashlib
    import json
    import zipfile

    from app import devices

    apk = tmp_path / "latest.apk"
    monkeypatch.setattr(devices, "APK", apk)
    c = handset
    for bad in [b"", b"bad zip"]:
        apk.write_bytes(bad)
        assert c.get(P + "android/latest").status_code == 404
    for pkg, code in [
        ("wrong.app", 4),
        ("cn.family.voicediary", 5),
        ("cn.family.voicediary", 6),
    ]:
        with zipfile.ZipFile(apk, "w") as z:
            z.writestr(
                "assets/diary-update.json",
                json.dumps(
                    {
                        "package": pkg,
                        "version_code": code,
                        "version_name": f"0.3.{code}",
                    }
                ),
            )
        r = c.get(P + "android/latest")
        if pkg.startswith("wrong"):
            assert r.status_code == 404
            continue
        payload = r.json()
        assert payload["version_code"] == code
        download = c.get("/download/android")
        assert payload["sha256"] == hashlib.sha256(download.content).hexdigest()
        assert payload["size"] == len(download.content)
        assert "no-store" in download.headers["cache-control"]
        assert (
            c.get(P + "android/latest", headers={"Authorization": ""}).status_code
            == 401
        )
