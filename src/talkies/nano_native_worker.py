"""Cohere Nano GGUF in an isolated transcribe.cpp 0.6.0 process.

Requests use nano_worker.py's JSON-line and little-endian float32 protocol. The
parent verifies runtime and model files, and sends at most 25 seconds at a time.
Only the standard library is needed by this worker.
"""

from __future__ import annotations

import argparse
import array
import ctypes as ct
import json
import math
import os
import sys
from pathlib import Path
from typing import Any, BinaryIO, TextIO

VERSION = "0.6.0"
SAMPLE_RATE = 16000
MAX_SAMPLES = 30 * SAMPLE_RATE
MAX_HEADER_BYTES = 16384
LANGUAGES = frozenset({"en", "de", "fr", "es", "it", "pt", "nl", "pl"})


class BackendParams(ct.Structure):
    _fields_ = [
        ("struct_size", ct.c_uint64),
        ("artifact_dir", ct.c_char_p),
        ("allowed_backends", ct.c_uint32),
    ]


class LoadParams(ct.Structure):
    _fields_ = [
        ("struct_size", ct.c_uint64),
        ("backend", ct.c_int),
        ("device", ct.c_void_p),
        ("no_mmap", ct.c_bool),
        ("metadata_only", ct.c_bool),
    ]


class SessionParams(ct.Structure):
    _fields_ = [
        ("struct_size", ct.c_uint64),
        ("n_threads", ct.c_int),
        ("kv_type", ct.c_int),
        ("n_ctx", ct.c_int32),
    ]


class RunParams(ct.Structure):
    _fields_ = [
        ("struct_size", ct.c_uint64),
        ("task", ct.c_int),
        ("timestamps", ct.c_int),
        ("pnc", ct.c_int),
        ("itn", ct.c_int),
        ("diarize", ct.c_int),
        ("language", ct.c_char_p),
        ("target_language", ct.c_char_p),
        ("keep_special_tags", ct.c_bool),
        ("family", ct.c_void_p),
        ("spec_k_drafts", ct.c_int32),
        ("vocabulary", ct.POINTER(ct.c_char_p)),
        ("n_vocabulary", ct.c_int32),
        ("prompt", ct.c_char_p),
        ("prefix", ct.c_char_p),
        ("transcript_style", ct.c_int),
    ]


class NativeNano:
    def __init__(self, model: str, library: str, *, language: str = "en") -> None:
        if language not in LANGUAGES:
            raise ValueError("unsupported native speech language")
        # The C API borrows this buffer throughout the session.
        self._language = language.encode("ascii")
        self.model = ct.c_void_p()
        self.session = ct.c_void_p()
        self.lib = ct.CDLL(library)

        def bind(name: str, result: Any, *args: Any) -> Any:
            fn = getattr(self.lib, "transcribe_" + name)
            fn.restype, fn.argtypes = result, args
            return fn

        self._free_model = bind("model_free", None, ct.c_void_p)
        self._free_session = bind("session_free", None, ct.c_void_p)
        self._status = bind("status_string", ct.c_char_p, ct.c_int)
        version = bind("version", ct.c_char_p)()
        if version != VERSION.encode():
            raise RuntimeError("unsupported native runtime version")
        size = bind("abi_struct_size", ct.c_size_t, ct.c_int)
        align = bind("abi_struct_align", ct.c_size_t, ct.c_int)
        for index, structure in (
            (0, LoadParams),
            (1, SessionParams),
            (2, RunParams),
            (15, BackendParams),
        ):
            if size(index) != ct.sizeof(structure) or align(index) != ct.alignment(structure):
                raise RuntimeError("incompatible native runtime ABI")

        # Suppress native diagnostics too, so transcript content never enters stderr logs.
        bind("log_set", None, ct.c_void_p, ct.c_void_p)(None, None)
        self._run = bind(
            "run", ct.c_int, ct.c_void_p, ct.POINTER(ct.c_float), ct.c_int, ct.POINTER(RunParams)
        )
        self._text = bind("full_text", ct.c_char_p, ct.c_void_p)
        metal = sys.platform == "darwin"
        backend_params = BackendParams()
        bind("backend_init_params_init", None, ct.POINTER(BackendParams))(ct.byref(backend_params))
        # Linux archives include Vulkan. CPU-only initialization avoids opening a GPU driver.
        backend_params.allowed_backends = 0x3 if metal else 0x1
        self._check(
            bind("init_backends_ex", ct.c_int, ct.POINTER(BackendParams))(ct.byref(backend_params))
        )
        load = LoadParams()
        bind("model_load_params_init", None, ct.POINTER(LoadParams))(ct.byref(load))
        load.backend = 2 if metal else 1
        try:
            self._check(
                bind(
                    "model_load_file",
                    ct.c_int,
                    ct.c_char_p,
                    ct.POINTER(LoadParams),
                    ct.POINTER(ct.c_void_p),
                )(os.fsencode(model), ct.byref(load), ct.byref(self.model))
            )
            session = SessionParams()
            bind("session_params_init", None, ct.POINTER(SessionParams))(ct.byref(session))
            session.n_threads = min(4, os.cpu_count() or 1)
            self._check(
                bind(
                    "session_init",
                    ct.c_int,
                    ct.c_void_p,
                    ct.POINTER(SessionParams),
                    ct.POINTER(ct.c_void_p),
                )(self.model, ct.byref(session), ct.byref(self.session))
            )
            self.params = RunParams()
            bind("run_params_init", None, ct.POINTER(RunParams))(ct.byref(self.params))
            self.params.language = self._language
            self.params.timestamps = 0  # Dictation uses the parent recording's segment times.
            self.backend = bind("model_backend", ct.c_char_p, ct.c_void_p)(self.model).decode()
            self.device = "gpu" if metal else "cpu"
        except BaseException:
            self.close()
            raise

    def _check(self, status: int) -> None:
        if status:
            # The status string is a fixed runtime label, without audio or transcript content.
            label = self._status(status)
            raise RuntimeError(label.decode() if label else "native inference failed")

    def transcribe(self, samples: array.array) -> str:
        if (
            samples.typecode != "f"
            or samples.itemsize != 4
            or len(samples) > MAX_SAMPLES
            or any(not math.isfinite(x) for x in samples)
        ):
            raise ValueError("invalid audio samples")
        if not samples or not any(samples):
            return ""
        pointer = ct.cast(samples.buffer_info()[0], ct.POINTER(ct.c_float))
        self._check(self._run(self.session, pointer, len(samples), ct.byref(self.params)))
        return (self._text(self.session) or b"").decode("utf-8").strip()

    def close(self) -> None:
        if self.session:
            self._free_session(self.session)
            self.session = ct.c_void_p()
        if self.model:
            self._free_model(self.model)
            self.model = ct.c_void_p()


def reply(stream: TextIO, message: dict[str, Any]) -> None:
    stream.write(json.dumps(message, ensure_ascii=False) + "\n")
    stream.flush()


def read_exactly(stream: BinaryIO, size: int) -> bytes:
    chunks = []
    while size:
        data = stream.read(size)
        if not data:
            raise EOFError("incomplete audio request")
        chunks.append(data)
        size -= len(data)
    return b"".join(chunks)


def serve(model: Any, requests: BinaryIO, replies: TextIO) -> None:
    while line := requests.readline(MAX_HEADER_BYTES + 1):
        try:
            if len(line) > MAX_HEADER_BYTES or not line.endswith(b"\n"):
                raise ValueError("invalid request")
            request = json.loads(line)
            if not isinstance(request, dict):
                raise ValueError("invalid request")
            if request.get("op") == "quit":
                return
            count = request.get("samples")
            if request.get("op") != "transcribe" or type(count) is not int:
                raise ValueError("invalid request")
            if not 0 <= count <= MAX_SAMPLES:
                raise ValueError("invalid request")
            data = read_exactly(requests, count * 4)
        except (ValueError, EOFError):
            reply(replies, {"error": "invalid or incomplete audio request"})
            return  # An invalid frame cannot be skipped without losing the next header.
        try:
            samples = array.array("f")
            samples.frombytes(data)
            if sys.byteorder != "little":
                samples.byteswap()
            if any(not math.isfinite(x) for x in samples):
                raise ValueError("invalid audio samples")
            text = model.transcribe(samples) if any(samples) else ""
            reply(replies, {"text": text})
        except Exception:  # noqa: BLE001 - keep audio and private exception details out of logs
            reply(replies, {"error": "native speech recognition failed"})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    parser.add_argument("--library", required=True)
    parser.add_argument("--language", choices=sorted(LANGUAGES), default="en")
    args = parser.parse_args(argv)
    replies = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    # -I removes the script directory. Import only this installed package's trusted root.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from talkies.nano_worker import stay_here

    stay_here()
    model = None
    try:
        model = NativeNano(args.model, args.library, language=args.language)
        reply(
            replies,
            {
                "ready": True,
                "device": model.device,
                "backend": model.backend,
                "runtime_version": VERSION,
                "fast": False,
            },
        )
        serve(model, sys.stdin.buffer, replies)
        return 0
    except Exception:  # noqa: BLE001 - model paths or private data never enter a startup error
        reply(replies, {"ready": False, "error": "native speech runtime could not start"})
        return 1
    finally:
        if model is not None:
            model.close()
        replies.close()


if __name__ == "__main__":
    raise SystemExit(main())
