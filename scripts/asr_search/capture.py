"""Record a private study through Talkies' microphone and recorder selection.

Run in an interactive terminal. Enter starts/stops a take and a separate answer
accepts it. Neither importing the module nor --help opens a microphone. Default
input selection is recorded as unresolved when the capture API cannot name it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import tempfile
import uuid
import wave
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "src"))
from talkies import audio  # noqa: E402
from talkies.config import AudioConfig, load_config  # noqa: E402


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, data: object) -> None:
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as handle:
        json.dump(data, handle, sort_keys=True, indent=2, allow_nan=False)
        temporary = Path(handle.name)
    os.replace(temporary, path)


def timestamp() -> str:
    return datetime.now(UTC).isoformat()


def load_script(path: Path | None) -> list[dict] | None:
    if path is None:
        return None
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    ids = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Script rows must be JSON objects")
        key, text, terms = row.get("id"), row.get("text"), row.get("terms", [])
        if not isinstance(key, str) or not key or key in ids:
            raise ValueError("Script IDs must be unique nonempty strings")
        if not isinstance(text, str) or (not text.strip() and row.get("slice") != "silence"):
            raise ValueError("Each speech line needs text; silent lines need slice=silence")
        if not isinstance(terms, list) or any(not isinstance(t, str) or not t for t in terms):
            raise ValueError("Script terms must be a list of nonempty strings")
        ids.add(key)
    if not rows:
        raise ValueError("Script is empty")
    return rows


def resolve_microphone(config: AudioConfig, devices: list[dict]) -> tuple[AudioConfig, dict]:
    requested = config.microphone or audio.DEFAULT_MICROPHONE
    selected = next((d for d in devices if d["value"] == requested), None)
    reason = "explicit microphone selection"
    if requested == audio.AUTOMATIC_MICROPHONE:
        selected, reason = audio.automatic_microphone(devices)
        if selected is None and devices:
            raise audio.AudioError("No microphone qualifies for Automatic; select one by name")
        resolved = selected["value"] if selected else audio.DEFAULT_MICROPHONE
    else:
        resolved = requested
    return replace(config, microphone=resolved), {
        "requested": requested,
        "resolved": resolved,
        "device": selected,
        "identity_known": selected is not None,
        "reason": reason,
        "listed_devices": devices,
    }


def levels(path: Path) -> dict:
    with wave.open(str(path), "rb") as wav:
        channels, width, rate, count = (
            wav.getnchannels(),
            wav.getsampwidth(),
            wav.getframerate(),
            wav.getnframes(),
        )
        if width != 2 or channels < 1 or count == 0:
            raise ValueError("Expected a nonempty PCM16 recording")
        pcm = np.frombuffer(wav.readframes(count), dtype="<i2")
    if len(pcm) != count * channels:
        raise ValueError("Incomplete recorded frames")
    values = pcm.reshape(-1, channels).astype(np.float64) / 32768
    # Dictation is normally mono. Preserve the observed format and measure channel 0.
    x = values[:, 0]
    frame = max(1, round(rate * 0.02))
    starts = np.arange(0, len(x), frame)
    sizes = np.minimum(frame, len(x) - starts)
    rms_frames = np.sqrt(np.add.reduceat(x * x, starts) / sizes)

    def db(value):
        return round(20 * math.log10(value), 4) if value else None

    return {
        "sample_rate": rate,
        "channels": channels,
        "sample_width": width,
        "frames": count,
        "duration": count / rate,
        "measured_channel": 0,
        "peak_dbfs": db(float(abs(x).max())),
        "rms_dbfs": db(float(np.sqrt(np.mean(x * x)))),
        "frame_rms_p10_dbfs": db(float(np.percentile(rms_frames, 10))),
        "frame_rms_p90_dbfs": db(float(np.percentile(rms_frames, 90))),
        "full_scale_samples": int(np.count_nonzero((pcm == -32768) | (pcm == 32767))),
        "silence": not bool(np.any(pcm)),
    }


def prepare_output(output: Path) -> Path:
    output = output.expanduser().resolve()
    if output == REPO or REPO in output.parents:
        raise ValueError("Recordings must be stored outside the Talkies checkout")
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    output.chmod(0o700)
    return output


def capture_session(
    output, config, script=None, script_sha256=None, ask=input, say=print, *, resume=False
):
    """Interactive loop. Dependencies can be replaced in tests without capture hardware."""
    os.umask(0o077)
    output = Path(output).resolve() if resume else prepare_output(Path(output))
    session_id = "capture-" + uuid.uuid4().hex
    source_hashes = {
        name: digest(path)
        for name, path in {
            "capture_cli.py": Path(__file__),
            "audio.py": REPO / "src/talkies/audio.py",
            "capture.py": REPO / "src/talkies/capture.py",
            "config.py": REPO / "src/talkies/config.py",
        }.items()
    }
    session = {
        "schema": 1,
        "id": session_id,
        "started_at": timestamp(),
        "script_sha256": script_sha256,
        "audio_config": asdict(config),
        "source_sha256": source_hashes,
    }
    cases = []
    if resume:
        if not script or not script_sha256 or REPO in output.parents or output == REPO:
            raise ValueError("Only private, scripted sessions can resume")
        session = json.loads((output / "session.json").read_text())
        if (
            session.get("complete")
            or session["script_sha256"] != script_sha256
            or session["source_sha256"] != source_hashes
            or session["audio_config"] != asdict(config)
        ):
            raise ValueError("Session already complete or settings changed")
        session_id = session["id"]
        if (output / "cases.jsonl").exists():
            cases = [json.loads(line) for line in (output / "cases.jsonl").read_text().splitlines()]
        if [row["id"] for row in cases] != [row["id"] for row in script[: len(cases)]]:
            raise ValueError("Prompt order changed")
        say(f"Resuming after {len(cases)} accepted takes.")
    else:
        write_json(output / "session.json", session)
    index = len(cases)
    while script is None or index < len(script):
        prompt = script[index] if script is not None else None
        if prompt is not None:
            say(f"Line {index + 1} of {len(script)}")
            say(
                prompt["text"]
                if prompt.get("slice") != "silence"
                else "Remain silent for about five seconds, then stop."
            )
        devices = audio.input_devices()
        effective, microphone = resolve_microphone(config, devices)
        kind = audio.recorder_kind(effective)
        recorder = audio.make_recorder(effective)
        say(f"Using microphone {microphone['resolved']} with recorder {kind}.")
        if not microphone["identity_known"]:
            say("The recording API cannot identify the physical device behind this selection.")
        try:
            command = ask("Press Enter to start, or q to finish. ").strip().lower()
        except (KeyboardInterrupt, EOFError):
            break
        if command == "q":
            break
        if command:
            continue
        take_id = "take-" + uuid.uuid4().hex
        folder = output / take_id
        folder.mkdir(mode=0o700)
        path = folder / "audio.wav"
        began = timestamp()
        recorder.start(path, include_system_audio=False)
        stopped = False
        try:
            ask("Recording. Press Enter to stop. ")
            stopped = True
        except (KeyboardInterrupt, EOFError):
            pass
        finally:
            recorder.stop()
        path.chmod(0o600)
        measured = levels(path)
        meta = {
            "schema": 1,
            "id": take_id,
            "session": session_id,
            "started_at": began,
            "ended_at": timestamp(),
            "sha256": digest(path),
            "microphone": microphone,
            "audio_config": asdict(effective),
            "recorder": kind,
            "recorder_class": type(recorder).__name__,
            "endings": recorder.endings,
            "levels": measured,
            "script_sha256": script_sha256,
            "prompted_id": prompt["id"] if prompt else None,
            "status": "recorded" if stopped else "interrupted",
        }
        write_json(folder / "capture.json", meta)
        if not stopped:
            break
        say(
            f"Saved {measured['duration']:.1f} seconds. Peak {measured['peak_dbfs']} dBFS, "
            f"RMS {measured['rms_dbfs']} dBFS."
        )
        question = (
            "Did you say the displayed line exactly? Type yes to accept, or Enter to retry. "
            if prompt
            else "Type yes to keep this take, or Enter to record another. "
        )
        if prompt and prompt.get("slice") == "silence":
            question = "Did you record room tone only? Type yes to accept, or Enter to retry. "
        if prompt and prompt.get("slice") != "silence" and measured["silence"]:
            say("No signal was recorded. Check the microphone and retry.")
            meta["status"] = "no_signal"
            write_json(folder / "capture.json", meta)
            continue
        try:
            accepted = ask(question).strip().lower() == "yes"
        except (KeyboardInterrupt, EOFError):
            break
        meta["status"] = "accepted" if accepted else "rejected"
        meta["prompt_confirmed"] = accepted if prompt else None
        write_json(folder / "capture.json", meta)
        if not accepted:
            continue
        cases.append(
            {
                "id": prompt["id"] if prompt else take_id,
                "take_id": take_id,
                "session": session_id,
                "audio": str(path),
                "sha256": meta["sha256"],
                "duration": measured["duration"],
                "sample_rate": measured["sample_rate"],
                "channels": measured["channels"],
                "slice": "silence"
                if prompt and prompt.get("slice") == "silence"
                else "owner-fresh",
                "label": "owner-scripted" if prompt else "owner-unreviewed",
                "reference": prompt["text"] if prompt else None,
                "target_terms": prompt.get("terms", []) if prompt else [],
                "capture_manifest_sha256": digest(folder / "capture.json"),
            }
        )
        with tempfile.NamedTemporaryFile("w", dir=output, delete=False) as handle:
            handle.writelines(json.dumps(row, sort_keys=True) + "\n" for row in cases)
            temporary = Path(handle.name)
        os.replace(temporary, output / "cases.jsonl")
        index += 1
    session.update(
        ended_at=timestamp(),
        accepted=len(cases),
        complete=script is not None and index == len(script),
    )
    write_json(output / "session.json", session)
    return cases


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="New private session directory")
    parser.add_argument("--script", type=Path, help="JSONL with id, text, terms and optional slice")
    parser.add_argument("--config", type=Path, help="Read this Talkies config without changing it")
    parser.add_argument(
        "--microphone", help="Use this named device, auto or default for this study"
    )
    args = parser.parse_args(argv)
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        parser.error("Capture requires an interactive terminal")
    script = load_script(args.script)
    config = load_config(args.config).audio
    if args.microphone:
        config = replace(config, microphone=args.microphone)
    if script:
        script = [dict(row, slice=row.get("slice", "owner-fresh")) for row in script]
    capture_session(
        args.output,
        config,
        script,
        digest(args.script) if args.script else None,
    )


if __name__ == "__main__":
    main()
