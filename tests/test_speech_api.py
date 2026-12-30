"""Provider contracts with fake TLS only. No account or network is needed."""

from __future__ import annotations

import base64
import http.client
import io
import json
import struct
import wave

import pytest

from talkies import ledger, outbound
from talkies import speech_api as api
from talkies.config import save_setting

KEY = "test-token-never-real"
ACCOUNT = "0123456789abcdef0123456789abcdef"
TEXT = "A useful recording."


def wav(seconds=0.1, *, rate=16000, channels=1, width=2):
    data = io.BytesIO()
    with wave.open(data, "wb") as audio:
        audio.setparams((channels, width, rate, 0, "NONE", ""))
        audio.writeframes(b"\0" * int(seconds * rate) * channels * width)
    return data.getvalue()


class Fake:
    def __init__(self, monkeypatch):
        self.requests = []
        self.connections = []
        self.answers = []
        self.connect_hook = lambda: None
        self.request_error = None
        fake = self

        class Connection:
            def __init__(self, host, timeout):
                self.host = host
                self.timeout = timeout
                self.closed = False
                fake.connections.append(self)

            def connect(self):
                fake.connect_hook()

            def request(self, method, path, *, body, headers):
                if fake.request_error:
                    raise fake.request_error
                fake.requests.append((self.host, method, path, body, headers))

            def getresponse(self):
                answer = fake.answers.pop(0)
                if isinstance(answer, BaseException):
                    raise answer
                status, body = answer

                class Response:
                    def read(self, size):
                        return body[:size]

                reply = Response()
                reply.status = status
                return reply

            def close(self):
                self.closed = True

        def connection(*args, **kwargs):
            outbound._under_way()
            return Connection(*args, **kwargs)

        monkeypatch.setattr(outbound, "https", connection)

    def answer(self, data, status=200):
        self.answers.append(
            (status, data if isinstance(data, bytes) else json.dumps(data).encode())
        )

    def success(self, model, **extra):
        answer = {"text": TEXT, **extra}
        if model != api.GROQ:
            answer = {"success": True, "errors": [], "result": answer}
        self.answer(answer)


@pytest.fixture
def fake(monkeypatch):
    return Fake(monkeypatch)


def call(model=api.WHISPER, **kwargs):
    return api.transcribe(wav(), model=model, key=KEY, account_id=ACCOUNT, **kwargs)


@pytest.mark.parametrize("model", api.MODELS)
def test_exact_endpoint_auth_and_private_ledger(fake, model, monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "https://wrong.example")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "unused-environment-token")
    fake.success(model)
    result = call(model)
    assert (result.text, result.model, result.vtt) == (TEXT, model, None)
    assert result.seconds >= 0
    assert len(fake.requests) == 1
    host, method, path, body, headers = fake.requests[0]
    assert method == "POST"
    if model == api.GROQ:
        assert (host, path) == ("api.groq.com", "/openai/v1/audio/transcriptions")
    else:
        assert host == "api.cloudflare.com"
        assert path == f"/client/v4/accounts/{ACCOUNT}/ai/run/{model}"
    assert headers["Authorization"] == f"Bearer {KEY}"
    assert headers["Accept"] == "application/json"
    assert int(headers["Content-Length"]) == len(body)
    assert KEY not in path and KEY.encode() not in body
    assert b"unused-environment-token" not in body
    assert all(c.closed and c.timeout == api.REQUEST_TIMEOUT for c in fake.connections)
    (entry,) = ledger.trips()
    assert (entry["who"], entry["why"], entry["what"], entry["state"]) == (
        "Groq" if model == api.GROQ else "Cloudflare",
        "speech_api",
        "one external recording",
        "done",
    )
    for value in [KEY, ACCOUNT, TEXT]:
        assert value not in json.dumps(entry)


@pytest.mark.parametrize("model", api.MODELS)
def test_wire_format_and_metadata_removed(fake, model):
    original = wav()
    metadata = b"original-filename-and-person-name"
    chunk = b"LIST" + struct.pack("<I", len(metadata)) + metadata
    if len(metadata) % 2:
        chunk += b"\0"
    marked = original[:36] + chunk + original[36:]
    marked = marked[:4] + struct.pack("<I", len(marked) - 8) + marked[8:] + b"trailing-secret"
    fake.success(model)
    api.transcribe(marked, model=model, key=KEY, account_id=ACCOUNT)
    _, _, _, body, headers = fake.requests[0]
    assert metadata not in body and b"trailing-secret" not in body
    if model == api.WHISPER:
        assert headers["Content-Type"] == "application/octet-stream"
        assert body == original
    elif model == api.TURBO:
        assert headers["Content-Type"] == "application/json"
        assert json.loads(body) == {
            "audio": base64.b64encode(original).decode(),
            "task": "transcribe",
        }
    else:
        boundary = headers["Content-Type"].split("boundary=")[1].encode()
        assert body.startswith(b"--" + boundary + b"\r\n")
        assert body.endswith(b"\r\n--" + boundary + b"--\r\n")
        assert b'name="model"\r\n\r\nwhisper-large-v3-turbo\r\n' in body
        assert b'name="response_format"\r\n\r\njson\r\n' in body
        assert b'name="temperature"\r\n\r\n0\r\n' in body
        assert b'name="file"; filename="recording.wav"' in body
        assert original in body and b'name="url"' not in body


@pytest.mark.parametrize("model", (api.WHISPER, api.TURBO))
def test_optional_vtt_is_returned_without_interpretation(fake, model):
    vtt = "WEBVTT\n\n00:00:00.000 --> 00:00:00.100\nA useful recording.\n"
    fake.success(model, vtt=vtt)
    assert call(model).vtt == vtt


def test_groq_cannot_inject_vtt_into_output(fake):
    fake.success(api.GROQ, vtt="not a supported Groq output")
    assert call(api.GROQ).vtt is None


@pytest.mark.parametrize("model", api.MODELS)
def test_never_send_prevents_any_connection(fake, model):
    save_setting("behavior", "never_send", True)
    with pytest.raises(outbound.Blocked):
        call(model)
    assert fake.connections == fake.requests == []


@pytest.mark.parametrize("model", api.MODELS)
def test_switch_changed_while_connecting_prevents_upload(fake, model):
    fake.connect_hook = lambda: save_setting("behavior", "never_send", True)
    with pytest.raises(outbound.Blocked):
        call(model)
    assert not fake.requests
    assert fake.connections and all(c.closed for c in fake.connections)
    assert any(t["state"] == "unsent" for t in ledger.trips())


@pytest.mark.parametrize("key", [None, "", "a\nb", "a\rb", "with space", "é", "x" * 513])
def test_invalid_keys_never_reach_network(fake, key):
    with pytest.raises(api.Error, match="invalid_key"):
        api.transcribe(wav(), model=api.WHISPER, key=key, account_id=ACCOUNT)
    assert not fake.connections


@pytest.mark.parametrize("account", [None, "", "../path", ACCOUNT + "?x", "z" * 32, "a" * 31])
def test_invalid_cloudflare_account_never_reaches_network(fake, account):
    with pytest.raises(api.Error, match="invalid_account_id"):
        api.transcribe(wav(), model=api.TURBO, key=KEY, account_id=account)
    assert not fake.connections


def test_only_named_models_are_accepted(fake):
    with pytest.raises(api.Error, match="unsupported_model"):
        call("https://wrong.example/transcribe")
    assert not fake.connections


@pytest.mark.parametrize(
    "audio",
    [b"", b"bad audio" * 20, wav(0.01), wav(120.01), wav(rate=4000), wav(width=1), wav(channels=3)],
)
def test_invalid_audio_never_reaches_network(fake, audio):
    with pytest.raises(api.Error, match="(invalid_wav|duration_out_of_range)"):
        api.transcribe(audio, model=api.GROQ, key=KEY)
    assert not fake.connections


def test_truncated_audio_never_reaches_network(fake):
    with pytest.raises(api.Error, match="invalid_wav"):
        api.transcribe(wav()[:-2], model=api.GROQ, key=KEY)
    assert not fake.connections


@pytest.mark.parametrize("status", [301, 302, 400, 401, 403, 429, 500, 503])
def test_failed_http_statuses_are_sanitized_and_never_retried(fake, status):
    fake.answer({"text": KEY, "error": "private-provider-error"}, status)
    with pytest.raises(api.Error) as caught:
        call()
    assert str(caught.value) == f"Speech API request failed (http_{status})."
    assert len(fake.requests) == 1 and all(c.closed for c in fake.connections)
    (entry,) = ledger.trips()
    assert entry["state"] == "failed"


@pytest.mark.parametrize(
    "answer",
    [
        b"not json",
        b"\xff",
        [],
        None,
        {},
        {"success": False},
        {"success": 1},
        {"success": True, "errors": [{"message": KEY}], "result": {"text": TEXT}},
        {"success": True, "result": []},
        {"success": True, "result": {}},
        {"success": True, "result": {"text": None}},
        {"success": True, "result": {"text": "\ud800"}},
        {"success": True, "result": {"text": TEXT, "vtt": 12}},
    ],
)
def test_malformed_responses_fail_safely(fake, answer):
    fake.answer(answer)
    with pytest.raises(api.Error) as caught:
        call()
    assert KEY not in str(caught.value) and TEXT not in str(caught.value)
    assert len(fake.requests) == 1 and all(c.closed for c in fake.connections)


def test_oversized_response_is_rejected_before_decoding(fake):
    fake.answer(b"x" * (api.MAX_RESPONSE + 1))
    with pytest.raises(api.Error, match="response_too_large"):
        call()


@pytest.mark.parametrize("error", [OSError(KEY), TimeoutError(KEY), http.client.BadStatusLine(KEY)])
def test_transport_errors_are_sanitized(fake, error):
    fake.answers.append(error)
    with pytest.raises(api.Error, match="connection_failed") as caught:
        call()
    assert KEY not in str(caught.value)
    assert len(fake.requests) == 1 and all(c.closed for c in fake.connections)


def test_partial_request_is_recorded_as_failed(fake):
    fake.request_error = BrokenPipeError(KEY)
    with pytest.raises(api.Error, match="connection_failed"):
        call()
    (entry,) = ledger.trips()
    assert entry["state"] == "failed"
    assert all(c.closed for c in fake.connections)


def test_cancellation_closes_connection_and_never_retries(fake):
    fake.answers.append(KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        call()
    assert len(fake.requests) == 1 and all(c.closed for c in fake.connections)


def test_empty_speech_is_a_valid_result(fake):
    fake.success(api.WHISPER, text="")
    assert call().text == ""
