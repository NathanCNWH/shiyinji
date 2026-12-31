"""ASR-only relay client tests using generated data and a mock transport."""

import io
import json
import secrets
import wave
from email import policy
from email.parser import BytesParser
from unittest.mock import Mock

import httpx
import pytest

from app import remote_voice as remote
from app.cloud import CloudError

HOST = "100.64.0.8"
ORIGIN = f"http://{HOST}:18778/v1/audio/"
TURN_HEADER = "X-Diarization-Config"
TURN_CONFIG = (
    '{"window_shift_ratio":0.18,"threshold":0.35,"min_duration_on":0.14,'
    '"min_duration_off":0.12,"num_clusters":-1}'
)


@pytest.fixture
def relay(tmp_path, monkeypatch):
    key = secrets.token_urlsafe(40)
    settings = tmp_path / "voice-remote.json"
    settings.write_text(json.dumps({"host": HOST, "port": 18779, "token": key}))
    monkeypatch.setenv("DIARY_VOICE_CONFIG", str(settings))
    monkeypatch.setenv("DIARY_ASR_PORT", "18778")
    monkeypatch.setattr(remote, "_retry_at", 0.0)
    responses = Mock(return_value=httpx.Response(200, json={"ok": True}))
    cls = httpx.Client

    def make_client(**kw):
        assert kw["trust_env"] is False and kw["follow_redirects"] is False
        assert kw["headers"]["Authorization"] == "Bearer " + key
        return cls(transport=httpx.MockTransport(responses), **kw)

    monkeypatch.setattr(httpx, "Client", make_client)
    return settings, responses


def test_only_allow_fixed_tailscale_origin_and_new_port(relay, monkeypatch):
    settings, responses = relay
    monkeypatch.delenv("DIARY_ASR_PORT")
    assert not remote.configured()
    assert not remote.ready()
    assert remote.status() == "waiting"
    data = json.loads(settings.read_bytes())
    data["port"] = 18778
    settings.write_text(json.dumps(data))
    assert remote.configured()
    for field, value in (
        ("host", "127.0.0.1"),
        ("host", "example.org"),
        ("host", "100.128.0.0"),
        ("token", "short"),
        ("port", 8088),
        ("port", "18778"),
    ):
        settings.write_text(json.dumps(dict(data, **{field: value})))
        assert not remote.configured()
        with pytest.raises(remote.Unavailable):
            remote.transcribe(bytes(1280))
    settings.write_text(json.dumps(data))
    monkeypatch.setenv("DIARY_ASR_PORT", "18779")
    assert not remote.configured()
    settings.unlink()
    assert remote.enabled() and not remote.configured()
    responses.assert_not_called()


def test_authenticated_health_no_cache_and_backoff_only_on_failure(relay, monkeypatch):
    _, responses = relay
    assert remote.status() == "relay"
    responses.assert_not_called()
    assert remote.ready() and remote.ready()
    assert responses.call_count == 2
    request = responses.call_args.args[0]
    assert request.method == "GET" and str(request.url) == ORIGIN + "health"
    responses.return_value = httpx.Response(307, headers={"Location": "https://example.org"})
    assert not remote.ready() and remote.status() == "waiting"
    assert not remote.ready()
    assert responses.call_count == 3
    monkeypatch.setattr(remote, "_retry_at", 0.0)
    responses.return_value = httpx.Response(200, json={"ok": True})
    assert remote.ready() and remote.status() == "relay"


def test_max_window_in_memory_form_and_direct_model_no_cache(relay, capsys):
    settings, responses = relay
    pcm = b"\x01\x02" * (16000 * 18)
    responses.side_effect = [
        httpx.Response(200, json={"text": "  转写成功。 "}),
        httpx.Response(200, json={"text": "   "}),
    ]
    assert remote.transcribe(pcm) == "转写成功。"
    assert remote.transcribe(pcm) == ""
    assert responses.call_count == 2
    for call in responses.call_args_list:
        req = call.args[0]
        assert str(req.url) == ORIGIN + "transcriptions"
        assert req.method == "POST" and req.headers["cache-control"] == "no-store"
        assert req.headers["authorization"].startswith("Bearer ")
        body = req.content
        assert 512 * 1024 < len(body) < 600 * 1024
        message = BytesParser(policy=policy.default).parsebytes(
            ("Content-Type: " + req.headers["content-type"] + "\r\n\r\n").encode() + body
        )
        parts = {p.get_param("name", header="content-disposition"): p for p in message.iter_parts()}
        assert set(parts) == {"file", "language", "model"}
        assert parts["model"].get_payload() == "stt-qwen3-asr-600m-int8"
        assert parts["language"].get_payload() == "zh"
        assert parts["file"].get_filename() == "speech.wav"
        assert parts["file"].get_content_type() == "audio/wav"
        with wave.open(io.BytesIO(parts["file"].get_payload(decode=True))) as source:
            assert source.getparams()[:3] == (1, 2, 16000)
            assert source.readframes(source.getnframes()) == pcm
    assert list(settings.parent.iterdir()) == [settings]
    assert capsys.readouterr() == ("", "")


def test_invalid_pcm_is_not_sent(relay):
    _, responses = relay
    for pcm in (b"", b"x", bytes(18 * 32000 + 2)):
        with pytest.raises(CloudError):
            remote.transcribe(pcm)
    responses.assert_not_called()


@pytest.mark.parametrize(
    "invalid",
    [
        [],
        [(TURN_HEADER, TURN_CONFIG), (TURN_HEADER.lower(), TURN_CONFIG)],
        [(TURN_HEADER, TURN_CONFIG.replace("0.35", "0.5"))],
        [(TURN_HEADER, json.dumps(json.loads(TURN_CONFIG)))],
        [(TURN_HEADER, TURN_CONFIG + "," + TURN_CONFIG)],
    ],
)
def test_diarization_echo_required_without_disrupting_asr(relay, invalid):
    _, responses = relay
    pcm = bytes(32000)
    payload = {"duration_ms": 1000, "segments": []}
    responses.side_effect = [
        httpx.Response(200, headers=invalid, json=payload),
        httpx.Response(200, headers={TURN_HEADER.lower(): TURN_CONFIG}, json=payload),
        httpx.Response(200, json={"text": "测试"}),
    ]
    with remote.relay_client() as client:
        with pytest.raises(ValueError, match="configuration"):
            remote.diarize(pcm, client=client)
        assert remote.status() == "relay"
        assert remote.diarize(pcm, client=client) == []
        assert remote.transcribe(pcm, client=client) == "测试"
    first, second, asr = [call.args[0] for call in responses.call_args_list]
    for req in (first, second):
        assert str(req.url) == ORIGIN + "diarization"
        assert req.headers.get_list(TURN_HEADER) == [TURN_CONFIG]
        assert req.headers["content-type"] == "audio/wav"
        assert req.content[:4] == b"RIFF" and req.content[44:] == pcm
    assert TURN_HEADER not in asr.headers


@pytest.mark.parametrize("failure", [httpx.Response(408), httpx.WriteTimeout("secret")])
def test_upload_retries_once_in_memory(relay, failure, monkeypatch):
    _, responses = relay
    monkeypatch.setattr(remote.time, "sleep", lambda _: None)
    responses.side_effect = [failure, httpx.Response(200, json={"text": "成功"})]
    assert remote.transcribe(bytes(640)) == "成功"
    assert responses.call_count == 2
    assert remote.status() == "relay"


@pytest.mark.parametrize("code,times,reason", [(408, 2, "上传"), (504, 1, "模型响应"), (422, 1, "格式")])
def test_upload_failure_is_distinct_from_invalid_audio(relay, monkeypatch, code, times, reason):
    _, responses = relay
    monkeypatch.setattr(remote.time, "sleep", lambda _: None)
    responses.return_value = httpx.Response(code)
    with pytest.raises(CloudError, match=reason):
        remote.transcribe(bytes(640))
    assert responses.call_count == times


def test_pooled_client_does_not_replay_response_cookies_or_transcripts(relay):
    _, responses = relay
    responses.side_effect = [
        httpx.Response(200, json={"text": value}, headers={"Set-Cookie": "s=test"})
        for value in ("one", "two")
    ]
    with remote.relay_client() as client:
        assert remote.transcribe(bytes(640), client=client) == "one"
        assert not client.cookies
        assert remote.transcribe(bytes(640), client=client) == "two"
    assert "cookie" not in responses.call_args.args[0].headers
    assert client.is_closed


@pytest.mark.parametrize("status", [400, 413, 415, 422])
def test_permanent_request_error_needs_user_retry(relay, status):
    _, responses = relay
    responses.return_value = httpx.Response(status, text="private")
    with pytest.raises(CloudError) as exc:
        remote.transcribe(bytes(1280))
    assert "private" not in str(exc.value)


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, json={"text": 4}),
        httpx.Response(200, json={"text": "private" * 30000}),
        httpx.Response(200, text="private"),
        httpx.Response(401, text="private"),
        httpx.Response(429, text="private"),
        httpx.Response(503, text="private"),
        httpx.ReadTimeout("private"),
    ],
)
def test_malformed_or_unavailable_relay_does_not_leak_data(relay, response, caplog):
    _, responses = relay
    responses.side_effect = [response]
    with pytest.raises(remote.Unavailable) as exc:
        remote.transcribe(bytes(1280))
    assert "private" not in str(exc.value) + caplog.text
    assert remote.status() == "waiting"
