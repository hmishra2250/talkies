"""Benchmark runs over a benchmark set (report schema version 2).

Each model configuration runs in its own spawned worker process, so load time, memory and
GPU memory belong to that configuration alone. The parent process never initialises CUDA;
it samples the worker's resident memory, its GPU memory (NVML), GPU energy and battery
power while the worker runs, and records the code, libraries, machine and power state that
produced the numbers.
"""

from __future__ import annotations

import contextlib
import json
import multiprocessing as mp
import queue
import re
import shlex
import socket
import statistics
import sys
import threading
import time
import tomllib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .benchmark import _edit_distance, _tokens
from .benchset import load_manifest, manifest_digest, verify_set
from .config import data_dir
from .engines import DecodeOptions, ModelSpec, create_engine
from .engines.provenance import code_provenance, library_versions, machine_provenance
from .resources import SystemPaths, battery_watts, read_snapshot

SCHEMA_VERSION = 2
SHORT_CLIP_SECONDS = 30.0
GPU_SAMPLE_SECONDS = 0.1
BATTERY_SAMPLE_SECONDS = 1.0
ACRONYM_PATTERN = re.compile(r"\b[A-Z][A-Z0-9]+\b")


def results_dir() -> Path:
    return data_dir() / "benchmark" / "results"


@dataclass(frozen=True, slots=True)
class MatrixEntry:
    spec: ModelSpec
    tags: tuple[str, ...] = ()


def load_matrix(path: Path, *, tags: set[str] | None = None) -> list[MatrixEntry]:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    entries = []
    for item in raw.get("run", []):
        entry_tags = tuple(str(tag) for tag in item.get("tags", []))
        if tags and not tags.intersection(entry_tags):
            continue
        entries.append(
            MatrixEntry(
                ModelSpec(
                    model=str(item["model"]),
                    engine=str(item.get("engine", "faster-whisper")),
                    device=str(item.get("device", "cpu")),
                    compute_type=str(item.get("compute_type", "int8")),
                    beam_size=int(item.get("beam_size", 1)),
                ),
                entry_tags,
            )
        )
    return entries


@dataclass(slots=True)
class Clip:
    clip_id: str
    path: Path
    seconds: float
    bucket: str
    reference: str | None
    reference_source: str


def load_clips(directory: Path, *, buckets: set[str] | None = None) -> list[Clip]:
    manifest = load_manifest(directory)
    clips = []
    for item in manifest["clips"]:
        if buckets and item["bucket"] not in buckets:
            continue
        reference = item["reference"]
        clips.append(
            Clip(
                clip_id=item["clip_id"],
                path=directory / item["file"],
                seconds=float(item["duration_seconds"] or 0.0),
                bucket=item["bucket"],
                reference=reference.get("text"),
                reference_source=str(reference.get("source") or "none"),
            )
        )
    return clips


# --------------------------------------------------------------------------- worker


def _worker(
    spec: ModelSpec,
    options: DecodeOptions,
    clips: list[tuple[str, str, float]],
    repeat: int,
    events: mp.Queue,
) -> None:
    try:
        started = time.perf_counter()
        engine = create_engine(spec, options)
        engine.load()
        events.put({"event": "loaded", "load_seconds": time.perf_counter() - started})
        if clips:
            warm_path = min(clips, key=lambda clip: clip[2])[1]
            warm_started = time.perf_counter()
            engine.transcribe(Path(warm_path))
            events.put(
                {"event": "warm", "first_inference_seconds": time.perf_counter() - warm_started}
            )
        events.put({"event": "inference_start"})
        for clip_id, path, seconds in clips:
            runs = repeat if seconds < SHORT_CLIP_SECONDS else 1
            timings = []
            text, metadata = "", {}
            for _ in range(max(1, runs)):
                clip_started = time.perf_counter()
                text, metadata = engine.transcribe(Path(path))
                timings.append(time.perf_counter() - clip_started)
            events.put(
                {
                    "event": "clip",
                    "clip_id": clip_id,
                    "text": text,
                    "metadata": metadata,
                    "timings": timings,
                }
            )
        events.put({"event": "inference_end"})
        events.put({"event": "done", "provenance": engine.provenance()})
    except BaseException as exc:  # noqa: BLE001 - report every failure to the parent
        events.put({"event": "error", "error": f"{type(exc).__name__}: {exc}"})


# --------------------------------------------------------------------------- sampling


@dataclass(slots=True)
class PhaseSamples:
    peak_rss_mb: float = 0.0
    peak_gpu_mb: float = 0.0
    gpu_energy_start_mj: int | None = None
    gpu_energy_end_mj: int | None = None
    battery_joules: float = 0.0
    battery_samples: int = 0
    started: float = 0.0
    ended: float = 0.0

    @property
    def gpu_joules(self) -> float | None:
        if self.gpu_energy_start_mj is None or self.gpu_energy_end_mj is None:
            return None
        return (self.gpu_energy_end_mj - self.gpu_energy_start_mj) / 1000


@dataclass(slots=True)
class Sampler:
    """Samples one worker process; phases are 'load' and 'inference'."""

    pid: int
    sample_gpu: bool
    battery_paths: list[Path] = field(default_factory=list)
    phases: dict[str, PhaseSamples] = field(default_factory=dict)
    phase: str = "load"
    _stop: threading.Event = field(default_factory=threading.Event)
    _thread: threading.Thread | None = None
    _nvml: Any = None
    _handle: Any = None

    def start(self) -> None:
        self.phases[self.phase] = PhaseSamples(started=time.monotonic())
        if self.sample_gpu:
            self._open_nvml()
        self._mark_energy("start")
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def switch(self, phase: str) -> None:
        self._mark_energy("end")
        self.phases[self.phase].ended = time.monotonic()
        self.phase = phase
        self.phases[phase] = PhaseSamples(started=time.monotonic())
        self._mark_energy("start")

    def stop(self) -> None:
        self._mark_energy("end")
        self.phases[self.phase].ended = time.monotonic()
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        if self._nvml is not None:
            with contextlib.suppress(Exception):
                self._nvml.nvmlShutdown()

    def _open_nvml(self) -> None:
        try:
            import pynvml

            pynvml.nvmlInit()
            self._nvml = pynvml
            self._handle = pynvml.nvmlDeviceGetHandleByIndex(0)
        except Exception:
            self._nvml = None

    def _mark_energy(self, which: str) -> None:
        if self._nvml is None:
            return
        try:
            value = self._nvml.nvmlDeviceGetTotalEnergyConsumption(self._handle)
        except Exception:
            return
        phase = self.phases[self.phase]
        if which == "start":
            phase.gpu_energy_start_mj = value
        else:
            phase.gpu_energy_end_mj = value

    def _run(self) -> None:
        try:
            import psutil

            process = psutil.Process(self.pid)
        except Exception:
            process = None
        last_battery = time.monotonic()
        while not self._stop.wait(GPU_SAMPLE_SECONDS):
            phase = self.phases[self.phase]
            if process is not None:
                try:
                    rss = process.memory_info().rss / 2**20
                    phase.peak_rss_mb = max(phase.peak_rss_mb, rss)
                except Exception:
                    process = None
            if self._nvml is not None:
                phase.peak_gpu_mb = max(phase.peak_gpu_mb, self._gpu_mb())
            now = time.monotonic()
            if self.battery_paths and now - last_battery >= BATTERY_SAMPLE_SECONDS:
                watts = sum(battery_watts(path) or 0.0 for path in self.battery_paths)
                phase.battery_joules += watts * (now - last_battery)
                phase.battery_samples += 1
                last_battery = now

    def _gpu_mb(self) -> float:
        try:
            processes = self._nvml.nvmlDeviceGetComputeRunningProcesses(self._handle)
        except Exception:
            return 0.0
        return sum(
            (item.usedGpuMemory or 0) / 2**20 for item in processes if item.pid == self.pid
        )


def discharging_batteries(paths: SystemPaths | None = None) -> list[Path]:
    paths = paths or SystemPaths()
    supplies = paths.sys / "class/power_supply"
    if not supplies.is_dir():
        return []
    found = []
    for supply in supplies.iterdir():
        try:
            kind = (supply / "type").read_text().strip()
            status = (supply / "status").read_text().strip()
        except OSError:
            continue
        if kind == "Battery" and status == "Discharging":
            found.append(supply)
    return found


# --------------------------------------------------------------------------- scoring


def score_clip(reference: str, hypothesis: str) -> dict[str, Any]:
    reference_tokens = _tokens(reference)
    hypothesis_tokens = _tokens(hypothesis)
    errors = _edit_distance(reference_tokens, hypothesis_tokens)
    jargon = jargon_tokens(reference)
    jargon_indexes = [index for index, token in enumerate(reference_tokens) if token in jargon]
    matched = aligned_matches(reference_tokens, hypothesis_tokens)
    jargon_missed = sum(1 for index in jargon_indexes if index not in matched)
    return {
        "words": len(reference_tokens),
        "errors": errors,
        "wer": errors / len(reference_tokens) if reference_tokens else None,
        "jargon_words": len(jargon_indexes),
        "jargon_missed": jargon_missed,
    }


def jargon_tokens(reference: str) -> set[str]:
    """Tokens that carry ticket ids, numbers or acronyms (ZPM, 357, API)."""

    tokens = {token for token in _tokens(reference) if any(char.isdigit() for char in token)}
    tokens |= {match.casefold() for match in ACRONYM_PATTERN.findall(reference)}
    return tokens


def aligned_matches(reference: list[str], hypothesis: list[str]) -> set[int]:
    """Indexes of reference tokens matched exactly in a minimum edit alignment."""

    rows, columns = len(reference), len(hypothesis)
    table = [[0] * (columns + 1) for _ in range(rows + 1)]
    for row in range(rows + 1):
        table[row][0] = row
    for column in range(columns + 1):
        table[0][column] = column
    for row in range(1, rows + 1):
        for column in range(1, columns + 1):
            same = reference[row - 1] == hypothesis[column - 1]
            table[row][column] = min(
                table[row - 1][column - 1] + (0 if same else 1),
                table[row - 1][column] + 1,
                table[row][column - 1] + 1,
            )
    matched: set[int] = set()
    row, column = rows, columns
    while row > 0 and column > 0:
        same = reference[row - 1] == hypothesis[column - 1]
        if same and table[row][column] == table[row - 1][column - 1]:
            matched.add(row - 1)
            row, column = row - 1, column - 1
        elif table[row][column] == table[row - 1][column - 1] + 1:
            row, column = row - 1, column - 1
        elif table[row][column] == table[row - 1][column] + 1:
            row -= 1
        else:
            column -= 1
    return matched


def summarise(clip_rows: list[dict[str, Any]]) -> dict[str, Any]:
    scored = [row for row in clip_rows if row.get("score")]
    summary: dict[str, Any] = {"by_reference_source": {}, "by_bucket": {}}
    for key, group in _group(scored, "reference_source").items():
        summary["by_reference_source"][key] = _accuracy(group)
    for key, group in _group(scored, "bucket").items():
        summary["by_bucket"][key] = _accuracy(group)
    summary["accuracy"] = _accuracy(scored)
    audio = sum(row["seconds"] for row in clip_rows)
    compute = sum(row["elapsed_seconds"] for row in clip_rows)
    summary["audio_seconds"] = round(audio, 2)
    summary["compute_seconds"] = round(compute, 3)
    summary["real_time_factor"] = round(compute / audio, 4) if audio else None
    summary["speed_x_real_time"] = round(audio / compute, 1) if compute else None
    short = sorted(
        row["elapsed_seconds"] for row in clip_rows if row["seconds"] < SHORT_CLIP_SECONDS
    )
    summary["short_clip_latency_p50"] = round(statistics.median(short), 3) if short else None
    summary["short_clip_latency_p95"] = round(_percentile(short, 0.95), 3) if short else None
    summary["empty_outputs"] = sum(1 for row in clip_rows if not row["hypothesis"].strip())
    return summary


def _accuracy(rows: list[dict[str, Any]]) -> dict[str, Any]:
    words = sum(row["score"]["words"] for row in rows)
    errors = sum(row["score"]["errors"] for row in rows)
    jargon = sum(row["score"]["jargon_words"] for row in rows)
    missed = sum(row["score"]["jargon_missed"] for row in rows)
    return {
        "clips": len(rows),
        "words": words,
        "wer": round(errors / words, 4) if words else None,
        "jargon_words": jargon,
        "jargon_miss_rate": round(missed / jargon, 4) if jargon else None,
    }


def _group(rows: list[dict[str, Any]], key: str) -> dict[str, list[dict[str, Any]]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault(str(row[key]), []).append(row)
    return groups


def _percentile(values: list[float], fraction: float) -> float:
    if len(values) == 1:
        return values[0]
    position = fraction * (len(values) - 1)
    lower = int(position)
    upper = min(lower + 1, len(values) - 1)
    return values[lower] + (values[upper] - values[lower]) * (position - lower)


# --------------------------------------------------------------------------- running


def run_spec(
    spec: ModelSpec,
    clips: list[Clip],
    *,
    options: DecodeOptions,
    repeat: int = 2,
    timeout: float | None = None,
) -> dict[str, Any]:
    """Run one configuration in a fresh process and return its result row."""

    context = mp.get_context("spawn")
    events: mp.Queue = context.Queue()
    payload = [(clip.clip_id, str(clip.path), clip.seconds) for clip in clips]
    audio_seconds = sum(clip.seconds for clip in clips)
    timeout = timeout or 600 + 3 * audio_seconds * max(1, repeat)
    batteries = discharging_batteries()
    before = read_snapshot(probe_gpu=None).as_dict()
    process = context.Process(target=_worker, args=(spec, options, payload, repeat, events))
    process.start()
    sampler = Sampler(
        process.pid or 0,
        sample_gpu=spec.device == "cuda" or before["gpu"]["runtime_status"] != "suspended",
        battery_paths=batteries,
    )
    sampler.start()
    row: dict[str, Any] = {"spec": spec.as_dict(), "key": spec.key, "status": "failed"}
    outputs: dict[str, dict[str, Any]] = {}
    deadline = time.monotonic() + timeout
    error = None
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                error = f"Timed out after {timeout:.0f}s"
                break
            try:
                event = events.get(timeout=min(1.0, remaining))
            except queue.Empty:
                if not process.is_alive():
                    error = f"Worker exited with status {process.exitcode}"
                    break
                continue
            kind = event["event"]
            if kind == "loaded":
                row["load_seconds"] = round(event["load_seconds"], 3)
                sampler.switch("warm")
            elif kind == "warm":
                row["first_inference_seconds"] = round(event["first_inference_seconds"], 3)
            elif kind == "inference_start":
                sampler.switch("inference")
            elif kind == "clip":
                outputs[event["clip_id"]] = event
            elif kind == "done":
                row["provenance"] = event["provenance"]
                row["status"] = "ok"
                break
            elif kind == "error":
                error = event["error"]
                break
    finally:
        sampler.stop()
        process.join(timeout=5)
        if process.is_alive():
            process.terminate()
            process.join(timeout=5)
        events.close()
    if error:
        row["error"] = error
    row["resources"] = {
        phase: {
            "seconds": round(samples.ended - samples.started, 3),
            "peak_rss_mb": round(samples.peak_rss_mb, 1),
            "peak_gpu_mb": round(samples.peak_gpu_mb, 1) if sampler.sample_gpu else None,
            "gpu_joules": round(samples.gpu_joules, 2) if samples.gpu_joules is not None else None,
            "battery_joules": round(samples.battery_joules, 2) if samples.battery_samples else None,
        }
        for phase, samples in sampler.phases.items()
    }
    row["conditions"] = {"before": before, "after": read_snapshot(probe_gpu=None).as_dict()}
    clip_rows = []
    for clip in clips:
        output = outputs.get(clip.clip_id)
        if output is None:
            continue
        timings = output["timings"]
        clip_row = {
            "clip_id": clip.clip_id,
            "bucket": clip.bucket,
            "seconds": clip.seconds,
            "reference_source": clip.reference_source,
            "hypothesis": output["text"],
            "elapsed_seconds": round(statistics.median(timings), 4),
            "timings": [round(value, 4) for value in timings],
            "metadata": output["metadata"],
        }
        if clip.reference:
            clip_row["score"] = score_clip(clip.reference, output["text"])
        clip_rows.append(clip_row)
    row["clips"] = clip_rows
    if clip_rows:
        row["summary"] = summarise(clip_rows)
        inference = row["resources"].get("inference", {})
        # Short clips are transcribed several times, so normalise by audio actually processed.
        minutes = sum(item["seconds"] * len(item["timings"]) for item in clip_rows) / 60
        for source in ("gpu_joules", "battery_joules"):
            joules = inference.get(source)
            row["summary"][f"{source}_per_audio_minute"] = (
                round(joules / minutes, 2) if joules is not None and minutes else None
            )
    return row


def run_benchmark(
    set_dir: Path,
    entries: list[MatrixEntry],
    *,
    options: DecodeOptions | None = None,
    repeat: int = 2,
    buckets: set[str] | None = None,
    output_dir: Path | None = None,
    progress: Any = None,
) -> Path:
    problems = verify_set(set_dir)
    if problems:
        raise ValueError("Benchmark set failed verification: " + "; ".join(problems))
    options = options or DecodeOptions()
    clips = load_clips(set_dir, buckets=buckets)
    manifest = load_manifest(set_dir)
    started = datetime.now(UTC)
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "kind": "talkies-benchmark",
        "started_at": started.isoformat(timespec="seconds"),
        "command": " ".join(shlex.quote(part) for part in sys.argv),
        "set": {
            "set_id": manifest["set_id"],
            "manifest_sha256": manifest_digest(set_dir),
            "clips": len(clips),
            "buckets": sorted(buckets) if buckets else None,
            "audio_seconds": round(sum(clip.seconds for clip in clips), 2),
            "references": _count(clip.reference_source for clip in clips),
        },
        "options": {
            "language": options.language,
            "vad_filter": options.vad_filter,
            "initial_prompt": options.initial_prompt,
            "repeat_short_clips": repeat,
        },
        "code": code_provenance(),
        "libraries": library_versions(),
        "machine": machine_provenance(),
        "results": [],
    }
    output_dir = output_dir or results_dir()
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = started.strftime("%Y%m%dT%H%M%SZ")
    path = output_dir / f"{stamp}-{socket.gethostname()}-{manifest['set_id']}.json"
    for index, entry in enumerate(entries, start=1):
        if progress:
            progress(f"[{index}/{len(entries)}] {entry.spec.key}")
        row = run_spec(entry.spec, clips, options=options, repeat=repeat)
        row["tags"] = list(entry.tags)
        report["results"].append(row)
        report["finished_at"] = datetime.now(UTC).isoformat(timespec="seconds")
        # Write after every configuration so a long campaign survives interruption.
        path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        if progress:
            progress(f"    {_one_line(row)}")
    return path


def rescore(result_path: Path, set_dir: Path) -> dict[str, Any]:
    """Re-score saved hypotheses against the set's current references.

    Transcripts are stored in the result, so correcting references later does not require
    running the models again. Timing, memory and energy figures are left untouched.
    """

    report = json.loads(result_path.read_text(encoding="utf-8"))
    manifest = load_manifest(set_dir)
    if manifest["set_id"] != report["set"]["set_id"]:
        raise ValueError("The result was produced on a different benchmark set")
    clips = {clip.clip_id: clip for clip in load_clips(set_dir)}
    for row in report["results"]:
        for clip_row in row.get("clips", []):
            clip = clips.get(clip_row["clip_id"])
            if clip is None:
                continue
            clip_row["reference_source"] = clip.reference_source
            if clip.reference:
                clip_row["score"] = score_clip(clip.reference, clip_row["hypothesis"])
            else:
                clip_row.pop("score", None)
        if row.get("clips"):
            energy = {
                key: value
                for key, value in (row.get("summary") or {}).items()
                if key.endswith("_per_audio_minute")
            }
            row["summary"] = {**summarise(row["clips"]), **energy}
    used = {clip_row["clip_id"] for row in report["results"] for clip_row in row.get("clips", [])}
    report["set"]["references"] = _count(
        clip.reference_source for clip in clips.values() if clip.clip_id in used
    )
    report["set"]["manifest_sha256"] = manifest_digest(set_dir)
    report["rescored_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    result_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def _one_line(row: dict[str, Any]) -> str:
    if row["status"] != "ok":
        return f"failed: {row.get('error')}"
    summary = row.get("summary", {})
    accuracy = summary.get("accuracy", {})
    inference = row.get("resources", {}).get("inference", {})
    return (
        f"WER {accuracy.get('wer')}  jargon miss {accuracy.get('jargon_miss_rate')}  "
        f"{summary.get('speed_x_real_time')}x  load {row.get('load_seconds')}s  "
        f"RSS {inference.get('peak_rss_mb')}MB  GPU {inference.get('peak_gpu_mb')}MB"
    )


def _count(values: Any) -> dict[str, int]:
    counts: dict[str, int] = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return counts
