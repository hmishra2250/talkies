"""Opt-in: the real Nano engine gives Run 11's text, clip for clip.

Skipped unless the environment names Nano's weights and its runtime, the clips and Run 11's
results (nothing here is hard-coded):

    TALKIES_NANO_TEST_WEIGHTS   a folder with Nano's weights (revision 5c711e69)
    TALKIES_NANO_TEST_PYTHON    a Python with mlx 0.32.5 and mlx-audio 0.6.10
    TALKIES_NANO_TEST_CASES     cases.jsonl files ({"id", "audio", "label"}), os.pathsep apart
    TALKIES_NANO_TEST_AUDIO     the folder their "audio" paths are relative to
    TALKIES_NANO_TEST_EXPECTED  Run 11's nano-full.jsonl ({"id", "text"})
    TALKIES_NANO_TEST_COUNT     clips to take, split evenly over the cases files (default 50)

Each clip is transcribed as Talkies transcribes a dictation's file: make_transcriber with its
fallbacks, then transcribe(path). Only the files nano.FILES names are given to the model (a
folder of links to them), so this also checks that the download fetches enough.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path

import pytest

from talkies import nano
from talkies.config import TranscriptionConfig
from talkies.transcriber import make_transcriber

# Read now: conftest clears the TALKIES_NANO_* variables Talkies itself reads before each test.
ENV = {
    name: os.environ.get(f"TALKIES_NANO_TEST_{name}", "")
    for name in ("WEIGHTS", "PYTHON", "CASES", "AUDIO", "EXPECTED", "COUNT")
}

pytestmark = pytest.mark.skipif(
    not ENV["WEIGHTS"], reason="TALKIES_NANO_TEST_WEIGHTS does not name Nano's weights"
)


def _clips() -> list[tuple[str, Path, str]]:
    missing = [name for name in ("PYTHON", "CASES", "AUDIO", "EXPECTED") if not ENV[name]]
    if missing:
        pytest.skip("set " + ", ".join(f"TALKIES_NANO_TEST_{name}" for name in missing))
    expected = {}
    for line in Path(ENV["EXPECTED"]).read_text("utf-8").splitlines():
        row = json.loads(line)
        if row.get("id") and isinstance(row.get("text"), str):
            expected[row["id"]] = row["text"]
    files = [Path(item) for item in ENV["CASES"].split(os.pathsep) if item]
    each = math.ceil(int(ENV["COUNT"] or 50) / len(files))
    clips = []
    for path in files:
        taken = 0
        for line in path.read_text("utf-8").splitlines():
            case = json.loads(line)
            if taken >= each or case.get("label") != "public" or case["id"] not in expected:
                continue
            clips.append((case["id"], Path(ENV["AUDIO"]) / case["audio"], expected[case["id"]]))
            taken += 1
    return clips[: int(ENV["COUNT"] or 50)]


def test_nano_in_talkies_matches_run_11_clip_for_clip(tmp_path, monkeypatch) -> None:
    clips = _clips()
    weights = tmp_path / "weights"
    weights.mkdir()
    for name in nano.FILES:
        (weights / name).symlink_to(Path(ENV["WEIGHTS"]) / name)
    monkeypatch.setenv("TALKIES_NANO_PYTHON", ENV["PYTHON"])
    monkeypatch.setenv("TALKIES_NANO_MODEL", str(weights))
    assert nano.available(), nano.why_unavailable()
    engine = make_transcriber(TranscriptionConfig(model=nano.MODEL, language="en"), fallback=True)
    assert isinstance(engine.engine, nano.NanoTranscriber)
    mismatches = []
    pieces = fallbacks = 0
    try:
        for clip_id, audio, want in clips:
            engine.reset_stats()
            got, metadata = engine.transcribe(audio)
            stats = engine.take_stats() or {}
            pieces += stats.get("pieces", 0)
            fallbacks += stats.get("fallbacks", 0)
            assert metadata["model"] == nano.MODEL  # Nano itself, nothing standing in
            if got != want:
                mismatches.append((clip_id, want, got))
    finally:
        engine.close()
    print(f"\n{len(clips) - len(mismatches)}/{len(clips)} clips match Run 11 exactly")
    print(f"({pieces} pieces, {fallbacks} fallbacks to Parakeet v3)")
    for clip_id, want, got in mismatches:
        print(f"MISMATCH {clip_id}\n  run 11: {want!r}\n  here:   {got!r}")
    assert len(clips) == int(ENV["COUNT"] or 50)
    assert not mismatches
