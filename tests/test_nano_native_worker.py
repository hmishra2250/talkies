"""Framing, native ABI and resource lifetime for the stdlib-only worker."""

from __future__ import annotations

import array
import ctypes as ct
import io
import json
import struct
from types import SimpleNamespace

import pytest

from talkies import nano_native_worker as worker


def frame(values: list[float]) -> bytes:
    header = json.dumps({"op": "transcribe", "samples": len(values)}).encode() + b"\n"
    return header + struct.pack(f"<{len(values)}f", *values)


class FakeModel:
    def __init__(self) -> None:
        self.calls: list[list[float]] = []

    def transcribe(self, samples: array.array) -> str:
        self.calls.append(list(samples))
        if samples[0] < 0:
            raise RuntimeError("private audio or transcript detail")
        return "Recognised speech."


def run_requests(data: bytes) -> tuple[FakeModel, list[dict]]:
    model = FakeModel()
    replies = io.StringIO()
    worker.serve(model, io.BytesIO(data), replies)
    return model, [json.loads(line) for line in replies.getvalue().splitlines()]


def test_framed_requests_zero_audio_and_quit() -> None:
    data = frame([0.25, -0.5]) + frame([0.0] * 8) + frame([])
    data += b'{"op":"quit"}\n' + frame([1.0])
    model, replies = run_requests(data)
    assert model.calls == [[0.25, -0.5]]
    assert replies == [{"text": "Recognised speech."}, {"text": ""}, {"text": ""}]


@pytest.mark.parametrize(
    "line",
    [
        b"[]\n",
        b"null\n",
        b"bad\n",
        b"\xff\n",
        b'{"op":"other"}\n',
        b'{"op":"transcribe","samples":true}\n',
        b'{"op":"transcribe","samples":1.5}\n',
        b'{"op":"transcribe","samples":"1"}\n',
        b'{"op":"transcribe","samples":-1}\n',
        b'{"op":"transcribe","samples":480001}\n',
        b'{"op":"transcribe"}\n',
        b'{"op":"quit"}',
        b"x" * worker.MAX_HEADER_BYTES + b"\n",
    ],
)
def test_invalid_frame_stops_without_attempting_resynchronisation(line: bytes) -> None:
    model, replies = run_requests(line + frame([1.0]))
    assert not model.calls
    assert replies == [{"error": "invalid or incomplete audio request"}]


def test_incomplete_audio_stops_without_inference() -> None:
    model, replies = run_requests(b'{"op":"transcribe","samples":2}\n' + b"\0" * 7)
    assert not model.calls
    assert replies == [{"error": "invalid or incomplete audio request"}]


@pytest.mark.parametrize("sample", [float("nan"), float("inf"), -float("inf"), -0.25])
def test_bad_audio_or_inference_error_does_not_leak_content_and_preserves_next_frame(
    sample: float,
) -> None:
    _, replies = run_requests(frame([sample]) + frame([0.5]))
    assert replies == [
        {"error": "native speech recognition failed"},
        {"text": "Recognised speech."},
    ]


def test_short_reads_are_reassembled() -> None:
    class ShortReads(io.BytesIO):
        def read(self, size: int = -1) -> bytes:
            return super().read(min(size, 3))

    assert worker.read_exactly(ShortReads(b"abcdefgh"), 8) == b"abcdefgh"
    with pytest.raises(EOFError):
        worker.read_exactly(ShortReads(b"a"), 2)


class Function:
    """ctypes function double that accepts argtypes and restype assignment."""

    def __init__(self, function):
        self.function = function

    def __call__(self, *args):
        return self.function(*args)


def native_library(
    *, version=b"0.6.0", bad_size=False, bad_align=False, session_status=0, run_status=0
):
    events = []
    structures = {
        0: worker.LoadParams,
        1: worker.SessionParams,
        2: worker.RunParams,
        15: worker.BackendParams,
    }

    def init(kind, pointer):
        params = ct.cast(pointer, ct.POINTER(kind)).contents
        params.struct_size = ct.sizeof(kind)
        events.append(("init", kind.__name__))

    def load(path, params, output):
        events.append(("load", ct.cast(params, ct.POINTER(worker.LoadParams)).contents.backend))
        ct.cast(output, ct.POINTER(ct.c_void_p))[0] = 100
        return 0

    def session(model, params, output):
        if not session_status:
            ct.cast(output, ct.POINTER(ct.c_void_p))[0] = 200
        return session_status

    def backends(params):
        params = ct.cast(params, ct.POINTER(worker.BackendParams)).contents
        events.append(("backends", params.allowed_backends))
        return 0

    def run(session, samples, count, params):
        params = ct.cast(params, ct.POINTER(worker.RunParams)).contents
        events.append(("run", count, samples[0], params.language, params.timestamps))
        return run_status

    functions = {
        "version": lambda: version,
        "abi_struct_size": lambda i: ct.sizeof(structures[i]) + int(bad_size),
        "abi_struct_align": lambda i: ct.alignment(structures[i]) + int(bad_align),
        "log_set": lambda callback, context: events.append(("log", callback, context)),
        "backend_init_params_init": lambda p: init(worker.BackendParams, p),
        "init_backends_ex": backends,
        "model_load_params_init": lambda p: init(worker.LoadParams, p),
        "model_load_file": load,
        "session_params_init": lambda p: init(worker.SessionParams, p),
        "session_init": session,
        "run_params_init": lambda p: init(worker.RunParams, p),
        "model_backend": lambda p: b"CPU",
        "run": run,
        "full_text": lambda p: b"  Native speech.  ",
        "status_string": lambda status: b"NATIVE_STATUS",
        "session_free": lambda p: events.append(("free_session", p.value)),
        "model_free": lambda p: events.append(("free_model", p.value)),
    }
    lib = SimpleNamespace(**{"transcribe_" + name: Function(fn) for name, fn in functions.items()})
    return lib, events


@pytest.mark.parametrize(
    ("platform", "mask", "backend", "device"),
    [
        ("darwin", 3, 2, "gpu"),
        ("linux", 1, 1, "cpu"),
    ],
)
def test_backend_mask_inference_and_cleanup(monkeypatch, platform, mask, backend, device) -> None:
    lib, events = native_library()
    monkeypatch.setattr(worker.ct, "CDLL", lambda path: lib)
    monkeypatch.setattr(worker.sys, "platform", platform)
    model = worker.NativeNano("/verified/nano.gguf", "/verified/libtranscribe")
    assert model.device == device
    assert ("backends", mask) in events
    assert ("load", backend) in events
    assert ("log", None, None) in events
    assert model.transcribe(array.array("f", [0.25])) == "Native speech."
    assert ("run", 1, 0.25, b"en", 0) in events
    model.close()
    model.close()
    assert events[-2:] == [("free_session", 200), ("free_model", 100)]
    assert sum(event[0] == "free_model" for event in events) == 1


@pytest.mark.parametrize("kwargs", [{"version": b"0.5.0"}, {"bad_size": True}, {"bad_align": True}])
def test_version_and_abi_rejected_before_native_initialisation(monkeypatch, kwargs) -> None:
    lib, events = native_library(**kwargs)
    monkeypatch.setattr(worker.ct, "CDLL", lambda path: lib)
    with pytest.raises(RuntimeError, match="runtime"):
        worker.NativeNano("/verified/nano.gguf", "/verified/libtranscribe")
    assert not events


def test_model_freed_if_session_creation_fails(monkeypatch) -> None:
    lib, events = native_library(session_status=1)
    monkeypatch.setattr(worker.ct, "CDLL", lambda path: lib)
    with pytest.raises(RuntimeError, match="NATIVE_STATUS"):
        worker.NativeNano("/verified/nano.gguf", "/verified/libtranscribe")
    assert events[-1] == ("free_model", 100)
    assert not any(event[0] == "free_session" for event in events)


def test_native_run_failure_is_reported_without_reading_stale_text(monkeypatch) -> None:
    lib, events = native_library(run_status=1)
    lib.transcribe_full_text = Function(lambda p: pytest.fail("read stale text after failure"))
    monkeypatch.setattr(worker.ct, "CDLL", lambda path: lib)
    model = worker.NativeNano("/verified/nano.gguf", "/verified/libtranscribe")
    with pytest.raises(RuntimeError, match="NATIVE_STATUS"):
        model.transcribe(array.array("f", [0.5]))
    model.close()
    assert events[-2:] == [("free_session", 200), ("free_model", 100)]


def test_native_input_guards_prevent_unsafe_buffers_and_silence_inference(monkeypatch) -> None:
    lib, events = native_library()
    monkeypatch.setattr(worker.ct, "CDLL", lambda path: lib)
    model = worker.NativeNano("/verified/nano.gguf", "/verified/libtranscribe")
    assert model.transcribe(array.array("f")) == ""
    assert model.transcribe(array.array("f", [0.0] * 16000)) == ""
    for samples in (
        array.array("d", [1.0]),
        array.array("f", [float("nan")]),
        array.array("f", [0.0]) * (worker.MAX_SAMPLES + 1),
    ):
        with pytest.raises(ValueError, match="invalid audio"):
            model.transcribe(samples)
    assert not any(event[0] == "run" for event in events)
    model.close()


@pytest.mark.parametrize("language", sorted(worker.LANGUAGES))
def test_explicit_language_survives_native_parameter_lifetime(monkeypatch, language):
    import gc

    from talkies import nano

    assert worker.LANGUAGES == nano.LANGUAGES | nano.NATIVE_BETA_LANGUAGES
    lib, events = native_library()
    monkeypatch.setattr(worker.ct, "CDLL", lambda path: lib)
    model = worker.NativeNano("/verified/nano.gguf", "/verified/libtranscribe", language=language)
    gc.collect()
    assert model.transcribe(array.array("f", [0.25])) == "Native speech."
    assert ("run", 1, 0.25, language.encode(), 0) in events
    model.close()
    assert events[-2:] == [("free_session", 200), ("free_model", 100)]


@pytest.mark.parametrize("language", ["auto", "", "ru", "uk", "sv", "cs", "en-GB", "DE"])
def test_unknown_or_unresolved_language_rejected_before_loading(monkeypatch, language):
    monkeypatch.setattr(worker.ct, "CDLL", lambda _path: pytest.fail("loaded native code"))
    with pytest.raises(ValueError, match="unsupported native speech language"):
        worker.NativeNano("/verified/nano.gguf", "/verified/libtranscribe", language=language)
