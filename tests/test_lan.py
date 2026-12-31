from fastapi.testclient import TestClient

from app import main


def test_private_deployment_no_login_or_secret_echo(tmp_path, monkeypatch):
    monkeypatch.setenv("DIARY_LAN_HOST", "192.168.10.21")
    monkeypatch.setenv("DIARY_ACCESS_KEY", "")
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    with TestClient(
        main.application(tmp_path, worker=False), base_url="http://192.168.10.21:18776"
    ) as c:
        assert not (tmp_path / "access-key.txt").exists()
        assert c.get("/api/day").json()["lan"] is True
        assert (
            c.get("/api/day", headers={"host": "unexpected.example"}).status_code == 403
        )
        assert (
            c.post(
                "/api/config",
                headers={"X-Diary": "1", "Origin": "http://random.example"},
                json={},
            ).status_code
            == 403
        )
        assert (
            c.post(
                "/api/config",
                headers={"X-Diary": "1"},
                json={"DASHSCOPE_API_KEY": "demo-never-return"},
            ).status_code
            == 200
        )
        assert "demo-never-return" not in c.get("/api/config").text
        assert c.get("/api/config").json()["values"]["DASHSCOPE_API_KEY"]
        assert (
            c.post("/api/device/status", headers={"X-Diary": "1"}, json={}).status_code
            == 401
        )
        assert c.get("/api/recorders").status_code == 200


def test_tailscale_only_host_and_android_routing(tmp_path, monkeypatch):
    addr = "100.80.20.10"
    origin = f"http://{addr}:18776"
    monkeypatch.setenv("DIARY_LAN_HOST", addr)
    with TestClient(
        main.application(tmp_path, worker=False),
        base_url=origin,
        headers={"X-Diary": "1", "Origin": origin},
    ) as c:
        assert c.get("/api/health").is_success
        assert (
            c.get("/api/health", headers={"host": "192.168.10.21:18776"}).status_code
            == 403
        )
        assert c.get("/api/health", headers={"host": "127.0.0.1:8000"}).is_success
        assert c.get("/api/device/diary/records").status_code == 401
        code = c.post("/api/recorders/new").json()["code"]
        key = c.post("/api/device/pair", json={"code": code, "name": "phone"}).json()[
            "token"
        ]
        data = c.get(
            "/api/device/diary/records", headers={"Authorization": "Bearer " + key}
        ).json()
        assert data["paged"] and data["backfill"]["state"] == "idle"
