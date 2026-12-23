"""The arithmetic of scripts/release_to_paste.py; what it measures needs a Linux desktop."""

from __future__ import annotations

import importlib.util
import json
import wave
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "release_to_paste.py"
_spec = importlib.util.spec_from_file_location("release_to_paste", SCRIPT)
bench = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench)


def dictation(total: float, tree: str = "after", **more) -> dict:
    spent = dict.fromkeys(bench.STAGES, 0.0) | {"transcribe": total - 0.1, "stop": 0.1}
    row = {"tree": tree, "condition": "plain", "length": "5 s", "total": total, "stages": spent}
    return row | {"ready": total + 0.4, "errors": 1, "words": 10, "load": 2.0} | more


def test_the_percentile_lies_between_the_values_beside_it() -> None:
    assert bench.percentile([3.0], 0.95) == 3.0
    assert bench.percentile([4.0, 1.0, 3.0, 2.0], 0.5) == 2.5
    assert bench.percentile([0.0, 10.0], 0.95) == 9.5


def test_the_stages_add_up_to_the_whole_wait() -> None:
    trace = [
        {"name": "stop_capture", "start": 1.0, "end": 1.5},  # the dictation before this one
        {"name": "stop_capture", "start": 10.01, "end": 10.11},
        {"name": "recognise", "start": 10.11, "end": 10.41},
        {"name": "save", "start": 10.42, "end": 10.44},
        {"name": "inject", "start": 10.45, "end": 10.99},
    ]
    spent = bench.stages(10.0, trace, pasted=10.50, landed=10.52)
    assert spent["stop"] == pytest.approx(0.1)
    assert spent["transcribe"] == pytest.approx(0.3)
    assert sum(spent.values()) == pytest.approx(0.52)


def test_each_tree_is_summed_up_by_itself() -> None:
    rows = [dictation(second) for second in (0.3, 0.4, 2.0)] + [dictation(1.0, "before")]
    after, before = bench.summary(rows)
    assert (after["tree"], after["dictations"], after["median"], after["worst"]) == (
        *("after", 3, 0.4),
        2.0,
    )
    assert after["slowest_stage"] == "transcribe"
    assert sum(after["stage_share"].values()) == pytest.approx(1, abs=0.01)
    assert (after["word_errors"], after["words"]) == (3, 30)
    assert before["median"] == 1.0
    assert "10.00%" in bench.table([after, before])


def test_nothing_said_is_no_error_rate() -> None:
    [group] = bench.summary([dictation(0.3, words=0, errors=0)])
    assert "nan" not in bench.table([group])


def test_clips_are_grouped_by_how_long_they_are(tmp_path) -> None:
    items = []
    for name, seconds in (("a.wav", 4), ("b.wav", 30), ("c.wav", 5)):
        with wave.open(str(tmp_path / name), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(100)
            handle.writeframes(bytes(2 * 100 * seconds))
        items.append({"audio": name, "reference": "one two"})
    manifest = tmp_path / "speech.json"
    manifest.write_text(json.dumps(items))
    found = bench.clips(manifest, ["5 s", "3 min"])
    assert {length: [c["audio"].name for c in some] for length, some in found.items()} == {
        "5 s": ["a.wav", "c.wav"]
    }


def test_a_turn_adds_only_to_what_was_measured_the_same_way(tmp_path) -> None:
    out = tmp_path / "r.json"
    given = ["speech.json", "--model", "small.en", "--out", str(out)]
    assert bench.earlier(bench.arguments([*given, "--append"]))["dictations"] == []
    report = {"model": "small.en", "device": "auto", "settings": [], "rounds": 2}
    out.write_text(json.dumps(report | {"dictations": [dictation(0.3)]}))
    assert bench.earlier(bench.arguments([*given, "--append"]))["rounds"] == 2
    assert bench.earlier(bench.arguments(given))["dictations"] == []  # not asked to add
    with pytest.raises(SystemExit, match="another device"):
        bench.earlier(bench.arguments([*given, "--append", "--device", "cpu"]))
