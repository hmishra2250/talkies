"""AssemblyAI contract and outbound guards, using fake TLS connections only."""

from __future__ import annotations

import io
import json
import wave
from typing import Any

import pytest

from talkies import assemblyai as aai
from talkies import ledger, outbound
from talkies.config import save_setting

KEY = "test_key_never_real"
ID = "0072a82b-aa22-4962-add2-6121c36c17c6"
OTHER_ID = "f756988d-47e2-4ca3-96ce-04bb168f8f2a"
URL = f"https://cdn.eu.assemblyai.com/upload/{OTHER_ID}"


def wav(seconds: float = 0.1) -> bytes:
    stream = io.BytesIO()
    with wave.open(stream, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b"\x00\x00" * int(seconds * 8000))
    return stream.getvalue()


class Response:
    def __init__(self, status: int, body: Any):
        self.status = status
        self.body = body if isinstance(body, bytes) else json.dumps(body).encode()

    def read(self, size: int) -> bytes:
        return self.body[:size]


class Fake:
    def __init__(self, monkeypatch):
        self.answers: list[Response | BaseException] = []
        self.requests: list[dict[str, Any]] = []
        self.connections: list[Any] = []
        self.hook = lambda: None
        fake = self

        class Connection:
            def __init__(self, host, **kwargs):
                self.host = host
                self.timeout = kwargs["timeout"]
                self.closed = False
                self.sent = False
                fake.connections.append(self)

            def connect(self):
                return None

            def request(self, method, path, *, body, headers):
                self.sent = True
                fake.requests.append(
                    {
                        "host": self.host,
                        "method": method,
                        "path": path,
                        "body": body,
                        "headers": headers,
                        "timeout": self.timeout,
                    }
                )

            def getresponse(self):
                fake.hook()
                answer = fake.answers.pop(0)
                if isinstance(answer, BaseException):
                    raise answer
                return answer

            def close(self):
                self.closed = True

        def connection(host, **kwargs):
            outbound._under_way()  # the real wrapper requires a recorded outbound trip
            return Connection(host, **kwargs)

        monkeypatch.setattr(outbound, "https", connection)
        monkeypatch.setattr(aai.time, "sleep", lambda seconds: None)

    def answer(self, body: Any, status: int = 200):
        self.answers.append(Response(status, body))

    def upload(self):
        self.answer({"upload_url": URL})

    def completed(self, **updates):
        self.answer(
            {
                "id": ID,
                "status": "completed",
                "speech_model_used": aai.ASYNC,
                "text": "A useful transcript.",
                **updates,
            }
        )

    def deleted(self):
        # The API returns the transcript object. There is no documented "deleted" status.
        self.answer({"id": ID, "status": "completed", "text": None})


@pytest.fixture
def fake(monkeypatch):
    return Fake(monkeypatch)


def test_sync_uses_only_eu_config_first_no_filename_or_key_in_url(fake, monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "https://bad.example")
    fake.answer({"text": "Hello world.", "session_id": ID})
    result = aai.transcribe(wav(), key=KEY, model=aai.SYNC)
    assert result.text == "Hello world." and result.model == aai.SYNC
    assert result.cleanup == "not_applicable" and result.seconds >= 0
    assert len(fake.requests) == 1
    request = fake.requests[0]
    assert (request["host"], request["path"], request["method"]) == (
        "sync.eu.assemblyai.com",
        "/v1/transcribe",
        "POST",
    )
    assert request["body"].index(b'name="config"') < request["body"].index(b'name="audio"')
    assert b'{"language_codes":["en"]}' in request["body"]
    assert wav() in request["body"]
    assert request["headers"]["Authorization"] == KEY
    assert request["headers"]["X-AAI-Model"] == aai.SYNC
    assert int(request["headers"]["Content-Length"]) == len(request["body"])
    assert request["timeout"] <= 35
    assert all(connection.closed for connection in fake.connections)
    (trip,) = ledger.trips()
    assert (trip["who"], trip["why"], trip["state"]) == ("AssemblyAI", "compare_cloud", "done")
    assert KEY not in json.dumps(trip) and "Hello world" not in json.dumps(trip)


def test_never_send_blocks_before_a_connection_or_upload(fake):
    save_setting("behavior", "never_send", True)
    with pytest.raises(outbound.Blocked):
        aai.transcribe(wav(), key=KEY, model=aai.SYNC)
    assert not fake.connections and not fake.requests


@pytest.mark.parametrize(
    "key", ["", "x\r\nAuthorization: other", "two words", "á", "x" * 513, None]
)
def test_invalid_keys_do_not_connect(fake, key):
    with pytest.raises(aai.Error, match="invalid_key"):
        aai.transcribe(wav(), key=key, model=aai.SYNC)
    assert not fake.requests


@pytest.mark.parametrize("audio", [b"", b"not wav" * 50, wav()[:-2], wav(0.01)])
def test_invalid_or_short_audio_does_not_connect(fake, audio):
    with pytest.raises(aai.Error) as caught:
        aai.transcribe(audio, key=KEY, model=aai.SYNC)
    assert caught.value.cleanup == "not_sent"
    assert not fake.connections


def test_unsupported_model_does_not_connect(fake):
    with pytest.raises(aai.Error, match="unsupported_model"):
        aai.transcribe(wav(), key=KEY, model="universal-3-5-pro")
    assert not fake.connections


@pytest.mark.parametrize("status", [301, 307, 401, 429, 503])
def test_redirects_errors_and_rate_limits_are_not_retried_or_echoed(fake, status):
    fake.answer({"error": KEY + " private transcript"}, status)
    with pytest.raises(aai.Error) as caught:
        aai.transcribe(wav(), key=KEY, model=aai.SYNC)
    assert caught.value.code == f"http_{status}"
    assert KEY not in str(caught.value) and "private transcript" not in str(caught.value)
    assert len(fake.requests) == 1
    assert all(connection.closed for connection in fake.connections)


@pytest.mark.parametrize("body", [b"malformed", [], {"text": None}, {"text": "\ud800"}])
def test_malformed_success_is_not_a_transcript(fake, body):
    fake.answer(body)
    with pytest.raises(aai.Error, match="invalid_response"):
        aai.transcribe(wav(), key=KEY, model=aai.SYNC)


def test_response_bytes_are_bounded(fake, monkeypatch):
    monkeypatch.setattr(aai, "MAX_RESPONSE", 20)
    fake.answer(b" " * 21)
    with pytest.raises(aai.Error, match="response_too_large"):
        aai.transcribe(wav(), key=KEY, model=aai.SYNC)


def test_async_polls_and_deletes_on_the_same_regional_host(fake):
    fake.upload()
    fake.answer({"id": ID, "status": "queued"})
    fake.completed()
    fake.deleted()
    result = aai.transcribe(wav(), key=KEY, model=aai.ASYNC)
    assert (result.text, result.model, result.cleanup, result.remote_id) == (
        "A useful transcript.",
        aai.ASYNC,
        "deleted",
        ID,
    )
    assert [r["method"] for r in fake.requests] == ["POST", "POST", "GET", "DELETE"]
    assert {r["host"] for r in fake.requests} == {"api.eu.assemblyai.com"}
    assert fake.requests[0]["body"] == wav()
    body = json.loads(fake.requests[1]["body"])
    assert body == {
        "audio_url": URL,
        "speech_models": [aai.ASYNC],
        "language_code": "en",
        "language_detection": False,
        "disfluencies": False,
    }
    assert fake.requests[-1]["path"] == f"/v2/transcript/{ID}"
    assert ledger.trips()[0]["state"] == "done"


def test_cleanup_failure_preserves_transcript_and_id_but_marks_ledger_failed(fake):
    fake.upload()
    fake.completed()
    fake.answer({"error": "unavailable"}, 503)
    result = aai.transcribe(wav(), key=KEY, model=aai.ASYNC)
    assert result.text and result.cleanup == "delete_failed" and result.remote_id == ID
    assert ledger.trips()[0]["state"] == "failed"
    assert [r["method"] for r in fake.requests] == ["POST", "POST", "DELETE"]


@pytest.mark.parametrize(
    "updates,code",
    [
        ({"status": "error", "error": KEY}, "transcription_failed"),
        ({"status": "unexpected"}, "invalid_job_status"),
        ({"speech_model_used": "other"}, "model_mismatch"),
        ({"text": None}, "invalid_response"),
    ],
)
def test_known_async_job_is_deleted_even_after_bad_results(fake, updates, code):
    fake.upload()
    fake.completed(**updates)
    fake.deleted()
    with pytest.raises(aai.Error) as caught:
        aai.transcribe(wav(), key=KEY, model=aai.ASYNC)
    assert (caught.value.code, caught.value.cleanup, caught.value.remote_id) == (
        code,
        "deleted",
        ID,
    )
    assert KEY not in str(caught.value)
    assert fake.requests[-1]["method"] == "DELETE"


def test_poll_response_cannot_redirect_cleanup_to_another_id(fake):
    fake.upload()
    fake.answer({"id": ID, "status": "queued"})
    fake.completed(id=OTHER_ID)
    fake.deleted()
    with pytest.raises(aai.Error, match="job_mismatch") as caught:
        aai.transcribe(wav(), key=KEY, model=aai.ASYNC)
    assert caught.value.remote_id == ID and caught.value.cleanup == "deleted"
    assert fake.requests[-1]["path"] == f"/v2/transcript/{ID}"


@pytest.mark.parametrize("job_id", ["../private", ID + "/../../x", KEY, None])
def test_invalid_job_id_is_reported_as_unresolved_without_using_it_in_a_request(fake, job_id):
    fake.upload()
    fake.answer({"id": job_id, "status": "queued"})
    with pytest.raises(aai.Error) as caught:
        aai.transcribe(wav(), key=KEY, model=aai.ASYNC)
    assert caught.value.code == "invalid_job_id" and caught.value.cleanup == "job_unknown"
    assert not caught.value.remote_id
    assert len(fake.requests) == 2


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/private",
        "https://bad.example/upload/" + ID,
        "https://cdn.eu.assemblyai.com/upload/" + ID + "?secret=1",
        "https://[bad/upload/" + ID,
    ],
)
def test_malformed_upload_locations_are_never_followed_or_sent_to_submit(fake, url):
    fake.answer({"upload_url": url})
    with pytest.raises(aai.Error, match="invalid_upload_response") as caught:
        aai.transcribe(wav(), key=KEY, model=aai.ASYNC)
    assert caught.value.cleanup == "upload_unknown" and len(fake.requests) == 1


def test_interrupted_upload_is_not_retried_and_reports_unknown_remote_data(fake):
    fake.answers.append(OSError(KEY))
    with pytest.raises(aai.Error) as caught:
        aai.transcribe(wav(), key=KEY, model=aai.ASYNC)
    assert caught.value.code == "connection_failed" and caught.value.cleanup == "upload_unknown"
    assert len(fake.requests) == 1 and KEY not in str(caught.value)


def test_poll_deadline_still_deletes_known_job(fake, monkeypatch):
    monkeypatch.setattr(aai, "POLL_TIMEOUT", 0)
    fake.upload()
    fake.answer({"id": ID, "status": "processing"})
    fake.deleted()
    with pytest.raises(aai.Error, match="poll_timeout") as caught:
        aai.transcribe(wav(), key=KEY, model=aai.ASYNC)
    assert caught.value.cleanup == "deleted"
    assert len(fake.requests) == 3


def test_keyboard_interrupt_after_job_creation_attempts_delete(fake):
    fake.upload()
    fake.answer({"id": ID, "status": "queued"})
    fake.answers.append(KeyboardInterrupt())
    fake.deleted()
    with pytest.raises(aai.Error, match="cancelled") as caught:
        aai.transcribe(wav(), key=KEY, model=aai.ASYNC)
    assert caught.value.cleanup == "deleted"
    assert fake.requests[-1]["method"] == "DELETE"


def test_switch_enabled_during_upload_prevents_submit_and_reports_orphan(fake):
    fake.upload()
    fake.hook = lambda: save_setting("behavior", "never_send", True)
    with pytest.raises(aai.Error) as caught:
        aai.transcribe(wav(), key=KEY, model=aai.ASYNC)
    assert caught.value.code == "sending_blocked" and caught.value.cleanup == "job_unknown"
    assert len(fake.requests) == 1


def test_size_and_duration_limits_are_applied_before_sending(fake, monkeypatch):
    monkeypatch.setattr(aai, "MAX_WAV", len(wav()) - 1)
    with pytest.raises(aai.Error, match="invalid_wav"):
        aai.transcribe(wav(), key=KEY, model=aai.SYNC)
    monkeypatch.setattr(aai, "_wav_seconds", lambda content: 1200.1)
    with pytest.raises(aai.Error, match="duration_out_of_range"):
        aai.transcribe(wav(), key=KEY, model=aai.SYNC)
    assert not fake.connections


def test_failed_submit_reports_orphan_and_never_resubmits(fake):
    fake.upload()
    fake.answers.append(TimeoutError(KEY))
    with pytest.raises(aai.Error) as caught:
        aai.transcribe(wav(), key=KEY, model=aai.ASYNC)
    assert caught.value.code == "connection_failed" and caught.value.cleanup == "job_unknown"
    assert len(fake.requests) == 2 and not caught.value.remote_id


def test_failed_async_job_and_failed_delete_report_both_outcomes(fake):
    fake.upload()
    fake.completed(status="error", error=KEY)
    fake.answers.append(OSError(KEY))
    with pytest.raises(aai.Error) as caught:
        aai.transcribe(wav(), key=KEY, model=aai.ASYNC)
    assert caught.value.code == "transcription_failed"
    assert caught.value.cleanup == "delete_failed" and caught.value.remote_id == ID
    assert KEY not in str(caught.value)


def test_wrong_cleanup_id_is_not_accepted_as_deletion(fake):
    fake.upload()
    fake.completed()
    fake.answer({"id": OTHER_ID, "status": "completed"})
    result = aai.transcribe(wav(), key=KEY, model=aai.ASYNC)
    assert result.cleanup == "delete_failed" and result.remote_id == ID


def test_toggle_during_poll_does_not_bypass_never_send_for_delete(fake):
    fake.upload()
    fake.answer({"id": ID, "status": "queued"})
    fake.completed()

    def stop_after_result():
        if len(fake.requests) == 3:
            save_setting("behavior", "never_send", True)

    fake.hook = stop_after_result
    result = aai.transcribe(wav(), key=KEY, model=aai.ASYNC)
    assert result.cleanup == "delete_failed" and result.remote_id == ID
    assert len(fake.connections) == 3 and len(fake.requests) == 3
    assert {trip["state"] for trip in ledger.trips()} == {"failed", "blocked"}


def test_unwritable_outbound_record_blocks_before_sending(fake, monkeypatch):
    def full(**kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(ledger, "add", full)
    with pytest.raises(outbound.NotRecorded):
        aai.transcribe(wav(), key=KEY, model=aai.SYNC)
    assert not fake.requests and not fake.connections
