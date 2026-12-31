import io
import json
import ssl
import wave

import certifi
import httpx
import pytest
from fastapi.testclient import TestClient

from tools.qwen_relay import ASR_LIMIT, make_app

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


def client(handler, ip=PEER, **audio):
    return TestClient(
        make_app(
            PEER,
            "https://example.invalid/v1",
            "mock",
            "test-upstream",
            SECRET,
            httpx.MockTransport(handler),
            **audio,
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


def test_qwen4_caps_generation_and_rejects_truncation():
    def reply(r):
        b = json.loads(r.content)
        assert b["max_tokens"] == 4096
        assert b["chat_template_kwargs"] == {"enable_thinking": False}
        return httpx.Response(200, json={"choices": [{"finish_reason": "length", "message": {"content": "{}"}}]})

    app = make_app(PEER, "https://example.invalid/v1", "qwen4", "fake",
                   SECRET, httpx.MockTransport(reply))
    with TestClient(app, client=(PEER, 9000)) as c:
        req = dict(CHAT, model="qwen4")
        assert c.post("/v1/chat/completions", json=req, headers=HEAD).status_code == 502
        assert c.post("/v1/chat/completions", json=dict(req,max_tokens=1), headers=HEAD).status_code == 400


def test_upstream_timeout_does_not_report_format_errors(capsys):
    def fail(_):
        raise httpx.ReadTimeout("sensitive")

    with client(fail, **ASR) as c:
        assert c.post("/v1/chat/completions", json=CHAT, headers=HEAD).status_code == 504
        assert c.post(ROUTE, data=FIELDS, files={"file": ("x.wav", wav())}, headers=ASR_HEAD).status_code == 504
    assert "sensitive" not in capsys.readouterr().out


def test_slow_upload_is_retryable_and_never_sent_to_asr(monkeypatch):
    from tools import qwen_relay

    with client(never, **ASR) as c:
        def timeout(*args):
            raise TimeoutError
        monkeypatch.setattr(qwen_relay, "_audio_file", timeout)
        assert c.post(ROUTE, data=FIELDS, files={"file": ("x.wav", wav())}, headers=ASR_HEAD).status_code == 408


ASR = {
    "asr_origin": "https://192.0.2.1:18082/v1",
    "asr_service_key": "mock-asr-upstream",
    "asr_access_key": "a" * 43,
    "asr_ca_file": certifi.where(),
}
ASR_HEAD = {"Authorization": "Bearer " + ASR["asr_access_key"]}
FIELDS = {"model": "stt-qwen3-asr-600m-int8", "language": "zh"}
ROUTE = "/v1/audio/transcriptions"
HEALTH = "/v1/audio/health"
TURN_HEADER = "X-Diarization-Config"
TURN_CONFIG = (
    '{"window_shift_ratio":0.18,"threshold":0.35,"min_duration_on":0.14,'
    '"min_duration_off":0.12,"num_clusters":-1}'
)


def wav(frames=4000, rate=16000, channels=1, width=2):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as stream:
        stream.setparams((channels, width, rate, frames, "NONE", ""))
        stream.writeframes(b"\x16" * frames * channels * width)
    return buf.getvalue()


def never(_):
    raise AssertionError("unexpected upstream request")


def test_diarization_is_audio_only_and_preserves_bounds():
    path = "/v1/audio/diarization"
    audio = wav()
    header = {
        **ASR_HEAD,
        "Content-Type": "audio/wav",
        TURN_HEADER: TURN_CONFIG,
        "X-Other": "discard",
    }
    turn = {"start_ms": 5, "end_ms": 230, "speaker": 1, "overlap": False}

    def upstream(req):
        assert str(req.url) == ASR["asr_origin"] + "/audio/diarization"
        assert req.headers["authorization"] == "Bearer " + ASR["asr_service_key"]
        assert req.headers["content-type"] == "audio/wav" and req.content == audio
        assert req.headers.get_list(TURN_HEADER) == [TURN_CONFIG]
        assert "X-Other" not in req.headers
        return httpx.Response(
            200,
            headers={TURN_HEADER: TURN_CONFIG, "X-Other": "discard"},
            json={"duration_ms": 250, "segments": [{**turn, "name": "private"}]},
        )

    with client(upstream, **ASR) as c:
        assert c.post(path, headers=HEAD, content=audio).status_code == 401
        assert c.post(path, headers=ASR_HEAD, content=audio).status_code == 415
        assert c.post(path, headers=header, content=wav(rate=8000)).status_code == 422
        assert c.post(path, headers=header, content=wav(288001)).status_code == 422
        result = c.post(path, headers=header, content=audio)
        assert result.json() == {"duration_ms": 250, "segments": [turn]}
        assert result.headers["cache-control"] == "no-store"
        assert result.headers.get_list(TURN_HEADER) == [TURN_CONFIG]
        assert "X-Other" not in result.headers
        turn["end_ms"] = 300
        assert c.post(path, headers=header, content=audio).status_code == 502


@pytest.mark.parametrize(
    "invalid",
    [
        [],
        [(TURN_HEADER, TURN_CONFIG), (TURN_HEADER.lower(), TURN_CONFIG)],
        [(TURN_HEADER, TURN_CONFIG.replace("0.35", "0.50"))],
        [(TURN_HEADER, json.dumps(json.loads(TURN_CONFIG)))],
        [(TURN_HEADER, TURN_CONFIG.replace("0.18", "0.180"))],
        [(TURN_HEADER, TURN_CONFIG + "," + TURN_CONFIG)],
    ],
)
def test_diarization_requires_one_exact_config_and_upstream_echo(invalid):
    path = "/v1/audio/diarization"
    headers = [*ASR_HEAD.items(), ("Content-Type", "audio/wav")]
    with client(never, **ASR) as c:
        result = c.post(path, headers=headers + invalid, content=wav())
        assert result.status_code == 400
        assert TURN_HEADER not in result.headers

    def bad_reply(req):
        assert req.headers.get_list(TURN_HEADER) == [TURN_CONFIG]
        return httpx.Response(200, headers=invalid, json={"duration_ms": 250, "segments": []})

    with client(bad_reply, **ASR) as c:
        result = c.post(path, headers=[*headers, (TURN_HEADER, TURN_CONFIG)], content=wav())
        assert result.status_code == 502
        assert TURN_HEADER not in result.headers and "segments" not in result.json()


def test_audio_health_and_auth_isolated_from_chat():
    with client(never) as c:
        assert c.get(HEALTH, headers=ASR_HEAD).status_code == 404
    with client(never, "100.64.0.8", **ASR) as c:
        headers = {**ASR_HEAD, "X-Forwarded-For": PEER}
        assert c.get(HEALTH, headers=headers).status_code == 403
        assert c.post(ROUTE, headers=headers).status_code == 403
    with client(never, **ASR) as c:
        assert c.get("/health").json() == {"ok": True}
        assert c.get(HEALTH, headers=ASR_HEAD).json() == {"ok": True}
        for headers in ({}, HEAD, {"Authorization": "Bearer bad"}):
            assert c.get(HEALTH, headers=headers).status_code == 401
            assert c.post(ROUTE, headers=headers).status_code == 401
        chat = c.post("/v1/chat/completions", headers=ASR_HEAD, json=CHAT)
        assert chat.status_code == 401
        assert c.post(ROUTE + "?url=else", headers=ASR_HEAD).status_code == 400
        assert c.get("/v1/models", headers=ASR_HEAD).status_code == 404


def test_audio_forwards_only_fixed_fields_in_memory_each_time(monkeypatch, capsys):
    sample = wav(18 * 16000)
    calls = []
    contexts = []
    create_context = ssl.create_default_context

    def verify_context(**kwargs):
        assert kwargs == {"cafile": ASR["asr_ca_file"]}
        ctx = create_context(**kwargs)
        contexts.append(ctx)
        return ctx

    def check(req):
        calls.append(req)
        assert str(req.url) == ASR["asr_origin"] + "/audio/transcriptions"
        assert req.headers["authorization"] == "Bearer " + ASR["asr_service_key"]
        assert req.headers["cache-control"] == "no-store"
        assert "cookie" not in req.headers
        assert b"private.wav" not in req.content and sample in req.content
        assert b'filename="clip.wav"' in req.content
        assert FIELDS["model"].encode() in req.content and b"\r\nzh\r\n" in req.content
        text = "private transcript" if len(calls) == 1 else ""
        return httpx.Response(200, json={"text": text, "meta": "drop"})

    monkeypatch.setattr(ssl, "create_default_context", verify_context)
    monkeypatch.setattr("python_multipart.multipart.File.flush_to_disk", never)
    with client(check, **ASR) as c:
        for text in ("private transcript", ""):
            r = c.post(
                ROUTE,
                headers={**ASR_HEAD, "Cookie": "ignore"},
                data=FIELDS,
                files={"file": ("private.wav", sample, "audio/wav")},
            )
            assert r.status_code == 200 and r.json() == {"text": text}
            assert r.headers["cache-control"] == "no-store"
    assert len(calls) == 2 and len(contexts) == 1
    assert contexts[0].check_hostname and contexts[0].verify_mode == ssl.CERT_REQUIRED
    logs = capsys.readouterr()
    assert logs.out.count("asr 200") == 2
    for value in ("private", ASR["asr_access_key"], ASR["asr_service_key"]):
        assert value not in logs.out + logs.err


@pytest.mark.parametrize(
    "invalid",
    [
        {"asr_origin": "http://192.0.2.1:18082/v1"},
        {"asr_origin": "https://192.0.2.1:18082/v1?path=other"},
        {"asr_origin": "https://192.0.2.1:18082/admin"},
        {"asr_access_key": SECRET},
        {"asr_access_key": "short"},
        {"asr_service_key": ""},
        {"asr_ca_file": None},
    ],
)
def test_audio_settings_fail_closed(invalid):
    with pytest.raises(ValueError):
        client(never, **{**ASR, **invalid})


def test_relay_reuses_and_closes_isolated_stateless_pools():
    def reply(req):
        assert "cookie" not in req.headers
        if req.url.path.startswith("/v1/audio/"):
            data = {"text": "ok"}
        else:
            data = {"choices": [{"message": {"content": "{}"}}]}
        return httpx.Response(200, json=data, headers={"Set-Cookie": "s=test; Path=/"})

    with client(reply, **ASR) as c:
        audio, chat = c.app.state.audio_client, c.app.state.chat_client
        assert audio is not chat
        for _ in range(2):
            files = {"file": ("x.wav", wav(), "audio/wav")}
            assert c.post(ROUTE, data=FIELDS, files=files, headers=ASR_HEAD).status_code == 200
            assert c.post("/v1/chat/completions", json=CHAT, headers=HEAD).status_code == 200
            assert c.app.state.audio_client is audio and not audio.cookies
            assert c.app.state.chat_client is chat and not chat.cookies
    assert audio.is_closed and chat.is_closed


def test_audio_rejects_wrong_fields_duplicates_and_oversize():
    with client(never, **ASR) as c:
        c.headers.update(ASR_HEAD)
        file = ("sample.wav", wav(), "audio/wav")
        for data in (
            {},
            {**FIELDS, "model": "else"},
            {**FIELDS, "language": "en"},
            {**FIELDS, "url": "https://example.invalid/"},
        ):
            assert c.post(ROUTE, data=data, files={"file": file}).status_code == 422
        for extra in ("file", "audio"):
            files = [("file", file), (extra, file)]
            assert c.post(ROUTE, data=FIELDS, files=files).status_code == 422
        assert c.post(ROUTE, json=FIELDS).status_code == 422
        assert c.post(ROUTE, content=b"x" * (ASR_LIMIT + 1)).status_code == 413
        large = {"file": ("x", b"a" * ASR_LIMIT)}
        assert c.post(ROUTE, data=FIELDS, files=large).status_code == 413


def test_audio_malformed_multipart_suppresses_parser_details(caplog):
    body = (
        b'--test\r\nContent-Disposition: form-data; name="file"; filename="clip.wav"'
        b"\r\nContent-Transfer-Encoding: personal-value\r\n\r\ncontent\r\n--test--\r\n"
    )
    with client(never, **ASR) as c:
        headers = {**ASR_HEAD, "Content-Type": "multipart/form-data; boundary=test"}
        r = c.post(ROUTE, headers=headers, content=body)
        assert r.status_code == 422
    assert "personal-value" not in caplog.text + r.text


def test_audio_requires_complete_mono_pcm16_wav_at_16khz():
    with client(never, **ASR) as c:
        for sample in (
            b"not audio",
            wav(0),
            wav(rate=8000),
            wav(channels=2),
            wav(width=1),
            wav(18 * 16000 + 1),
            wav()[:-2],
            wav() + b"extra",
        ):
            r = c.post(
                ROUTE,
                headers=ASR_HEAD,
                data=FIELDS,
                files={"file": ("clip.wav", sample, "audio/wav")},
            )
            assert r.status_code == 422


def test_audio_errors_do_not_expose_payload_or_follow_redirects(capsys):
    results = iter(
        [
            httpx.Response(307, headers={"location": "https://example.invalid/"}),
            httpx.Response(200, json={"text": {"private": True}}),
            httpx.Response(429, text="private"),
            httpx.ConnectError("private"),
        ]
    )

    def answer(_):
        result = next(results)
        if isinstance(result, Exception):
            raise result
        return result

    with client(answer, **ASR) as c:
        for expected in (502, 502, 429, 502):
            r = c.post(
                ROUTE,
                headers=ASR_HEAD,
                data=FIELDS,
                files={"file": ("private.wav", wav(), "audio/wav")},
            )
            assert r.status_code == expected and "private" not in r.text
    logs = capsys.readouterr()
    assert "private" not in logs.out + logs.err
