"""A terminal-only, one-file English comparison. No History or daemon transcription route."""

from __future__ import annotations

import argparse
import io
import json
import os
import sqlite3
import stat
import sys
import tempfile
import wave
from pathlib import Path

from . import assemblyai, benchmark, outbound
from .config import state_dir, user_dirs
from .wall import ReadOnlyStore

_KEY = "ASSEMBLYAI_API_KEY"
_MAX_SECONDS = 120


def add_command(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser(
        "compare-cloud",
        allow_abbrev=False,  # no abbreviation of the consent flag
        help="score one external test WAV locally, optionally against AssemblyAI",
        description="Compare one English test clip with its reference. By default nothing leaves. "
        "Use only audio you have permission to send. Cloud processing can incur fees and "
        "the provider may retain data. Never send anything blocks all uploads.",
    )
    parser.add_argument(
        "audio", type=Path, help="external mono or stereo PCM16 WAV, up to 120 seconds"
    )
    parser.add_argument("--reference", type=Path, required=True, help="UTF-8 text, kept here")
    parser.add_argument("--local-model", default="auto", help="installed Talkies speech model")
    parser.add_argument("--cloud-model", choices=assemblyai.MODELS, default=assemblyai.ASYNC)
    parser.add_argument(
        "--send-to-assemblyai",
        action="store_true",
        help="send this one WAV to AssemblyAI EU using ASSEMBLYAI_API_KEY (billable)",
    )
    parser.add_argument("--show-text", action="store_true", help="include transcripts in the JSON")


def _external(path: Path) -> None:
    # Also exclude imported recordings outside the active data folder, including aliases.
    if any(path.is_relative_to(root.resolve()) for root in user_dirs()):
        raise ValueError("Choose a separate test WAV outside Talkies folders")
    database = state_dir() / "history.sqlite3"
    try:
        database.stat()
    except FileNotFoundError:
        if not database.is_symlink():
            return
        raise ValueError("Cannot check History") from None
    for name in ReadOnlyStore(database).files_in_use():
        other = Path(name)
        try:
            if path.samefile(other):
                raise ValueError("Choose a separate test WAV that is not in History")
        except FileNotFoundError:
            continue


def _clip(source: Path) -> tuple[bytes, float]:
    if source.is_symlink() or source.suffix.lower() != ".wav":
        raise ValueError("Choose a WAV file directly")
    path = source.resolve(strict=True)
    _external(path)
    # Snapshot once. Both engines see the very same samples with metadata and trailing
    # chunks removed. Never reopen the input to upload it after local recognition.
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 24 * 1024**2:
            raise ValueError("Choose a regular test WAV under 24 MB without hard links")
        with wave.open(f, "rb") as audio:
            channels, rate = audio.getnchannels(), audio.getframerate()
            if channels not in {1, 2} or audio.getsampwidth() != 2 or not 8000 <= rate <= 48000:
                raise ValueError("Use mono or stereo 16-bit PCM WAV audio at 8–48 kHz")
            frames = audio.getnframes()
            if not 0.08 <= frames / rate <= _MAX_SECONDS:
                raise ValueError("Choose between 80 ms and 120 seconds of speech")
            samples = audio.readframes(frames)
            if len(samples) != frames * channels * 2:
                raise ValueError("Incomplete test WAV")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as clean:
        clean.setparams((channels, 2, rate, 0, "NONE", ""))
        clean.writeframes(samples)
    return buf.getvalue(), frames / rate


def _score(model: str, text: str, ref: str, show: bool) -> dict:
    if len(text) > 32000 or len(text.split()) > 2048:
        raise ValueError("Transcript too long to score")
    return {
        "model": model,
        "wer": benchmark.word_error_rate(ref, text),
        "raw_wer": benchmark.word_error_rate(ref, text, normalize=False),
        **({"text": text} if show else {}),
    }


def _local(wav: bytes, model: str, reference: str, show: bool) -> dict:
    with tempfile.TemporaryDirectory(prefix="talkies-compare-") as folder:
        clip = Path(folder) / "benchmark.wav"
        clip.write_bytes(wav)
        result = benchmark.run_benchmark(
            [benchmark.BenchmarkPair(clip, reference)], [model], benchmark.BenchmarkOptions()
        )["models"][0]
    if result["status"] != "ok":
        raise ValueError("The local model couldn't transcribe this clip. Check it is installed")
    row = _score(
        result["actual_model"],
        result["cases"][0]["hypothesis"],
        reference,
        show,
    )
    return {
        **row,
        "load_seconds": result["load_seconds"],
        "recognition_seconds": result["elapsed_seconds"],
    }


def _cleanup_warning(state: str, remote_id: str) -> None:
    if state in {"delete_failed", "job_unknown", "upload_unknown"}:
        print(
            f"Cloud deletion unconfirmed ({state}). Check the AssemblyAI account"
            + (f" for job {remote_id}" if remote_id else "")
            + ".",
            file=sys.stderr,
        )


def run(args: argparse.Namespace) -> int:
    # Keep the provider key out of local engine processes and their descendants.
    key = os.environ.pop(_KEY, None)
    try:
        if args.send_to_assemblyai:
            outbound.check(assemblyai.TRIP)
            if not key:
                raise ValueError(f"Set {_KEY} for this command to use AssemblyAI")
        wav, seconds = _clip(args.audio)
        if not args.reference.is_file():
            raise ValueError("Choose a regular reference text file")
        with args.reference.open("rb") as handle:
            raw = handle.read(32001)
            if len(raw) > 32000:
                raise ValueError("Reference exceeds 32,000 bytes")
            reference = raw.decode("utf-8-sig").strip()
        if (
            not reference
            or not any(ch.isalnum() for ch in reference)
            or len(reference.split()) > 2048
            or benchmark.error_unit(reference) != "word"
        ):
            raise ValueError("Use a short English reference transcript")
        report = {
            "audio_seconds": seconds,
            "local": _local(wav, args.local_model, reference, args.show_text),
            "cloud": None,
        }
        status = 0
        if args.send_to_assemblyai and key:
            _external(args.audio.resolve(strict=True))  # it could have been imported meanwhile
            result = assemblyai.transcribe(wav, key=key, model=args.cloud_model)
            _cleanup_warning(result.cleanup, result.remote_id)
            if result.cleanup == "delete_failed":
                status = 1
            report["cloud"] = {
                **_score(result.model, result.text, reference, args.show_text),
                "cleanup": result.cleanup,
                "region": "EU",
                "request_and_cleanup_seconds": round(result.seconds, 4),
            }
        print(json.dumps(report, indent=2))
        return status
    except assemblyai.Error as exc:
        _cleanup_warning(exc.cleanup, exc.remote_id)
        problem = str(exc)
    except outbound.Blocked as exc:
        problem = str(exc)
    except (sqlite3.Error, OSError, EOFError, wave.Error, UnicodeError):
        problem = "Could not verify the WAV, reference text or local History"
    except (ValueError, RuntimeError) as exc:
        problem = str(exc)
    finally:
        if key is not None:
            os.environ[_KEY] = key
    print(f"talkies: {problem}", file=sys.stderr)
    return 1
