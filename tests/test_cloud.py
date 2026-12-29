"""All cloud requests are intercepted. No real speech, account or model access."""

import json
import wave

import httpx
import pytest

from app import cloud


@pytest.fixture(autouse=True)
def mock_http(monkeypatch):
    client = httpx.Client
    pending = []
    seen = []

    def dispatch(request):
        seen.append(request)
        result = pending.pop(0)
        if isinstance(result, Exception):
            raise result
        if isinstance(result, httpx.Response):
            return result
        return httpx.Response(200, json=result)

    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kw: client(transport=httpx.MockTransport(dispatch), **kw),
    )
    monkeypatch.setattr(cloud, "POLL_S", 0)
    return pending, seen


@pytest.fixture
def wav(tmp_path):
    path = tmp_path / "private-filename.wav"
    with wave.open(str(path), "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(bytes(32000))
    return path


POLICY = {
    "data": {
        "upload_host": "https://uploads.oss-cn-beijing.aliyuncs.com",
        "upload_dir": "tmp",
        "oss_access_key_id": "fake",
        "signature": "temp_sig",
        "policy": "tmp_policy",
        "x_oss_object_acl": "private",
        "x_oss_forbid_overwrite": "true",
    }
}
SUBMITTED = {"output": {"task_id": "task"}}
DONE = {
    "output": {
        "task_status": "SUCCEEDED",
        "results": [
            {
                "transcription_url": "https://result.oss-cn-beijing.aliyuncs.com/task.json?Signature=private"
            }
        ],
    }
}


def test_asr_uses_dialect_word_bounds_and_no_credentials_outside_bailian(
    mock_http, wav
):
    pending, seen = mock_http
    pending.extend(
        [
            POLICY,
            {},
            SUBMITTED,
            {"output": {"task_status": "RUNNING"}},
            DONE,
            {
                "transcripts": [
                    {
                        "sentences": [
                            {"begin_time": 500, "end_time": 1010, "text": "第二句"},
                            {
                                "begin_time": 0,
                                "end_time": 9999,
                                "text": "第一句",
                                "speaker_id": 0,
                                "words": [{"end_time": 400}],
                            },
                        ]
                    }
                ]
            },
        ]
    )
    assert cloud.transcribe(wav, "test_asr") == [
        {"start_ms": 0, "end_ms": 400, "speaker": "说话人 1", "text": "第一句"},
        {"start_ms": 500, "end_ms": 1000, "speaker": "未确认", "text": "第二句"},
    ]
    assert not pending
    policy, upload, submit, poll, _, download = seen
    assert policy.url.params["action"] == "getPolicy"
    assert b"RIFF" in upload.content and wav.name.encode() not in upload.content
    for request in (upload, download):
        assert "authorization" not in request.headers
    for request in (policy, submit, poll):
        assert request.headers["authorization"] == "Bearer test_asr"
    assert submit.headers["X-DashScope-OssResourceResolve"] == "enable"
    body = json.loads(submit.content)
    assert body["model"] == cloud.MODEL
    assert body["parameters"]["diarization_enabled"] is True
    assert body["parameters"]["keep_dialect"] is True
    assert body["input"]["file_urls"][0].startswith("oss://tmp/")


def test_asr_empty_window_is_not_a_failure(mock_http, wav):
    pending, _ = mock_http
    pending.extend(
        [
            POLICY,
            {},
            SUBMITTED,
            {"output": {"task_status": "FAILED", "code": "ASR_RESPONSE_HAVE_NO_WORDS"}},
        ]
    )
    assert cloud.transcribe(wav, "asr") == []


@pytest.mark.parametrize(
    "response",
    [
        {"output": {"task_status": "FAILED", "message": "private"}},
        httpx.Response(403, text="private"),
        httpx.ReadTimeout("private"),
        {
            "output": {
                "task_status": "SUCCEEDED",
                "results": [{"transcription_url": "http://private"}],
            }
        },
    ],
)
def test_asr_errors_do_not_expose_credentials(mock_http, wav, response):
    pending, seen = mock_http
    pending.extend([POLICY, {}, SUBMITTED, response])
    with pytest.raises(cloud.CloudError) as exc:
        cloud.transcribe(wav, "private")
    assert len(seen) == 4
    assert "private" not in str(exc.value)


def test_asr_poll_deadline(mock_http, wav, monkeypatch):
    monkeypatch.setattr(cloud, "WAIT_S", 0)
    mock_http[0].extend([POLICY, {}, SUBMITTED])
    with pytest.raises(cloud.CloudError, match="超时"):
        cloud.transcribe(wav, "asr")


def test_asr_does_not_trust_bad_offsets(mock_http, wav):
    mock_http[0].extend(
        [
            POLICY,
            {},
            SUBMITTED,
            DONE,
            {
                "transcripts": [
                    {
                        "sentences": [
                            {"begin_time": 2000, "end_time": 2001, "text": "超出时长"},
                        ]
                    }
                ]
            },
        ]
    )
    with pytest.raises(cloud.CloudError):
        cloud.transcribe(wav, "asr")


PRIMARY = ("https://primary.example/v1/", "fake_key1", "m1")
BACKUP = ("https://backup.example/v1/chat/completions", "fake_key2", "m2")
DISABLED = ("", "", "")
CHOICE = {
    "start_id": 10,
    "end_id": 12,
    "title": "聊月亮",
    "category": "童言",
    "reason": "孩子好奇月亮的去处",
}


def sentence(sid, recording="internal_clip"):
    return {
        "id": sid,
        "recording_id": recording,
        "start_ms": sid * 1000,
        "end_ms": sid * 1000 + 650,
        "text": f"关于月亮的第{sid}句",
        "speaker": "未确认",
    }


def response(obj):
    return {"choices": [{"message": {"content": json.dumps(obj, ensure_ascii=False)}}]}


def test_valid_choices_use_source_ids_and_do_not_return_model_quotes(mock_http):
    pending, seen = mock_http
    pending.append(
        response({"highlights": [{**CHOICE, "quote": "这是伪造的孩子原话"}, CHOICE]})
    )
    assert cloud.pick([sentence(10), sentence(12)], PRIMARY, BACKUP) == [CHOICE]
    assert (
        len(seen) == 1 and seen[0].url == "https://primary.example/v1/chat/completions"
    )
    body = json.loads(seen[0].content)
    assert body["response_format"] == {"type": "json_object"}
    content = body["messages"][1]["content"]
    assert "internal_clip" not in content and "关于月亮" in content


@pytest.mark.parametrize(
    "fault",
    [
        httpx.ConnectTimeout("timeout"),
        httpx.Response(429, text="busy"),
        httpx.Response(200, text="not-json"),
        response({"highlights": [dict(CHOICE, start_id=99)]}),
        response({"highlights": [dict(CHOICE, end_id=10.0)]}),
        response({"highlights": [dict(CHOICE, reason="")]}),
        response({"highlights": [dict(CHOICE, start_id=12, end_id=10)]}),
    ],
)
def test_primary_failure_gives_backup_the_same_context(mock_http, fault):
    pending, seen = mock_http
    pending.extend([fault, response({"highlights": [CHOICE]})])
    assert cloud.pick([sentence(10), sentence(12)], PRIMARY, BACKUP) == [CHOICE]
    assert seen[1].url == "https://backup.example/v1/chat/completions"
    assert seen[1].headers["authorization"] == "Bearer fake_key2"
    assert (
        json.loads(seen[0].content)["messages"]
        == json.loads(seen[1].content)["messages"]
    )


@pytest.mark.parametrize(
    "sentences",
    [
        [sentence(10), sentence(11, "different"), sentence(12)],
        [sentence(10), sentence(12, "different")],
        [sentence(10), dict(sentence(12), end_ms=100001)],
    ],
)
def test_invalid_recording_or_length_rejected(mock_http, sentences):
    mock_http[0].append(response({"highlights": [CHOICE]}))
    with pytest.raises(cloud.CloudError):
        cloud.pick(sentences, PRIMARY, DISABLED)


def test_nothing_worth_selecting_is_valid(mock_http):
    pending, seen = mock_http
    pending.append(response({"highlights": []}))
    assert cloud.pick([], PRIMARY, BACKUP) == []
    assert not seen
    assert cloud.pick([sentence(10)], PRIMARY, BACKUP) == []
    assert len(seen) == 1


def test_multi_window_model_ranking_keeps_last_conversation(mock_http, monkeypatch):
    monkeypatch.setattr(cloud, "_BATCH_CHARS", 1)
    pending, seen = mock_http
    for i in range(6):
        pending.append(response({"highlights": [dict(CHOICE, start_id=i, end_id=i)]}))
    pending.append(response({"chosen": [5, 2]}))
    results = cloud.pick([sentence(i, str(i)) for i in range(6)], PRIMARY, DISABLED)
    assert [x["start_id"] for x in results] == [5, 2]
    assert len(seen) == 7


def test_session_aliases_link_matched_labels_but_not_old_clip_numbers():
    lines = [
        dict(
            sentence(i, recording=f"internal_{i}"),
            session_id="private-device-identity",
            speaker_linked=i < 3,
            speaker="讲话人 1",
        )
        for i in range(1, 5)
    ]
    rows = next(cloud._chunks(lines))
    assert rows[0][4] == rows[1][4] and rows[2][4] != rows[3][4]
    assert len({r[0] for r in rows}) == 4
    assert "private-device-identity" not in str(rows)


def test_family_details_never_leave_in_model_metadata_or_backup(mock_http):
    from app import jobs

    original = [
        dict(
            sentence(i),
            session_id="private-session",
            speaker_linked=True,
            speaker="慕容小桃",
            speaker_manual=False,
            member_id=9,
            speaker_options=["小桃", "慕容小桃"],
            initial_text="私有初稿",
            text="慕容小桃说，今天小桃想去公园。",
        )
        for i in [10, 12]
    ]
    safe = jobs._model_rows(original, ["小桃", "慕容小桃"])
    assert (
        original[0]["text"].startswith("慕容小桃")
        and safe[0]["speaker"] in safe[0]["text"]
    )
    pending, seen = mock_http
    pending.extend(
        [httpx.ConnectTimeout("timeout"), response({"highlights": [CHOICE]})]
    )
    assert cloud.pick(safe, PRIMARY, BACKUP) == [CHOICE]
    assert len(seen) == 2
    for req in seen:
        msg = json.loads(req.content)["messages"][1]["content"]
        assert "公园" in msg
        for info in [
            "私有初稿",
            "慕容",
            "小桃",
            "private-session",
            "member_id",
            "speaker_options",
        ]:
            assert info not in msg
