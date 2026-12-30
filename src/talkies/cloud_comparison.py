"""Explicit transcription or comparison of one external WAV. Never invoked by dictation."""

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

from . import assemblyai, benchmark, outbound, speech_api
from .config import state_dir, user_dirs
from .wall import ReadOnlyStore

_KEYS = {
    "assemblyai": "ASSEMBLYAI_API_KEY",
    "cloudflare": "CLOUDFLARE_API_TOKEN",
    "groq": "GROQ_API_KEY",
}
_ACCOUNT = "CLOUDFLARE_ACCOUNT_ID"
_MODELS = {
    "assemblyai": (assemblyai.ASYNC, assemblyai.SYNC),
    "cloudflare": (speech_api.WHISPER, speech_api.TURBO),
    "groq": (speech_api.GROQ,),
}
_MAX_SECONDS = 120


def add_command(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser(
        "compare-cloud",
        allow_abbrev=False,  # no abbreviation of the consent flag
        help="score one test WAV locally, optionally against one speech API",
        description="Compare one English test clip with its reference. By default nothing leaves. "
        "Use only audio you have permission to send. Cloud processing can incur fees and "
        "the provider may retain data. Never send anything blocks all uploads.",
    )
    _audio_and_provider(parser, required=False)
    parser.add_argument("--reference", type=Path, required=True, help="UTF-8 text, kept here")
    parser.add_argument("--local-model", default="auto", help="installed Talkies speech model")
    parser.add_argument("--show-text", action="store_true", help="include transcripts in the JSON")

    send = commands.add_parser(
        "transcribe-cloud",
        allow_abbrev=False,
        help="send one external WAV to a selected provider and print the transcript",
        description="Use only audio you have permission to send. The provider can charge you "
        "and may retain data. Never send anything blocks uploads. For local files use "
        "talkies transcribe instead.",
    )
    _audio_and_provider(send, required=True)
    send.add_argument(
        "--format",
        choices=("txt", "json", "vtt"),
        default="txt",
        help="output to stdout (VTT when provided by Cloudflare)",
    )


def _audio_and_provider(parser: argparse.ArgumentParser, *, required: bool) -> None:
    parser.add_argument(
        "audio", type=Path, help="external mono or stereo PCM16 WAV, up to 120 seconds"
    )
    parser.add_argument(
        "--cloud-model",
        choices=(*assemblyai.MODELS, *speech_api.MODELS),
        help="optional model for the selected provider, never authorizes an upload",
    )
    consent = parser.add_mutually_exclusive_group(required=required)
    for name, label in (
        ("assemblyai", "AssemblyAI EU (English)"),
        ("cloudflare", "Cloudflare Workers AI"),
        ("groq", "Groq"),
    ):
        keys = _KEYS[name] + (" and " + _ACCOUNT if name == "cloudflare" else "")
        consent.add_argument(
            f"--send-to-{name}",
            action="store_const",
            dest="provider",
            const=name,
            help=f"send this one WAV to {label} with {keys} (may incur charges)",
        )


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


def _clip(source: Path) -> tuple[bytes, float, os.stat_result]:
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
    return buf.getvalue(), frames / rate, info


def _recheck(source: Path, snapshot: os.stat_result) -> None:
    # A long local comparison may outlive an edit, replacement or import into History.
    _external(source.resolve(strict=True))
    now = source.lstat()
    if (
        not os.path.samestat(snapshot, now)
        or now.st_nlink != 1
        or now.st_size != snapshot.st_size
        or now.st_mtime_ns != snapshot.st_mtime_ns
        or now.st_ctime_ns != snapshot.st_ctime_ns
    ):
        raise ValueError("The recording changed. Choose it again before sending")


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


def _reference(path: Path) -> str:
    if not path.is_file():
        raise ValueError("Choose a regular reference text file")
    with path.open("rb") as handle:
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
    return reference


def _selection(args: argparse.Namespace, credentials: dict[str, str]) -> str:
    if not args.provider:
        return ""
    choices = _MODELS[args.provider]
    model = args.cloud_model or choices[0]
    if model not in choices:
        raise ValueError("The selected model belongs to a different provider")
    if getattr(args, "format", None) == "vtt" and args.provider != "cloudflare":
        raise ValueError("Only Cloudflare offers VTT in this command")
    outbound.check(assemblyai.TRIP if args.provider == "assemblyai" else speech_api.trip(model))
    for name in [_KEYS[args.provider]] + ([_ACCOUNT] if args.provider == "cloudflare" else []):
        if not credentials.get(name, "").strip():
            raise ValueError(f"Set {name} for this command")
    return model


def _send(
    provider: str, model: str, credentials: dict[str, str], wav: bytes
) -> assemblyai.Result | speech_api.Result:
    key = credentials[_KEYS[provider]]
    if provider == "assemblyai":
        result = assemblyai.transcribe(wav, key=key, model=model)
        _cleanup_warning(result.cleanup, result.remote_id)
        return result
    account = credentials[_ACCOUNT] if provider == "cloudflare" else ""
    return speech_api.transcribe(wav, key=key, model=model, account_id=account)


def _output(text: str) -> None:
    # Never render terminal escapes or other control sequences from a remote service.
    clean = "".join(c for c in text if c in "\n\t" or (ord(c) >= 32 and not 127 <= ord(c) < 160))
    print(clean.rstrip("\n"))


def run(args: argparse.Namespace) -> int:
    # Do not pass provider credentials to local recognition workers or their descendants.
    credentials = {k: os.environ.pop(k) for k in (*_KEYS.values(), _ACCOUNT) if k in os.environ}
    try:
        model = _selection(args, credentials)
        wav, seconds, snapshot = _clip(args.audio)
        compare = args.command == "compare-cloud"
        report: dict[str, object] = {"audio_seconds": seconds}
        if compare:
            reference = _reference(args.reference)
            report["local"] = _local(wav, args.local_model, reference, args.show_text)
            report["cloud"] = None
            if not model:
                print(json.dumps(report, indent=2))
                return 0
        elif not model:
            raise ValueError("Choose one provider to send this recording to")

        _recheck(args.audio, snapshot)
        result = _send(args.provider, model, credentials, wav)
        info: dict[str, object] = {
            "provider": args.provider,
            "model": result.model,
            "request_and_cleanup_seconds": round(result.seconds, 4),
        }
        status = 0
        if isinstance(result, assemblyai.Result):
            info.update(cleanup=result.cleanup, region="EU")
            if result.cleanup == "delete_failed":
                status = 1
        if compare:
            report["cloud"] = {
                **info,
                **_score(result.model, result.text, reference, args.show_text),
            }
            print(json.dumps(report, indent=2))
        elif args.format == "json":
            print(json.dumps({**report, **info, "text": result.text}, indent=2))
        elif args.format == "vtt":
            if isinstance(result, assemblyai.Result) or not result.vtt:
                raise ValueError("Cloudflare returned no subtitles for this recording")
            vtt = result.vtt.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
            if not vtt.startswith(("WEBVTT\n", "WEBVTT ", "WEBVTT\t")):
                raise ValueError("Cloudflare returned an invalid VTT header")
            _output(vtt)
        else:
            _output(result.text)
        return status
    except assemblyai.Error as exc:
        _cleanup_warning(exc.cleanup, exc.remote_id)
        problem = str(exc)
    except speech_api.Error as exc:
        hints = {
            "invalid_account_id": "Use the 32-character Cloudflare account ID, not a zone ID.",
            "invalid_key": "Check the API key for spaces or line breaks.",
            "http_401": "Check your API credentials.",
            "http_403": "Check that the key has permission to run this model.",
            "http_429": "Check your provider’s quota and rate limits.",
        }
        problem = f"{exc} {hints.get(exc.code, '')}".rstrip()
    except outbound.Blocked as exc:
        problem = str(exc)
    except (sqlite3.Error, OSError, EOFError, wave.Error, UnicodeError):
        problem = "Could not verify the WAV, reference text or local History"
    except (ValueError, RuntimeError) as exc:
        problem = str(exc)
    finally:
        os.environ.update(credentials)
    print(f"talkies: {problem}", file=sys.stderr)
    return 1
