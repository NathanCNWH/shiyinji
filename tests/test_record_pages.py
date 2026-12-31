"""Regression tests using a private, synthetic database only."""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app import main, records, remote_voice, retention

DAY = "2026-12-30"
BASE = int(datetime.fromisoformat(DAY + "T00:00:00+08:00").timestamp() * 1000)
PHONE = "/api/device/diary"


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setenv("DIARY_LAN_HOST", "127.0.0.1")
    monkeypatch.setattr(remote_voice, "enabled", lambda: True)
    monkeypatch.setattr(remote_voice, "configured", lambda: True)
    with TestClient(
        main.application(tmp_path, worker=False),
        base_url="http://127.0.0.1",
        headers={"X-Diary": "1"},
    ) as c:
        code = c.post("/api/recorders/new").json()["code"]
        token = c.post("/api/device/pair", json={"code": code, "name": "test"}).json()[
            "token"
        ]
        c.headers["Authorization"] = "Bearer " + token
        yield c


def fill(web, n=52, words=3):
    with web.app.state.store.db() as db:
        for i in range(n):
            parent = f"{i:024x}"
            cid = parent + "-0"
            start = BASE + 10000 * (i // 2)
            db.execute(
                "INSERT INTO recordings(id,name,start_ms,mode,state,created,raw_ms) VALUES(?,?,?,?,?,?,?)",
                (parent, f"样例{i}号", start, "clean", "ready", DAY, 9000),
            )
            db.execute(
                "INSERT INTO clips VALUES(?,?,?,?,?,?,1)",
                (cid, parent, start, start + 9000, "", "000001/clean.wav"),
            )
            db.execute(
                "INSERT INTO incoming VALUES(?,?,?,?)",
                (parent, "one", "MIC", "continuous"),
            )
            db.executemany(
                "INSERT INTO lines(clip,start_ms,end_ms,speaker,text) VALUES(?,?,?,?,?)",
                [
                    (
                        cid,
                        start + j * 50,
                        start + j * 50 + 49,
                        "未确认",
                        f"室内第{i}段第{j}句",
                    )
                    for j in range(words)
                ],
            )


def request(web, path, **params):
    r = web.get(PHONE + path, params={"day": DAY, **params})
    assert r.status_code == 200, (path, r.status_code, r.text[:120])
    assert "no-store" in r.headers["cache-control"]
    return r.json()


def test_small_page_and_deterministic_boundaries(web):
    fill(web)
    r = request(web, "/records")
    assert r["paged"] and r["total"] == 52 and r["line_count"] == 156
    assert r["session_count"] == 1 and r["recording_count"] == 52
    assert not r["lines"] and not r["hidden"] and not r["highlights"]
    assert r["has_more"] and len(r["clips"]) == 20
    assert r["clips"][0]["session_size"] == 52
    other = request(web, "/records", offset=20)
    end = request(web, "/records", offset=40)
    all_parts = r["clips"] + other["clips"] + end["clips"]
    assert [c["id"] for c in all_parts] == [f"{i:024x}-0" for i in range(52)]
    assert not end["has_more"] and end["clips"][-1]["session_index"] == 52
    assert request(web, "/records", offset=99999)["offset"] == 40
    assert request(web, "/day", view="summary")["lines"] == []
    assert request(web, "/day/status")["revision"] == r["revision"]
    for path in ["/records", "/trash", "/hidden", "/day/status", "/records/lines"]:
        assert web.get(PHONE + path, headers={"Authorization": ""}).status_code == 401
    assert web.get(PHONE + "/records", params={"limit": 500}).status_code == 422
    assert web.get(PHONE + "/records", params={"q": "a" * 101}).status_code == 422


def test_failed_drafts_include_only_unfinished_visible_recordings(web):
    fill(web, 3, 0)
    with web.app.state.store.db() as db:
        db.execute("UPDATE recordings SET state='error'")
        db.execute("UPDATE clips SET done=0 WHERE parent<>?", (f"{2:024x}",))
        db.execute("INSERT INTO clip_deletions VALUES(?,?)", (f"{1:024x}-0", 111))
    for path in ("/api/day/status", PHONE + "/day"):
        r = web.get(path, params={"day": DAY, "view": "summary"})
        assert r.json()["failed_recordings"] == [{"id": f"{0:024x}", "start_ms": BASE}]


def test_paired_phone_uses_family_binding_and_both_rematch_scopes(web):
    fill(web, 1, 1)
    member = web.post(PHONE + "/members", json={"name": "测试成员", "role": "妈妈"}).json()["id"]
    query = {"day": DAY, "clip": f"{0:024x}-0"}
    def read():
        return web.get(PHONE + "/records/lines", params=query).json()["lines"][0]
    line = read()
    assert line["member_options"] == [{"id": member, "name": "测试成员", "role": "妈妈"}]
    assert web.post(PHONE + f"/line/{line['id']}/speaker", json={"member_id": member}).is_success
    assert read()["member_role"] == "妈妈"
    for task in ({"scope": "day", "day": DAY}, {"scope": "all"}):
        r = web.post(PHONE + "/members/rematch", json=task)
        assert r.is_success and r.json()["backfill"]["scope"] == task["scope"]
        assert read()["speaker_manual"]
        assert web.post(PHONE + "/members/rematch", json=task, headers={"Authorization": ""}).status_code == 401


def test_search_effective_text_and_cross_page_target(web):
    fill(web, 23, 75)
    with web.app.state.store.db() as db:
        lid = db.execute("SELECT MAX(id) FROM lines").fetchone()[0]
        db.execute(
            "INSERT INTO line_text_versions(line_id,version,text) VALUES(?,1,?)",
            (lid, "改稿 Hello_100%"),
        )
        db.execute(
            "INSERT INTO speaker_manual(line_id,label) VALUES(?,?)", (lid, "测试成员")
        )
    cid = f"{22:024x}-0"
    assert request(web, "/records", q="第22段第74句")["total"] == 0
    for q in ["hello_100%", "测试成员", "样例22号", "改稿"]:
        r = request(web, "/records", q=q)
        assert r["total"] == 1 and r["clips"][0]["id"] == cid
    assert r["clips"][0]["match_line_id"] == lid
    assert "改稿" in r["clips"][0]["preview"]
    assert request(web, "/records", target_line=lid)["offset"] == 20
    assert request(web, "/records", target_clip=cid)["offset"] == 20
    detail = request(web, "/records/lines", clip=cid, target_line=lid)
    assert (
        detail["total"] == 75 and detail["offset"] == 50 and len(detail["lines"]) == 25
    )
    line = detail["lines"][-1]
    assert (
        line["id"] == lid
        and line["speaker"] == "测试成员"
        and line["text_version"] == 1
    )
    assert line["initial_text"] == "室内第22段第74句"
    assert request(web, "/records/lines", clip=cid, limit=10)["has_more"]


def test_hidden_and_trash_do_not_leak_deleted_audio_or_text(web):
    fill(web, 3, 1)
    a, b, c = [f"{i:024x}-0" for i in range(3)]
    with web.app.state.store.db() as db:
        db.execute("INSERT INTO line_deletions VALUES(1,100)")
        db.execute(
            "INSERT INTO clip_deletions VALUES(?,?)", (b, retention.cutoff() + 90100)
        )
        db.execute("INSERT INTO clip_deletions VALUES(?,0)", (c,))
    current = request(web, "/records")
    assert current["total"] == 0 and not current["recordings"]
    assert current["hidden_count"] == current["trash_count"] == 1
    assert not request(web, "/records", q="室内")["total"]
    gone = request(web, "/trash", day="2026-12-20")
    assert gone["total"] == 1 and len(gone["hidden_clips"]) == 1
    item = gone["hidden_clips"][0]
    assert item["id"] == b and item["remaining_days"] == 2 and item["line_count"] == 1
    assert item["expires_at"] - item["deleted_at"] == 30 * 86400
    assert request(web, "/hidden")["hidden"][0]["clip"] == a
    assert request(web, "/records/lines", clip=a)["total"] == 0
    assert (
        web.get(PHONE + "/records/lines", params={"day": DAY, "clip": b}).status_code
        == 404
    )
    legacy = request(web, "/day")
    assert [row["id"] for row in legacy["hidden_clips"]] == [b]
    assert c not in [r["id"] for r in legacy["clips"]]
    assert (
        web.post(PHONE + "/line/1/restore", json={"confirm": True}).status_code == 200
    )
    assert request(web, "/records")["total"] == 1


def test_midnight_and_waiting_upload(web):
    fill(web, 1, 1)
    cid = f"{0:024x}-0"
    with web.app.state.store.db() as db:
        db.execute("UPDATE clips SET start_ms=?", (BASE - 800,))
        db.execute(
            "INSERT INTO lines(clip,start_ms,end_ms,speaker,text) VALUES(?,?,?,?,?)",
            (cid, BASE - 800, BASE - 100, "未确认", "昨晚"),
        )
        db.execute(
            "INSERT INTO recordings(id,name,start_ms,mode,state,created) VALUES('abc','新任务',?,'clean','queued',?)",
            (BASE + 9999, DAY),
        )
    today = request(web, "/records")
    assert today["busy"] and today["total"] == 2 and today["recording_count"] == 2
    assert (
        today["clips"][0]["line_count"] == 2
        and today["clips"][0]["day_line_count"] == 1
    )
    assert request(web, "/records", q="昨晚")["total"] == 0
    assert request(web, "/records/lines", clip=cid, day="2026-12-29")["total"] == 1
    assert request(web, "/records/lines", clip=cid)["total"] == 1
    with web.app.state.store.db() as db:
        db.execute("UPDATE recordings SET state='silent' WHERE id='abc'")
    assert request(web, "/day/status")["revision"] != today["revision"]
    assert request(web, "/records")["total"] == 1


def test_previous_day_upload_still_drives_polling_after_midnight(web):
    fill(web, 1, 1)
    with web.app.state.store.db() as db:
        db.execute(
            "UPDATE recordings SET state='transcribing',start_ms=?", (BASE - 3000,)
        )
        db.execute("UPDATE clips SET start_ms=?,done=0", (BASE - 3000,))
    first = request(web, "/day/status")
    assert first["busy"] and request(web, "/records")["busy"]
    with web.app.state.store.db() as db:
        db.execute("UPDATE recordings SET state='ready'")
        db.execute("UPDATE clips SET done=1")
    last = request(web, "/day/status")
    assert not last["busy"] and last["revision"] != first["revision"]


def test_summary_has_no_per_clip_queries(web):
    fill(web, 300, 3)
    st = web.app.state.store
    statements = []
    with st.db() as db:
        db.set_trace_callback(statements.append)
        result = records._records(
            db, st, datetime.fromisoformat(DAY).date(), 0, 20, "", None, None
        )
        db.set_trace_callback(None)
    assert len(statements) < 28
    assert len(result["clips"]) == 20 and result["line_count"] == 900
    assert not result["lines"]
    assert len(request(web, "/day")["lines"]) == 900


def test_timeline_orders_simultaneous_recordings_and_centres_exact_batches(web):
    fill(web, 75, 79)
    def read(**params):
        r = web.get(PHONE + "/timeline",params={"day":DAY, **params})
        assert r.status_code == 200
        return r.json()
    a,b,c = [read(offset=i) for i in (0,100,200)]
    assert all(len(x["lines"])==100 and x["total"]==5925 for x in (a,b,c))
    assert sum(a["bins"])==5925 and len(a["bins"])==96
    seq = [r for p in (a,b,c) for r in p["lines"]]
    assert [r["id"] for r in seq[:4]]==[1,80,2,81]
    assert len({r["id"] for r in seq})==300
    assert len({x["timeline_revision"] for x in (a,b,c)})==1
    assert all(r["file_start"] == (i==0 or seq[i-1]["clip"] != r["clip"]) for i,r in enumerate(seq))
    assert read(target_line=seq[142]["id"])["offset"]==100
    assert read(at_ms=seq[142]["start_ms"])["target_line"]==seq[142]["id"]
    tail=read(last=True)
    assert tail["offset"]==5900 and len(tail["lines"])==25 and not tail["has_more"]
    assert read(order="desc")["lines"][0]["id"]==tail["lines"][-1]["id"]
    assert read(last=True,order="desc")["target_line"]==1
    assert web.get(PHONE+"/timeline",params={"limit":101}).status_code==422
    assert web.get(PHONE+"/timeline",headers={"Authorization":""}).status_code==401
    assert web.get("/api/records",params={"day":DAY}).json()["limit"]==20


def test_timeline_roles_marks_hidden_search_and_cross_day(web):
    fill(web,3,105)
    route=PHONE+"/refine/clip/"+f"{0:024x}-0"
    assert web.post(route, json={}).status_code==400
    assert web.post(route, json={}, headers={"Authorization":""}).status_code==401
    get=lambda **params:web.get("/api/timeline",params={"day":DAY,**params}).json()
    before=get()
    assert get(offset=300)["lines"][0]["file_start"] is False
    assert web.post(PHONE+"/line/8/mark",json={"marked":True}).is_success
    assert web.post(PHONE+"/line/8/mark",json={"marked":1}).status_code==400
    assert web.post(PHONE+"/line/8/mark",headers={"Authorization":""},json={"marked":False}).status_code==401
    assert get(starred=True)["total"]==1
    assert get(starred=True)["lines"][0]["marked"]
    assert get()["timeline_revision"]!=before["timeline_revision"]
    mid=web.post("/api/members",json={"name":"阿蓝","role":"爸爸"}).json()["id"]
    assert web.post(PHONE+"/line/8/speaker",json={"member_id":mid}).is_success
    assert get(speaker="阿蓝")["lines"][0]["member_id"]==mid
    assert get(q="阿蓝")["total"]==1
    with web.app.state.store.db() as db:
        db.execute("INSERT INTO line_text_versions(line_id,version,text) VALUES(8,1,?)",("新内容",))
    assert get(q="新内容")["lines"][0]["text_version"]==1
    assert get(q="00:00:00")["total"]==40
    assert get(day="2026-12-31")["total"]==0
    assert web.post(PHONE+"/line/8/delete",json={"confirm":True}).is_success
    assert not get(starred=True)["lines"]
    assert web.post(PHONE+"/line/8/mark",json={"marked":True}).status_code==404
    assert get(q="新内容")["total"]==0
    assert web.post(PHONE+"/line/8/restore",json={"confirm":True}).is_success
    assert web.post(PHONE+"/line/8/mark",json={"marked":False}).is_success
    assert not get(starred=True)["lines"]


def test_permanent_artifact_is_not_exposed_as_a_restorable_hidden_line(web):
    fill(web, 2, 2)
    with web.app.state.store.db() as db:
        db.execute("UPDATE lines SET text='<asr_text>' WHERE id=1")
        db.execute("INSERT INTO line_deletions VALUES(2,?)",(BASE//1000,))
    report=retention.remove_artifacts(web.app.state.store)
    assert report["hide_lines"]==1 and not report["trash_clips"]
    for path in ("/api/hidden", PHONE+"/hidden", "/api/day"):
        result=web.get(path,params={"day":DAY}).json()
        assert [x["id"] for x in result["hidden"]]==[2]
    assert web.get("/api/hidden",params={"day":DAY}).json()["total"]==1
    assert web.post(PHONE+"/line/1/restore",json={"confirm":True}).status_code==410
    assert web.post(PHONE+"/line/2/restore",json={"confirm":True}).status_code==200
    assert web.get("/api/timeline",params={"day":DAY}).json()["total"]==3


def test_timeline_dialogue_and_dismissal_keep_the_original_and_favorite(web):
    fill(web,2,4)
    clip=f"{0:024x}-0"
    with web.app.state.store.db() as db:
        db.execute("""INSERT INTO highlights(id,day,clip,start_ms,end_ms,title,category,reason,quote,
           favorite,first_line,last_line) VALUES(?,?,?,?,?,'title','cat','why','text',1,1,3)""",
           ("abcdef",DAY,clip,BASE,BASE+3000))
    def summary():
        return web.get("/api/day",params={"day":DAY,"view":"summary"}).json()
    t=web.get("/api/timeline",params={"day":DAY,"starred":True}).json()
    assert [r["id"] for r in t["lines"]]==[1,2,3]
    assert sum(t["highlight_bins"])==3
    assert [x["id"] for x in summary()["highlights"][0]["dialogue"]]==[1,2,3]
    route=PHONE+"/highlight/abcdef/remove"
    assert web.post(route,json={}).status_code==400
    assert web.post(route,json={"confirm":True}).is_success
    s=summary()
    assert s["highlight_count"]==0 and s["highlights"][0]["active"]==0
    assert web.get(PHONE+"/favorites").json()["highlights"][0]["id"]=="abcdef"
    assert web.get(PHONE+"/timeline",params={"day":DAY}).json()["total"]==8
    assert not web.get(PHONE+"/timeline",params={"day":DAY,"starred":True}).json()["lines"]
