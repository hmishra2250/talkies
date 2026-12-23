"""The arithmetic of scripts/release_to_paste.py; what it measures needs a Linux desktop."""

from __future__ import annotations

import importlib.util
import json
import wave
from pathlib import Path

import numpy as np
import pytest
from test_live import append, silence, tone, wav_header

from talkies import daemon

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


def test_a_dictation_is_read_from_the_daemons_log() -> None:
    log = (
        "INFO talkies.daemon: Capture stopped id=ab12 mode=dictation wall_s=10.000 audio_s=8.8 "
        "bytes=9 hands_free=False inputs_ended=0 cancelled=False\n"
        "INFO talkies.daemon: Dictation of 10.0 s ready in 0.40 s (audio 0.05 s, transcribe "
        "0.30 s, paste 0.05 s; let go 0.72 s after the last word)\n"
    )
    assert bench.from_log(log) == {"wall": 10.0, "audio": 8.8, "quiet": 0.72}
    assert bench.from_log("audio_s=None") == {"wall": None, "audio": None, "quiet": None}


def test_the_daemon_still_logs_what_is_read_from_it(tmp_path, monkeypatch, caplog) -> None:
    from test_service import service

    caplog.set_level("INFO", logger="talkies.daemon")
    instance = service(tmp_path, monkeypatch)
    instance.handle({"command": "start", "mode": "dictation"})
    instance.active.path.write_bytes(wav_header(1))
    append(instance.active.path, np.concatenate((tone(2), silence(0.5))))
    instance.handle({"command": "stop"})
    found = bench.from_log(caplog.text)
    assert found["wall"] is not None and found["audio"] == pytest.approx(2.5, abs=0.01)
    assert found["quiet"] == pytest.approx(0.5, abs=0.02)
    said = "Released the %s speech model's memory"
    source = Path(daemon.__file__).read_text(encoding="utf-8")
    assert said in source and '_close_apart(old, "idle")' in source
    assert said % "idle" == bench.LET_GO


def test_audio_lost_shows_beside_the_time() -> None:
    [group] = bench.summary([dictation(0.3, wall=10.0, audio=8.8), dictation(0.3)])
    assert group["captured"] == 0.88 and "88.0%" in bench.table([group])


def test_each_time_before_letting_go_is_a_row_of_its_own() -> None:
    groups = bench.summary([dictation(0.3, gap=0.3), dictation(0.1, gap=0.7, quiet=0.76)])
    assert [(g["gap"], g["median"], g["quiet"]) for g in groups] == [
        (0.3, 0.3, None),
        (0.7, 0.1, 0.76),
    ]


@pytest.mark.parametrize(
    ("mains", "hottest", "slowed", "why"),
    [
        (True, 70.0, 0, []),
        (None, None, 0, []),  # a desktop without a sensor
        (False, 70.0, 0, ["on battery"]),
        (True, 95.0, 0, ["hot"]),
        (True, 80.0, 2, ["slowing itself down for its heat"]),
    ],
)
def test_when_the_computer_is_not_fit_to_measure_on(mains, hottest, slowed, why) -> None:
    assert bench.unfit(mains, hottest, slowed) == why


def test_numbers_from_a_hot_computer_say_so() -> None:
    fine, hot = dictation(0.3), dictation(0.9, unfit=["hot"])
    told = bench.table(bench.summary([fine, hot, dictation(0.3, "before")]))
    assert "NOT RELIABLE" in told and "1 of the 2 dictations" in told
    assert "| after* |" in told and "| before |" in told
    assert "NOT RELIABLE" not in bench.table(bench.summary([fine]))


def test_a_setting_can_be_for_one_tree() -> None:
    given = ["live_words = true", 'whole: dictation_text = "whole"']
    assert bench.settings_for("whole", ["pieces", "whole"], given) == [
        "live_words = true",
        'dictation_text = "whole"',
    ]
    assert bench.settings_for("pieces", ["pieces", "whole"], given) == ["live_words = true"]


class Pretend:
    """A tree's desktop without one."""

    label = "after"

    def __init__(self) -> None:
        self.asked: list = []

    def start_daemon(self) -> None:
        self.asked.append("loaded")

    def let_go_of_model(self) -> None:
        self.asked.append("let go")

    def dictate(self, _audio, clipboard, gap) -> dict:
        self.asked.append((clipboard, gap))
        row = dictation(0.3, gap=gap) | {"text": "one two"}
        return {name: row[name] for name in ("total", "stages", "ready", "load", "gap", "text")}


def _round(monkeypatch, heat: list[float], *more: str) -> tuple[Pretend, list[dict]]:
    monkeypatch.setattr(bench, "temperature", lambda: heat.pop(0) if heat else 60.0)
    monkeypatch.setattr(bench, "on_mains", lambda: True)
    monkeypatch.setattr(bench, "slowdowns", lambda: 5)  # since it started; none meanwhile
    desktop = Pretend()
    options = bench.arguments(["speech.json", "--rest", "0", *more])
    clip = {"audio": Path("a.wav"), "reference": "one two", "seconds": 4}
    order = bench.random.Random(0)
    return desktop, bench.one_round([desktop], {"5 s": [clip]}, 0, order, options)


def test_a_round_has_every_condition_with_every_gap(monkeypatch) -> None:
    desktop, rows = _round(
        monkeypatch, [], "--condition", "rich", "reloaded", "--gap", "0.3", "0.7"
    )
    assert desktop.asked == [
        *("loaded", ("rich", 0.3), "loaded", ("rich", 0.7)),
        *("let go", ("text", 0.3), "let go", ("text", 0.7)),
    ]
    assert all(row["errors"] == 0 and row["unfit"] == [] and "text" not in row for row in rows)


def test_a_run_stops_when_the_computer_gets_hot(monkeypatch) -> None:
    with pytest.raises(bench.Unfit, match="hot"):
        _round(monkeypatch, [70.0, 96.0])
    _, [row] = _round(monkeypatch, [70.0, 96.0], "--anyway")
    assert row["unfit"] == ["hot"] and row["temperature"] == 96.0
