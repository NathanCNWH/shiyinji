"""Exercise the real recording queue without external requests or user data."""

import io
import wave
from unittest.mock import Mock

import httpx
import pytest
import test_voice_queue
from test_voice_queue import START, enqueue, values

from app import jobs, remote_voice, review, speakers, turn_groups, turns
from app.store import Store

store = test_voice_queue.store
TEXT = "你带书了吗？\n带了。"


def prediction(offset, a, b, *, right=2160):
    return [
        (offset + 100, offset + 1320, a, False),
        (offset + 1400, offset + right, b, False),
    ]


@pytest.fixture
def on(store, monkeypatch):
    monkeypatch.setenv("DIARY_SPEAKER_TURNS", "1")
    remote_voice.transcribe.return_value = TEXT
    model = Mock(side_effect=[prediction(3850, 2, 5), prediction(0, 7, 0)])
    monkeypatch.setattr(remote_voice, "diarize", model)
    monkeypatch.setattr(
        speakers,
        "_extract",
        lambda p, m, w, rows: {lid: (0, None) for lid, _, _ in rows},
    )
    enqueue(store)
    return model


def test_queue_persists_distinct_short_speakers_after_restart(store, on):
    assert jobs.run_one(store, "voice")
    assert values(store, "SELECT state FROM speaker_jobs") == ["queued"]
    assert on.call_count == 2 and remote_voice.transcribe.call_count == 1
    centered, original = (call.args[0] for call in on.call_args_list)
    assert centered == bytes(3850 * 32) + original + bytes(3850 * 32)
    first = START + 100
    with store.db() as db:
        rows = db.execute("SELECT * FROM lines ORDER BY start_ms").fetchall()
        assert "".join(r["text"] for r in rows) == TEXT
        assert [(r["start_ms"], r["end_ms"]) for r in rows] == [
            (first, first + 1360),
            (first + 1360, START + 2400),
        ]
        assert not db.execute("SELECT * FROM clip_deletions").fetchall()
        assert len(turn_groups.evidence(db, ["record-0"])) == 2
    resumed = Store(store.root)
    assert review.run_one(resumed)
    assert values(resumed, "SELECT state FROM speaker_jobs") == ["done"]
    numbers = values(resumed, "SELECT number FROM speaker_features ORDER BY line_id")
    assert len(set(numbers)) == 2 and all(numbers)
    speakers.analyze(resumed, "record-0")
    assert (
        values(resumed, "SELECT number FROM speaker_features ORDER BY line_id")
        == numbers
    )
    assert on.call_count == 2 and remote_voice.transcribe.call_count == 1


@pytest.mark.parametrize(
    "result",
    [
        [],
        [(3850, 6150, 0, False)],
        prediction(3850, 0, 0),
        [(3950, 5170, 0, True), (5250, 6010, 1, False)],
        [(3950, 5400, 0, False), (5050, 6010, 1, False)],
        httpx.ReadTimeout("private sample"),
        ValueError("invalid labels"),
    ],
)
def test_failed_or_ambiguous_model_never_drops_draft(store, on, result, caplog):
    on.side_effect = [result, []]
    assert jobs.run_one(store)
    assert values(store, "SELECT text FROM lines") == [TEXT]
    assert values(store, "SELECT state FROM recordings") == ["ready"]
    assert values(store, "SELECT state FROM speaker_jobs") == ["done"]
    assert not values(store, "SELECT clip FROM clip_deletions")
    assert (store.root / "audio" / "record" / "0.wav").is_file()
    assert "private sample" not in caplog.text and TEXT not in caplog.text


def test_disagreeing_second_pass_keeps_original(store, on):
    on.side_effect = [prediction(3850, 0, 1), prediction(0, 1, 1)]
    assert jobs.run_one(store)
    assert values(store, "SELECT text FROM lines") == [TEXT]
    assert on.call_count == 2


def test_disabled_does_not_touch_relay(store, on, monkeypatch):
    monkeypatch.delenv("DIARY_SPEAKER_TURNS")
    assert jobs.run_one(store)
    assert values(store, "SELECT text FROM lines") == [TEXT]
    on.assert_not_called()
    monkeypatch.setenv("DIARY_SPEAKER_TURNS", "1")
    monkeypatch.setattr(remote_voice, "enabled", lambda: False)
    assert not turns.enabled()


def test_speaker_model_cannot_turn_valid_source_into_empty(store, on):
    remote_voice.transcribe.return_value = "怎么了？对。"
    assert jobs.run_one(store)
    assert values(store, "SELECT text FROM lines ORDER BY start_ms") == [
        "怎么了？",
        "对。",
    ]
    assert not values(store, "SELECT line_id FROM line_deletions")


@pytest.mark.parametrize(
    "text", ["独白。", " ", "？！", "嗯。", "<asr_text>", "没有句号有逗号，但只有一句"]
)
def test_no_boundaries_no_extra_upload(store, on, text):
    remote_voice.transcribe.return_value = text
    assert jobs.run_one(store)
    on.assert_not_called()


def test_speaker_client_formats_pcm_and_exposes_only_times_and_labels():
    pcm = bytes(32000)

    def upstream(req):
        assert req.url.path == "/v1/audio/diarization"
        assert req.headers["content-type"] == "audio/wav"
        assert req.headers.get_list("X-Diarization-Config") == [
            remote_voice.DIARIZATION_CONFIG
        ]
        with wave.open(io.BytesIO(req.content), "rb") as reader:
            assert reader.getparams()[:3] == (1, 2, 16000)
            assert reader.readframes(16000) == pcm
        return httpx.Response(
            200,
            headers={"X-Diarization-Config": req.headers["X-Diarization-Config"]},
            json={
                "duration_ms": 1000,
                "segments": [
                    {
                        "start_ms": 0,
                        "end_ms": 980,
                        "speaker": 0,
                        "overlap": False,
                        "name": "irrelevant",
                    }
                ],
            },
        )

    with httpx.Client(
        base_url="http://test", transport=httpx.MockTransport(upstream)
    ) as client:
        assert remote_voice.diarize(pcm, client=client) == [(0, 980, 0, False)]


@pytest.mark.parametrize(
    "payload",
    [
        {"duration_ms": 900, "segments": []},
        {
            "duration_ms": 1000,
            "segments": [
                {"start_ms": 0, "end_ms": 1001, "speaker": 0, "overlap": False}
            ],
        },
        {
            "duration_ms": 1000,
            "segments": [
                {"start_ms": 0, "end_ms": 1000, "speaker": False, "overlap": False}
            ],
        },
        {
            "duration_ms": 1000,
            "segments": [{"start_ms": 0, "end_ms": 1000, "speaker": 0, "overlap": "0"}],
        },
    ],
)
def test_invalid_reply_is_not_asr_failure(payload):
    before = remote_voice._retry_at
    transport = httpx.MockTransport(
        lambda req: httpx.Response(
            200,
            headers={"X-Diarization-Config": req.headers["X-Diarization-Config"]},
            json=payload,
        )
    )
    with (
        httpx.Client(base_url="http://test", transport=transport) as client,
        pytest.raises(ValueError),
    ):
        remote_voice.diarize(bytes(32000), client=client)
    assert remote_voice._retry_at == before
