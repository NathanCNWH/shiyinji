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
