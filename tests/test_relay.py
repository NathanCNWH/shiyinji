import json

import httpx
from fastapi.testclient import TestClient

from tools.qwen_relay import make_app

PEER = "100.64.10.5"
SECRET = "k" * 40
HEAD = {"Authorization": "Bearer " + SECRET}
CHAT = {
    "model": "mock",
    "messages": [
        {"role": "system", "content": "extract JSON"},
        {"role": "user", "content": "hello"},
    ],
    "response_format": {"type": "json_object"},
}


def client(handler, ip=PEER):
    return TestClient(
        make_app(
            PEER,
            "https://example.invalid/v1",
            "mock",
            "test-upstream",
            SECRET,
            httpx.MockTransport(handler),
        ),
        client=(ip, 9000),
    )


def test_forwards_only_server_chat_and_filters_headers(capsys):
    def check(r):
        assert str(r.url) == "https://example.invalid/v1/chat/completions"
        assert json.loads(r.content) == CHAT
        assert r.headers["authorization"] == "Bearer test-upstream"
        assert "cookie" not in r.headers
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"ok":true}'}}],
                "private": "never",
            },
        )

    with client(check) as c:
        r = c.post(
            "/v1/chat/completions", headers={**HEAD, "Cookie": "ignore"}, json=CHAT
        )
        assert r.status_code == 200 and "never" not in r.text
    assert "hello" not in capsys.readouterr().out


def test_rejects_non_diary_calls():
    def never(_):
        raise AssertionError

    with client(never, "100.64.0.8") as c:
        assert c.get("/health", headers={"X-Forwarded-For": PEER}).status_code == 403
    with client(never) as c:
        route = "/v1/chat/completions"
        assert c.post(route, json=CHAT).status_code == 401
        assert (
            c.post("/v1/audio/transcriptions", headers=HEAD, json=CHAT).status_code
            == 404
        )
        assert (
            c.post(route, headers=HEAD, json={**CHAT, "model": "else"}).status_code
            == 400
        )
        assert (
            c.post(route, headers=HEAD, json={**CHAT, "stream": True}).status_code
            == 400
        )
        assert c.post(route, headers=HEAD, content=b"a" * 530000).status_code == 413


def test_redacted_failure():
    with client(lambda _: httpx.Response(429, text="private")) as c:
        r = c.post("/v1/chat/completions", json=CHAT, headers=HEAD)
        assert r.status_code == 429 and "private" not in r.text
