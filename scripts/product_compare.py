#!/usr/bin/env python3
"""Reproduce scripted product comparisons without downloading models or sending audio."""

from __future__ import annotations

import argparse
import array
import hashlib
import json
import os
import platform
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import wave
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

RATE = 16000
SPEC = Path(__file__).with_name("product_compare_fixtures.json")
UNITS = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
]
TENS = ["zero", "ten", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]


def fixture_spec() -> dict:
    return json.loads(SPEC.read_text(encoding="utf-8"))


def digest(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def cardinal(value: int) -> list[str]:
    if value < 20:
        return [UNITS[value]]
    if value < 100:
        return [TENS[value // 10]] + (cardinal(value % 10) if value % 10 else [])
    if value < 1000:
        return [UNITS[value // 100], "hundred"] + (cardinal(value % 100) if value % 100 else [])
    for limit, name in (
        (10**12, "trillion"),
        (10**9, "billion"),
        (10**6, "million"),
        (1000, "thousand"),
    ):
        if value >= limit:
            return (
                cardinal(value // limit)
                + [name]
                + (cardinal(value % limit) if value % limit else [])
            )
    raise ValueError(value)


def words(text: str) -> list[str]:
    """English diagnostic WER, with number formatting normalized and currencies retained."""
    text = unicodedata.normalize("NFKC", text).casefold().replace("’", "'")
    text = re.sub(r"(?<=\d),(?=\d)", "", text)
    for symbol, unit in (("$", "dollars"), ("€", "euros"), ("£", "pounds")):
        text = re.sub(re.escape(symbol) + r"\s*(\d+(?:\.\d+)?)", rf"\1 {unit}", text)

    def expand(match: re.Match) -> str:
        whole, dot, fraction = match.group().partition(".")
        value = cardinal(int(whole)) if len(whole) <= 12 else [UNITS[int(c)] for c in whole]
        if dot:
            value += ["point", *(UNITS[int(c)] for c in fraction)]
        return " ".join(value)

    text = re.sub(r"(?<!\w)\d+(?:\.\d+)?(?!\w)", expand, text)
    return [token.replace("'", "") for token in re.findall(r"[^\W_]+(?:'[^\W_]+)*", text)]


def errors(reference: list[str], hypothesis: list[str]) -> int:
    previous = list(range(len(hypothesis) + 1))
    for i, token in enumerate(reference, 1):
        current = [i]
        for j, candidate in enumerate(hypothesis, 1):
            current.append(
                min(current[-1] + 1, previous[j] + 1, previous[j - 1] + (token != candidate))
            )
        previous = current
    return previous[-1]


def check_fact(fact: dict, text: str) -> bool:
    """Check the declared phrase or exact field, without estimating semantic correctness."""
    if fact["kind"] == "phrase":
        actual = " " + " ".join(words(text)) + " "
        return any(" " + " ".join(words(value)) + " " in actual for value in fact["any"])
    if fact["kind"] == "literal":
        return any(
            re.search(r"(?<![\w./@+=-])" + re.escape(value) + r"(?![\w/@+=-]|\.[\w])", text)
            for value in fact["any"]
        )
    raise ValueError("unknown fact kind")


def pcm(path: Path) -> list[int]:
    with wave.open(str(path), "rb") as sound:
        if (sound.getnchannels(), sound.getsampwidth(), sound.getframerate()) != (1, 2, RATE):
            raise ValueError("expected mono 16 kHz signed 16-bit PCM")
        samples = array.array("h", sound.readframes(sound.getnframes()))
    if sys.byteorder != "little":
        samples.byteswap()
    indices = [i for i, value in enumerate(samples) if abs(value) > 262]
    if not indices:
        raise ValueError("the speech synthesizer returned silence")
    samples = samples[max(0, indices[0] - 400) : indices[-1] + 401]
    peak = max(abs(value) for value in samples)
    return [round(value * 16000 / peak) for value in samples]


def compose(spec: dict, utterances: list[list[int]], *, overlap: bool) -> tuple[list, list]:
    size = RATE * 2 + sum(len(x) + RATE * 9 for x in utterances)
    tracks = [[0] * size, [0] * size]
    at, turns = RATE, []
    for i, (turn, samples) in enumerate(zip(spec["turns"], utterances, strict=True)):
        if overlap and i in spec.get("overlap_before", []):
            at = max(RATE, at - round(1.55 * RATE))
        if overlap and i in spec.get("long_pause_before", []):
            at += RATE * 8
        side = int(turn["speaker"] != "A")
        for j, sample in enumerate(samples, at):
            tracks[side][j] += sample
        turns.append(turn | {"start": at / RATE, "end": (at + len(samples)) / RATE})
        at += len(samples) + round(0.45 * RATE)
    tracks = [track[: at + RATE] for track in tracks]
    if overlap:
        rng = random.Random(2372)
        tracks = [
            [round(sample * (0.72 if side else 1) + rng.gauss(0, 65.536)) for sample in track]
            for side, track in enumerate(tracks)
        ]
    return tracks, turns


def write_wav(path: Path, channels: list[list[int]]) -> None:
    samples = array.array(
        "h", (max(-32768, min(32767, x)) for frame in zip(*channels, strict=True) for x in frame)
    )
    if sys.byteorder != "little":
        samples.byteswap()
    with wave.open(str(path), "wb") as sound:
        sound.setparams((len(channels), 2, RATE, 0, "NONE", "not compressed"))
        sound.writeframes(samples.tobytes())


def prepare(folder: Path, tts: str, voices: list[str]) -> None:
    if not shutil.which("ffmpeg") or not shutil.which("say" if tts == "mac" else "espeak-ng"):
        raise ValueError("preparation needs ffmpeg and say (mac) or espeak-ng (Linux)")
    folder.mkdir(parents=True, exist_ok=False)
    manifest = {
        "schema": 1,
        "spec_sha256": digest(SPEC),
        "generator_sha256": digest(Path(__file__)),
        "platform": platform.platform(),
        "tts": tts,
        "voices": voices,
        "cases": {},
    }
    with tempfile.TemporaryDirectory(prefix="speech-", dir=folder) as scratch:
        for key, spec in fixture_spec().items():
            utterances = []
            for i, turn in enumerate(spec["turns"]):
                source = Path(scratch) / f"{key}-{i}.{'aiff' if tts == 'mac' else 'wav'}"
                voice = voices["ABC".index(turn["speaker"])]
                command = (
                    ["say", "-v", voice, "-r", "166", "-o", str(source), turn["text"]]
                    if tts == "mac"
                    else ["espeak-ng", "-v", voice, "-s", "166", "-w", str(source), turn["text"]]
                )
                subprocess.run(command, check=True, capture_output=True)
                output = source.with_name(source.stem + "-16k.wav")
                subprocess.run(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-i",
                        str(source),
                        "-ar",
                        str(RATE),
                        "-ac",
                        "1",
                        "-c:a",
                        "pcm_s16le",
                        str(output),
                    ],
                    check=True,
                    capture_output=True,
                )
                utterances.append(pcm(output))
            for name, overlap in (
                [("clean", False), ("interrupt", True)] if key == "meeting" else [(key, False)]
            ):
                tracks, turns = compose(spec, utterances, overlap=overlap)
                output = folder / f"{name}.wav"
                write_wav(output, [[sum(frame) for frame in zip(*tracks, strict=True)]])
                write_wav(folder / f"{name}-stereo.wav", tracks)
                reference = " ".join(t["text"] for t in spec["turns"])
                manifest["cases"][name] = {
                    "audio": output.name,
                    "sha256": digest(output),
                    "stereo_audio": f"{name}-stereo.wav",
                    "stereo_sha256": digest(folder / f"{name}-stereo.wav"),
                    "reference": spec.get("written_reference", reference),
                    "spoken_reference": reference,
                    "facts": spec["facts"],
                    "turns": turns,
                }
    write_wav(folder / "silence.wav", [[0] * RATE * 20])
    manifest["cases"]["silence"] = {
        "audio": "silence.wav",
        "sha256": digest(folder / "silence.wav"),
        "reference": "",
        "spoken_reference": "",
        "facts": [],
    }
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def manifest_at(folder: Path) -> dict:
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    if manifest["schema"] != 1:
        raise ValueError("unsupported manifest schema")
    for case in manifest["cases"].values():
        for prefix in ("", "stereo_"):
            if prefix + "audio" not in case:
                continue
            path = (folder / case[prefix + "audio"]).resolve()
            if not path.is_relative_to(folder.resolve()):
                raise ValueError("audio must stay inside the comparison folder")
            if digest(path) != case[prefix + "sha256"]:
                raise ValueError("audio changed since preparation")
    return manifest


def store_result(
    folder: Path,
    case: str,
    product: str,
    version: str,
    workflow: str,
    text: str | None,
    audio_kind: str = "mono",
    **metadata,
) -> Path:
    if not all(value.strip() for value in (product, version, workflow)):
        raise ValueError("product, version and workflow are required")
    manifest = manifest_at(folder)
    if audio_kind not in ("mono", "stereo"):
        raise ValueError("audio kind must be mono or stereo")
    hash_key = "stereo_sha256" if audio_kind == "stereo" else "sha256"
    if hash_key not in manifest["cases"][case]:
        raise ValueError("this case has no stereo recording")
    row = {
        "case": case,
        "product": product,
        "version": version,
        "workflow": workflow,
        "manifest_sha256": digest(folder / "manifest.json"),
        "audio_kind": audio_kind,
        "audio_sha256": manifest["cases"][case][hash_key],
        "status": "ok",
        "text": text,
        "recorded_at": datetime.now(UTC).isoformat(),
        **metadata,
    }
    identity = [case, product, version, workflow, audio_kind, metadata.get("variant", "default")]
    name = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:20]
    target = folder / "results" / f"{name}.json"
    target.parent.mkdir(exist_ok=True)
    with target.open("x", encoding="utf-8") as handle:
        json.dump(row, handle, indent=2)
        handle.write("\n")
    return target


def score(folder: Path) -> dict:
    manifest = manifest_at(folder)
    rows, seen = [], set()
    for path in sorted((folder / "results").glob("*.json")):
        row = json.loads(path.read_text(encoding="utf-8"))
        if row["manifest_sha256"] != digest(folder / "manifest.json"):
            raise ValueError("manifest changed since the result was recorded")
        case = manifest["cases"][row["case"]]
        hash_key = "stereo_sha256" if row.get("audio_kind") == "stereo" else "sha256"
        if row["audio_sha256"] != case[hash_key]:
            raise ValueError("result used different audio")
        seen.add(row["case"])
        item = {k: v for k, v in row.items() if k != "text"}
        item.update(wer=None, word_errors=None, facts_passed=None, facts_total=len(case["facts"]))
        if row["status"] == "ok":
            if not isinstance(row["text"], str):
                raise ValueError("a successful result must have delivered text")
            ref, hyp = words(case["reference"]), words(row["text"])
            count = errors(ref, hyp)
            facts = {fact["id"]: check_fact(fact, row["text"]) for fact in case["facts"]}
            spoken = words(case.get("spoken_reference", case["reference"]))
            item.update(
                word_errors=count,
                reference_words=len(ref),
                wer=count / len(ref) if ref else None,
                spoken_wer=errors(spoken, hyp) / len(spoken) if spoken else None,
                facts=facts,
                facts_passed=sum(facts.values()),
                silence_insertions=len(hyp) if not ref else None,
            )
        rows.append(item)
    return {
        "schema": 1,
        "scorer_sha256": digest(Path(__file__)),
        "rows": rows,
        "unscored": sorted(set(manifest["cases"]) - seen),
    }


def run_talkies(args: argparse.Namespace) -> int:
    manifest = manifest_at(args.folder)
    command = [sys.executable, "-m", "talkies"]
    version = subprocess.check_output([*command, "--version"], text=True).strip()
    failures = 0
    for name, case in manifest["cases"].items():
        invocation = [
            *command,
            "transcribe",
            str(args.folder / case["audio"]),
            "--format",
            "txt",
            "--model",
            args.model,
        ]
        if args.written:
            invocation.append("--written")
        # Share installed local weights, but avoid the user's replacements and formatting settings.
        with tempfile.TemporaryDirectory(prefix="talkies-config-", dir=args.folder) as config:
            environment = os.environ | {"XDG_CONFIG_HOME": config, "HF_HUB_OFFLINE": "1"}
            start = time.perf_counter()
            try:
                result = subprocess.run(
                    invocation,
                    text=True,
                    capture_output=True,
                    timeout=args.timeout,
                    env=environment,
                )
                text, diagnostic = result.stdout, result.stderr
                status = "ok" if result.returncode == 0 else "failed"
            except subprocess.TimeoutExpired:
                text, diagnostic, status = None, "CLI process exceeded the timeout", "failed"
        store_result(
            args.folder,
            name,
            "Talkies",
            version,
            "file-written" if args.written else "file",
            text,
            status=status,
            variant=args.model,
            requested_model=args.model,
            actual_model=None,
            process_seconds=round(time.perf_counter() - start, 4),
            diagnostic=diagnostic,
            command=invocation,
        )
        failures += status != "ok"
    return int(bool(failures))


def replay_meetings(folder: Path) -> int:
    """Feed the packaged test tracks to the meeting engine without recording a call."""

    import talkies
    from talkies import live, parakeet
    from talkies.config import TranscriptionConfig

    cases = manifest_at(folder)["cases"]
    engine = parakeet.ParakeetTranscriber(TranscriptionConfig(model=parakeet.DEFAULT, offline=True))
    try:
        engine.load()
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        raise ValueError(f"could not load local {parakeet.DEFAULT} for replay: {exc}") from exc
    runtime = engine.runtime_identity()
    failures = 0
    for name in ("clean", "interrupt"):
        path = folder / cases[name]["stereo_audio"]
        with wave.open(str(path), "rb") as sound:
            if sound.getparams()[:3] != (2, 2, RATE) or not sound.getnframes():
                raise ValueError("replay requires nonempty stereo 16-bit 16 kHz audio")
            frames = sound.getnframes()
        for mode in ("mixed", "separate", "adaptive"):
            meeting = live.LiveTranscript(
                path,
                engine.transcribe_words,
                meeting=True,
                by_channel=mode == "separate",
                adaptive_channels=mode == "adaptive",
                read_seconds=2,
                preview=engine.transcribe_samples,
                speech=live.speech_finder(engine),
                fill_holes=partial(engine.transcribe_words, careful=True),
            )
            start = time.perf_counter()
            try:
                for _ in range(0, frames, 2 * RATE):
                    meeting.step()
                segments = meeting.finish()
                if not meeting.healthy or meeting.unread():
                    raise RuntimeError("incomplete meeting replay")
                text = " ".join(segment.text for segment in segments)
                status, diagnostic = "ok", ""
            except (RuntimeError, ValueError, OSError) as exc:
                text, status, diagnostic = None, "failed", str(exc)
                failures += 1
            store_result(
                folder,
                name,
                "Talkies",
                talkies.build(),
                "meeting-replay",
                text,
                audio_kind="stereo",
                variant=mode,
                actual_model=parakeet.DEFAULT,
                runtime=runtime,
                read_seconds=2,
                target_seconds=live.CHUNK_SECONDS,
                runner_sha256=digest(Path(__file__)),
                status=status,
                diagnostic=diagnostic,
                process_seconds=round(time.perf_counter() - start, 4),
                chunks=meeting.chunks,
                adaptive_chunks=meeting.adaptive_chunks,
                adaptive_echo=meeting.adaptive_echo,
            )
    return int(bool(failures))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    prepare_cmd = commands.add_parser("prepare", help="synthesize original test scripts locally")
    prepare_cmd.add_argument("folder", type=Path)
    prepare_cmd.add_argument("--tts", choices=("mac", "espeak"), required=True)
    prepare_cmd.add_argument("--voices", nargs=3, metavar=("A", "B", "C"))
    imported = commands.add_parser("import", help="save the delivered text from a chosen app")
    imported.add_argument("folder", type=Path)
    imported.add_argument("case", choices=("clean", "interrupt", "developer", "silence"))
    imported.add_argument("text", type=Path)
    for name in ("product", "version", "workflow"):
        imported.add_argument(f"--{name}", required=True)
    imported.add_argument("--variant", required=True, help="model and mode used in the app")
    imported.add_argument("--audio-kind", choices=("mono", "stereo"), default="mono")
    run = commands.add_parser("run-talkies", help="run the current Talkies file-transcription CLI")
    run.add_argument("folder", type=Path)
    run.add_argument("--model", required=True)
    run.add_argument("--written", action="store_true")
    run.add_argument("--timeout", type=float, default=300)
    replay = commands.add_parser("replay-meetings", help="compare three channel modes offline")
    replay.add_argument("folder", type=Path)
    scored = commands.add_parser("score", help="print a hash-checked JSON report")
    scored.add_argument("folder", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action == "prepare":
            voices = args.voices or (
                ["Samantha", "Rishi", "Karen"] if args.tts == "mac" else ["en-us", "en-gb", "en-sc"]
            )
            prepare(args.folder, args.tts, voices)
        elif args.action == "import":
            store_result(
                args.folder,
                args.case,
                args.product,
                args.version,
                args.workflow,
                args.text.read_text(encoding="utf-8"),
                audio_kind=args.audio_kind,
                variant=args.variant,
            )
        elif args.action == "run-talkies":
            return run_talkies(args)
        elif args.action == "replay-meetings":
            return replay_meetings(args.folder)
        else:
            print(json.dumps(score(args.folder), indent=2))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"product comparison failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
