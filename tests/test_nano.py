"""Cohere Transcribe 2 Nano, experimental: chosen only by name, English dictation only, meetings
and voice notes on Parakeet v3, Parakeet v3 (then Whisper) when it can't load, Run 11's policy on
each piece, and what each dictation cost (counts and times, never words).

No MLX here: the worker's model is a fake, and so is Parakeet v3 behind it.
"""

from __future__ import annotations

import io
import json
import sys
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from talkies import chunks, daemon, nano, nano_policy, nano_worker, parakeet, speech_model
from talkies import transcriber as transcriber_module
from talkies.config import TranscriptionConfig
from talkies.transcriber import (
    AUTO_LANGUAGE,
    ModelUnavailableError,
    ParakeetOrWhisper,
    TranscriptionError,
    candidates,
    installed_models,
    make_transcriber,
    resolve_model,
)

NANO = nano.MODEL
V3 = parakeet.DEFAULT
V2 = parakeet.PREVIOUS
SR = nano.SAMPLE_RATE
REAL_UNSUPPORTED = nano.unsupported


def _have(monkeypatch, *names: str, runtime: bool = True) -> None:
    """These models are downloaded (Nano with its runtime), no others."""

    monkeypatch.setattr(speech_model, "on_disk", lambda name: name in names)
    monkeypatch.setattr(speech_model, "whisper_installed", lambda name: name in names)
    monkeypatch.setattr(transcriber_module, "whisper_installed", lambda name: name in names)
    monkeypatch.setattr(parakeet, "runtime_installed", lambda: True)
    monkeypatch.setattr(parakeet, "use_mlx", lambda: True)
    monkeypatch.setattr(parakeet, "available", lambda name: name in names)
    monkeypatch.setattr(nano, "unsupported", lambda: None)
    monkeypatch.setattr(nano, "runtime_installed", lambda: runtime)
    monkeypatch.setattr(nano, "weights_here", lambda model=NANO: model in names)
    monkeypatch.setattr(transcriber_module, "nvidia_gpu", lambda _config: False)


def _nano(language: str | None = "en", **kw) -> TranscriptionConfig:
    return TranscriptionConfig(model=NANO, language=language, **kw)


# --- chosen by name only ---------------------------------------------------------------------


@pytest.mark.parametrize("language", ["en", "en-GB", AUTO_LANGUAGE, "de", "hi", ""])
def test_auto_never_picks_nano_even_when_it_is_here(monkeypatch, language) -> None:
    _have(monkeypatch, NANO, V3, V2, "small.en", "small")
    config = TranscriptionConfig(language=language)
    assert NANO not in candidates(config)
    assert resolve_model(config) != NANO
    assert speech_model.wanted(config) != NANO


def test_nano_by_name_has_v3_then_whisper_behind_it(monkeypatch) -> None:
    _have(monkeypatch, NANO, V3, "small.en")
    assert candidates(_nano()) == [NANO, V3, "small.en"]
    assert resolve_model(_nano()) == NANO
    assert resolve_model(_nano("en-US")) == NANO
    engine = make_transcriber(_nano(), fallback=True)
    assert isinstance(engine, ParakeetOrWhisper)
    assert isinstance(engine.engine, nano.NanoTranscriber)
    assert isinstance(make_transcriber(_nano()), nano.NanoTranscriber)


@pytest.mark.parametrize("language", ["de", AUTO_LANGUAGE, "hi", "", None])
def test_any_other_language_is_what_automatic_picks_never_nano(monkeypatch, language) -> None:
    _have(monkeypatch, NANO, V3, "small")
    config = _nano(language)
    assert candidates(config) == candidates(TranscriptionConfig(language=language))
    assert NANO not in candidates(config)
    assert resolve_model(config) == resolve_model(TranscriptionConfig(language=language))
    assert speech_model.model_speaks(NANO, language) is False
    with pytest.raises(ModelUnavailableError, match="English only"):
        resolve_model(config, strict=True)


def test_german_with_nano_chosen_is_parakeet_v3(monkeypatch) -> None:
    _have(monkeypatch, NANO, V3, "small")
    assert resolve_model(_nano("de")) == V3


def test_strict_nano_is_nano_or_an_error(monkeypatch) -> None:
    _have(monkeypatch, V3, runtime=False)
    with pytest.raises(ModelUnavailableError, match="runtime is not installed"):
        resolve_model(_nano(), strict=True)
    _have(monkeypatch, V3, runtime=True)
    with pytest.raises(ModelUnavailableError, match="not downloaded"):
        resolve_model(_nano(), strict=True)
    _have(monkeypatch, V3, NANO)
    assert resolve_model(_nano(), strict=True) == NANO


def test_installed_models_list_nano_once_it_is_here(monkeypatch) -> None:
    _have(monkeypatch, V3)
    assert NANO not in installed_models()
    _have(monkeypatch, V3, NANO)
    assert NANO in installed_models()


# --- Settings: listed only once asked for, and marked experimental ----------------------------


def test_the_picker_doesnt_offer_nano_to_someone_who_didnt_ask(monkeypatch) -> None:
    _have(monkeypatch, V3)
    values = [choice["value"] for choice in speech_model.model_choices(TranscriptionConfig())]
    assert NANO not in values


def test_chosen_or_downloaded_it_is_listed_as_experimental(monkeypatch) -> None:
    _have(monkeypatch, V3, NANO)
    for config in (TranscriptionConfig(), _nano()):
        choices = {c["value"]: c for c in speech_model.model_choices(config)}
        choice = choices[NANO]
        assert choice["label"] == "Cohere Transcribe 2 Nano (experimental)"
        assert choice["note"] == "experimental" and choice["experimental"] is True
        assert choice["downloaded"] is True and choice["speaks"] is True
        assert "suggested" not in choice
    choices = {c["value"]: c for c in speech_model.model_choices(_nano("de"))}
    assert choices[NANO]["speaks"] is False  # German: Settings sends the model back to Auto


def test_where_it_cant_run_it_is_not_offered_and_v3_dictates(monkeypatch) -> None:
    _have(monkeypatch, V3, NANO)
    monkeypatch.setattr(nano, "unsupported", lambda: "isn’t available on Linux yet")
    assert NANO not in [c["value"] for c in speech_model.model_choices(TranscriptionConfig())]
    assert speech_model.wanted(_nano()) == V3
    assert speech_model.runs_here(NANO) is False


def test_meeting_choices_never_offer_nano_and_say_meetings_use_v3(monkeypatch) -> None:
    _have(monkeypatch, V3, NANO)
    choices = speech_model.meeting_model_choices(_nano())
    assert NANO not in [c["value"] for c in choices]
    assert choices[0]["value"] == "" and "Parakeet v3" in choices[0]["description"]
    plain = speech_model.meeting_model_choices(TranscriptionConfig())
    assert plain[0]["description"] == "The speech model above"


def test_the_download_follows_the_pinned_revision(monkeypatch) -> None:
    _have(monkeypatch, V3, runtime=False)
    assert speech_model.source(NANO) == (nano.REPO, nano.FILES)
    assert speech_model.revision(nano.REPO) == "5c711e69110b7a9759876fe2e1ad4d831ab7bdc8"
    assert speech_model.approximate_size(NANO) == nano.WEIGHTS_BYTES + nano.RUNTIME_BYTES
    assert speech_model.label(NANO) == speech_model.version_label(NANO) == nano.LABEL
    assert speech_model.upgrade(_nano()) == NANO  # v3 stands in meanwhile: offered, not fetched


# --- meetings and voice notes stay on v3 --------------------------------------------------------


def test_meetings_model_is_v3_when_dictation_is_nano() -> None:
    assert nano.meetings_model(_nano()) == V3
    assert nano.meetings_model(_nano(meeting_model="whisper:small.en")) == "whisper:small.en"
    assert nano.meetings_model(_nano(meeting_model=NANO)) == V3
    assert nano.meetings_model(TranscriptionConfig(meeting_model=NANO)) == V3
    assert nano.meetings_model(TranscriptionConfig()) == ""
    assert nano.meetings_model(TranscriptionConfig(meeting_model=V2)) == V2


def test_meetings_and_voice_notes_use_v3_while_dictation_uses_nano(tmp_path, monkeypatch) -> None:
    from test_meeting_model import Engine, _model, _record
    from test_meeting_model import _service as meeting_service

    instance, notices = meeting_service(tmp_path, monkeypatch, V3, NANO, dictation=NANO)
    monkeypatch.setattr(speech_model, "runs_here", lambda _model: True)
    assert instance.config.transcription.meeting_model == ""
    assert _model(instance, _record(instance, "dictation")) == NANO
    assert _model(instance, _record(instance, "meeting")) == V3
    assert _model(instance, _record(instance, "note")) == V3
    assert _model(instance, _record(instance, "dictation")) == NANO
    assert [engine.config.model for engine in Engine.made] == [V3]  # one v3, shared
    assert not [notice for notice in notices if "dictation’s model" in notice[0]]


def test_a_note_transcribed_again_uses_v3_too(tmp_path, monkeypatch) -> None:
    from test_meeting_model import _service as meeting_service

    instance, _notices = meeting_service(tmp_path, monkeypatch, V3, NANO, dictation=NANO)
    engine, _notice = instance._engine_for({"mode": "note"})
    assert engine.config.model == V3
    engine, _notice = instance._engine_for({"mode": "dictation"})
    assert engine is instance.transcriber


# --- rollback ----------------------------------------------------------------------------------


class FakeV3:
    """Parakeet v3 in Talkies' process: says when it loads, transcribes and lets go."""

    made: list[FakeV3] = []
    text = "about twenty four hours"
    fail = False

    def __init__(self, config) -> None:
        self.config = config
        self.loaded = False
        self.closed = False
        self.heard: list[int] = []
        FakeV3.made.append(self)

    @property
    def backend(self) -> str:
        return "mlx/gpu"

    def load(self) -> None:
        if FakeV3.fail:
            raise RuntimeError("Metal is unavailable")
        self.loaded = True

    def transcribe_samples(self, samples):
        self.load()
        self.heard.append(len(samples))
        return [(0.0, len(samples) / SR, FakeV3.text)]

    def transcribe(self, _path):
        return FakeV3.text, {"model": self.config.model}

    def close(self) -> None:
        self.closed = True
        self.loaded = False


@pytest.fixture
def fake_v3(monkeypatch):
    FakeV3.made = []
    FakeV3.text = "about twenty four hours"
    FakeV3.fail = False
    monkeypatch.setattr(parakeet, "ParakeetTranscriber", FakeV3)
    return FakeV3


def test_missing_runtime_or_weights_dictate_with_v3_and_say_why(monkeypatch, caplog) -> None:
    _have(monkeypatch, V3, "small.en", runtime=False)
    transcriber_module._NANO_LOGGED.clear()
    with caplog.at_level("WARNING"):
        assert resolve_model(_nano()) == V3
        assert resolve_model(_nano()) == V3  # said once, not on every look
    said = [r.getMessage() for r in caplog.records if NANO in r.getMessage()]
    assert len(said) == 1 and "runtime" in said[0] and V3 in said[0]
    _have(monkeypatch, "small.en", runtime=False)
    assert resolve_model(_nano()) == "small.en"  # no v3 either: Whisper


def test_nano_failing_to_load_hands_over_to_v3_then_whisper(monkeypatch, fake_v3, caplog) -> None:
    _have(monkeypatch, V3, NANO, "small.en")

    def broken(self) -> None:
        raise TranscriptionError("Cohere Transcribe 2 Nano could not load: out of memory")

    monkeypatch.setattr(nano.NanoTranscriber, "load", broken)
    engine = make_transcriber(_nano(), fallback=True)
    with caplog.at_level("ERROR"):
        engine.load()
    assert isinstance(engine.engine, FakeV3) and engine.engine.config.model == V3
    assert engine.config.model == V3
    assert any(f"{NANO} could not load; using {V3}" in r.getMessage() for r in caplog.records)
    # v3 failing as well: Whisper.
    FakeV3.fail = True
    engine = make_transcriber(_nano(), fallback=True)
    monkeypatch.setattr(transcriber_module.Transcriber, "load", lambda self: None)
    engine.load()
    assert isinstance(engine.engine, transcriber_module.Transcriber)
    assert engine.config.model == "small.en"


def test_the_real_engine_without_its_runtime_says_why_and_v3_takes_over(
    monkeypatch, fake_v3
) -> None:
    _have(monkeypatch, V3, NANO, "small.en")
    engine = make_transcriber(_nano(), fallback=True)  # resolved while it looked available
    monkeypatch.setattr(nano, "runtime_installed", lambda: False)
    with pytest.raises(TranscriptionError, match="runtime isn’t installed"):
        nano.NanoTranscriber(_nano()).load()
    engine.load()
    assert engine.config.model == V3


# --- the policy on each piece ----------------------------------------------------------------


class ScriptedNano(nano.NanoTranscriber):
    """The real engine and policy, with the worker's replies scripted (no process)."""

    def __init__(self, texts: list[str], config: TranscriptionConfig | None = None) -> None:
        super().__init__(config or _nano())
        self.texts = list(texts)
        self.heard: list[int] = []
        self.warm = True

    @property
    def loaded(self) -> bool:  # type: ignore[override]
        return self.warm

    def load(self) -> None:
        if not self.warm:
            self.warm = True
            self._count(cold=True, worker_start_ms=1500.0)

    def _recognise(self, samples) -> str:
        self.heard.append(len(samples))
        self._count(nano_ms=100.0, peak_bytes=900_000_000)
        return self.texts.pop(0).strip()  # as the worker replies


def _speech(seconds: float, seed: int = 1) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return (0.1 * rng.standard_normal(int(seconds * SR))).astype(np.float32)


LOOP = "and then we went to the " * 12


def test_v3_is_loaded_only_when_a_loop_is_found(fake_v3) -> None:
    engine = ScriptedNano(["We will fine tune it for twenty four hours."])
    segments = engine.transcribe_samples(_speech(4))
    assert [text for *_t, text in segments] == ["We will fine-tune it for 24 hours."]
    assert fake_v3.made == []  # never loaded, never kept beside Nano
    stats = engine.take_stats()
    assert stats["fallbacks"] == 0 and stats["v3_load_ms"] is None
    assert stats["formatter"] == 2 and stats["formatter_rules"] == {"H": 1, "N1": 1}


def test_a_looping_piece_is_transcribed_by_v3_whole_then_formatted(fake_v3) -> None:
    engine = ScriptedNano(["So the remote " + "b " * 100])
    segments = engine.transcribe_samples(_speech(6))
    # v3's text used whole, and the formatter after it ("twenty four" -> "24").
    assert [text for *_t, text in segments] == ["about 24 hours"]
    assert len(fake_v3.made) == 1
    v3 = fake_v3.made[0]
    assert v3.config.model == V3 and v3.heard == [6 * SR]
    assert v3.closed is True  # let go once the piece is transcribed
    stats = engine.take_stats()
    assert stats["fallbacks"] == 1 and stats["fallback_failures"] == 0
    assert stats["v3_load_ms"] is not None and stats["fallback_ms"] >= 0
    assert stats["loop_triggers"]["T1"] == 1  # one word over and over
    assert stats["formatter"] == 1


def test_only_the_looping_piece_goes_to_v3(fake_v3) -> None:
    audio = _speech(60, seed=4)
    for second in range(10, 60, 10):  # pauses to cut at
        audio[second * SR : second * SR + SR // 2] = 0.0
    cuts = nano.pieces(audio)
    assert len(cuts) >= 3
    texts = ["first piece."] * len(cuts)
    texts[1] = "We should " + LOOP
    engine = ScriptedNano(texts)
    segments = engine.transcribe_samples(audio)
    assert [text for *_t, text in segments][1] == "about 24 hours"
    assert [text for *_t, text in segments][0] == "first piece."
    assert len(fake_v3.made) == 1 and fake_v3.made[0].heard == [cuts[1][1] - cuts[1][0]]
    assert engine.take_stats()["loop_triggers"] == {"T2": 1}


def test_a_v3_that_fails_leaves_nanos_text_as_run_11_did(fake_v3) -> None:
    fake_v3.fail = True
    text = "So the remote " + "b " * 100
    engine = ScriptedNano([text])
    segments = engine.transcribe_samples(_speech(6))
    assert segments[0][2] == text.strip()
    stats = engine.take_stats()
    assert stats["fallbacks"] == 1 and stats["fallback_failures"] == 1


def test_no_words_are_kept_in_what_a_dictation_cost(fake_v3) -> None:
    words = "Fritter deployed eighteen staging nodes in Melbourne yesterday"
    engine = ScriptedNano([words, "Zanzibar " * 40])
    fake_v3.text = "quokka marmalade twenty four"
    engine.transcribe_samples(_speech(5))
    engine.transcribe_samples(_speech(5, seed=2))
    stats = engine.take_stats()
    dumped = json.dumps(stats).lower()
    for word in {*words.lower().split(), "zanzibar", "quokka", "marmalade", "18", "24"}:
        assert word not in dumped
    assert set(stats) == {
        "candidate",
        "audio_seconds",
        "calls",
        "pieces",
        "nano_ms",
        "fallbacks",
        "fallback_ms",
        "fallback_failures",
        "v3_load_ms",
        "formatter",
        "formatter_rules",
        "loop_triggers",
        "worker_cold",
        "worker_start_ms",
        "peak_mb",
    }
    for value in stats.values():
        assert isinstance(value, int | float | bool | dict | type(None)) or value == "c1-mem"
    assert stats["calls"] == 2 and stats["pieces"] == 2 and stats["audio_seconds"] == 10.0
    assert stats["nano_ms"] == 200.0 and stats["peak_mb"] == 900
    assert engine.take_stats() is None  # taken: counting starts afresh


def test_a_cold_worker_is_counted_for_the_dictation_that_waited() -> None:
    engine = ScriptedNano(["hello there."])
    engine.warm = False
    engine.reset_stats()
    engine.transcribe_samples(_speech(2))
    stats = engine.take_stats()
    assert stats["worker_cold"] is True and stats["worker_start_ms"] == 1500.0
    engine.texts.append("again.")
    engine.reset_stats()
    engine.transcribe_samples(_speech(2))
    assert engine.take_stats()["worker_cold"] is False


def test_pieces_are_run_11s_cut() -> None:
    assert nano.pieces(np.zeros(0, dtype=np.float32)) == []
    assert nano.pieces(np.zeros(10 * SR, dtype=np.float32)) == [(0, 10 * SR)]  # short: kept
    audio = _speech(70, seed=7)
    for second in range(7, 70, 7):
        audio[second * SR : second * SR + SR // 2] = 0.0
    planned = [(p.start, p.end) for p in chunks.plan(audio, 25.0, overlap=False)]
    assert nano.pieces(audio) == planned
    # A silent stretch of long audio is dropped, as in Run 11.
    audio[30 * SR : 70 * SR] = 0.0
    planned = [(p.start, p.end) for p in chunks.plan(audio, 25.0, overlap=False)]
    silent = [p for p in planned if chunks.silent(audio[p[0] : p[1]])]
    assert silent
    assert nano.pieces(audio) == [p for p in planned if p not in silent]


def test_the_policy_is_c1_with_run_11s_thresholds() -> None:
    assert nano_policy.NAME == "c1" and nano.CANDIDATE == "c1-mem"
    assert nano_policy.thresholds() == {
        "word_run": 12,
        "phrase_reps": 6,
        "phrase_words": 24,
        "chars_per_s": 45,
        "min_chars": 150,
        "long_token": 30,
    }
    licence = Path(nano_policy.__file__).parent / "c1" / "WORDNET-LICENSE"
    assert "WordNet 3.0 Copyright 2006 by Princeton University" in licence.read_text()


# Run 11's development checks for the loop check (synthetic text only).
LOOPS = {
    "single-token ~200 chars": "So the remote " + "b " * 100,
    "single-token glued": "and then " + "b" * 200,
    "multiword loop": "We should " + LOOP,
    "two-word loop": "okay " + "thank you " * 20,
}
REAL_REPETITION = [
    "no no no no no no no no",
    "very very very very very very very very very very good",
    "S M I T H S M I T H",
    "one two three four five six seven eight nine ten eleven twelve",
]


@pytest.mark.parametrize("name", sorted(LOOPS))
def test_the_loop_check_catches_loops(name) -> None:
    assert nano_policy.check(LOOPS[name], 25.0) is not None


@pytest.mark.parametrize("text", REAL_REPETITION)
def test_the_loop_check_leaves_real_repetition(text) -> None:
    assert nano_policy.check(text, max(2.0, len(text) / 15)) is None


# Run 11's development checks for the formatter (written by hand).
FORMAT_CASES = [
    ("We will fine tune the model tonight.", "We will fine-tune the model tonight."),
    ("Use the built in microphone.", "Use the built-in microphone."),
    ("It cost two thousand dollars in total.", "It cost $2,000 in total."),
    ("about fifteen percent of users", "about 15% of users"),
    ("keep each one to two GB of RAM", "keep each one to 2 GB of RAM"),
    ("it waited twenty four hours", "it waited 24 hours"),
    ("version two point five ships today", "version 2.5 ships today"),
    ("one hundred and five tickets", "105 tickets"),
    ("it has three hundred forty thousand rows", "it has 340,000 rows"),
    ("a long term plan", "a long-term plan"),
    ("It was built in 2020.", "It was built in 2020."),
    ("In the long term, it pays off.", "In the long term, it pays off."),
    ("call me at ten thirty", "call me at ten thirty"),
    ("back in twenty twenty", "back in twenty twenty"),
    ("the twenty first century", "the twenty first century"),
    ("a hundred times better", "a hundred times better"),
    ("dial zero seven", "dial zero seven"),
    ("five minute break", "five minute break"),
    ("it fits on one GPU", "it fits on one GPU"),
    ("Wire TEN VAD into the loop", "Wire TEN VAD into the loop"),
    ("ninety-nine point nine percent uptime", "99.9% uptime"),
    ("To do this, run it.", "To do this, run it."),
    ("Fine tune it.", "Fine-tune it."),
]


@pytest.mark.parametrize(("spoken", "written"), FORMAT_CASES)
def test_the_formatter_restores_only_what_it_may(spoken, written) -> None:
    assert nano_policy.format_text(spoken)[0] == written


# --- the worker ------------------------------------------------------------------------------


class _Echo:
    def __init__(self) -> None:
        self.released = 0

    def transcribe(self, samples):
        if len(samples) == 3:
            raise ValueError("too short")
        return f"heard {len(samples)} samples"

    def release(self) -> None:
        self.released += 1

    def peak(self):
        return 1234


def test_the_worker_answers_each_request_and_clears_mlxs_cache_after_every_one() -> None:
    requests = io.BytesIO(
        json.dumps({"op": "transcribe", "samples": 5}).encode()
        + b"\n"
        + np.arange(5, dtype="<f4").tobytes()
        + b"not json\n"
        + json.dumps({"op": "transcribe", "samples": 3}).encode()
        + b"\n"
        + np.zeros(3, dtype="<f4").tobytes()
        + b'{"op": "quit"}\n'
        + b'{"op": "transcribe", "samples": 1}\n'
    )
    replies = io.StringIO()
    model = _Echo()
    nano_worker.serve(model, requests, replies)
    lines = [json.loads(line) for line in replies.getvalue().splitlines()]
    assert lines == [
        {"text": "heard 5 samples", "peak_bytes": 1234},
        {"error": "not a request"},
        {"error": "ValueError: too short"},
    ]
    assert model.released == 2  # after each transcription, failed or not


FAKE_WORKER = """
import os, sys
sys.path.insert(0, {src!r})
from talkies import nano_worker

class Model:
    def transcribe(self, samples):
        seconds = round(len(samples) / 16000)
        if seconds == 7:
            return "So the remote " + "b " * 100
        return "it took twenty four hours, {{}} s".format(seconds)
    def release(self):
        pass
    def peak(self):
        return 1_500_000_000

replies = os.fdopen(os.dup(1), "w", encoding="utf-8")
os.dup2(2, 1)
sys.stdout = sys.stderr
print("noise from a library")
if "--fail" in sys.argv:
    print("RuntimeError: [metal] out of memory", file=sys.stderr)
    sys.exit(3)
nano_worker.reply(replies, {{"ready": True, "device": "gpu", "mlx": "0.32.5",
                            "mlx_audio": "0.6.10"}})
nano_worker.serve(Model(), sys.stdin.buffer, replies)
"""


def _worker(tmp_path, monkeypatch, *extra: str) -> nano.NanoTranscriber:
    script = tmp_path / "fake_nano_worker.py"
    script.write_text(FAKE_WORKER.format(src=str(Path(nano.__file__).parents[1])))
    weights = tmp_path / "weights"
    weights.mkdir()
    for name in nano.FILES:
        (weights / name).write_text("{}")
    monkeypatch.setattr(nano, "unsupported", lambda: None)
    monkeypatch.setenv("TALKIES_NANO_PYTHON", sys.executable)
    monkeypatch.setenv("TALKIES_NANO_MODEL", str(weights))
    monkeypatch.setattr(nano, "worker_script", lambda: script)
    if extra:
        original = nano.subprocess.Popen

        def popen(command, **options):
            return original([*command, *extra], **options)

        monkeypatch.setattr(nano.subprocess, "Popen", popen)
    return nano.NanoTranscriber(_nano())


def test_transcribing_through_the_worker_process(tmp_path, monkeypatch, fake_v3) -> None:
    engine = _worker(tmp_path, monkeypatch)
    try:
        assert engine.loaded is False and nano.available()
        engine.reset_stats()
        segments = engine.transcribe_samples(_speech(5))
        assert [text for *_t, text in segments] == ["it took 24 hours, 5 s"]
        assert engine.loaded and fake_v3.made == []
        stats = engine.take_stats()
        assert stats["worker_cold"] is True and stats["worker_start_ms"] > 0
        assert stats["nano_ms"] > 0 and stats["peak_mb"] == 1500
        # A piece the fake worker loops on: v3 takes it, the formatter after.
        engine.reset_stats()
        assert [t for *_x, t in engine.transcribe_samples(_speech(7))] == ["about 24 hours"]
        stats = engine.take_stats()
        assert stats["worker_cold"] is False and stats["fallbacks"] == 1
        wav = tmp_path / "clip.wav"
        with wave.open(str(wav), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(SR)
            out.writeframes((_speech(3) * 32767).astype("<i2").tobytes())
        text, metadata = engine.transcribe(wav)
        assert text == "it took 24 hours, 3 s"
        assert metadata["model"] == NANO and metadata["backend"] == "mlx/gpu"
        assert engine.runtime_identity()["runtime"] == "mlx-audio 0.6.10 (mlx 0.32.5)"
    finally:
        engine.close()
    assert engine.loaded is False


def test_a_worker_that_fails_to_load_says_why(tmp_path, monkeypatch) -> None:
    engine = _worker(tmp_path, monkeypatch, "--fail")
    with pytest.raises(TranscriptionError, match="out of memory"):
        engine.load()
    assert engine.loaded is False


# --- where it runs ---------------------------------------------------------------------------


def test_it_runs_on_apple_silicon_only(monkeypatch) -> None:
    import platform

    def computer(system, machine, release=""):
        monkeypatch.setattr(sys, "platform", system)
        monkeypatch.setattr(platform, "machine", lambda: machine)
        monkeypatch.setattr(platform, "mac_ver", lambda: (release, ("", "", ""), ""))
        return REAL_UNSUPPORTED()

    assert computer("darwin", "arm64", "15.4") is None
    assert computer("darwin", "arm64", "13.6") == f"{nano.LABEL} needs macOS 14 or later"
    assert "Apple silicon" in computer("darwin", "x86_64", "15.0")
    assert "Linux" in computer("linux", "x86_64")
    assert "Linux" in computer("linux", "aarch64")


# --- the runtime, and download-model ------------------------------------------------------------


def _fake_uv(monkeypatch, tmp_path) -> list[list[str]]:
    from talkies import qwen

    ran: list[list[str]] = []

    def run(command, **_options):
        ran.append(command)
        if command[1] == "venv":
            (Path(command[-1]) / "bin").mkdir(parents=True)
            (Path(command[-1]) / "bin" / "python").write_text("")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(qwen, "find_uv", lambda: "/fake/uv")
    monkeypatch.setattr(nano.subprocess, "run", run)
    monkeypatch.setattr(nano, "runtime_dir", lambda: tmp_path / "runtimes" / "nano")
    monkeypatch.setattr(nano, "unsupported", lambda: None)
    return ran


def test_the_runtime_is_mlx_audio_at_run_11s_versions_on_python_3_12(tmp_path, monkeypatch):
    ran = _fake_uv(monkeypatch, tmp_path)
    folder = nano.install_runtime()
    staging = str(folder.with_name("nano.partial"))
    assert ran[0][ran[0].index("--python") + 1] == "3.12"
    assert ran[1][-len(nano.RUNTIME_REQUIREMENTS) :] == list(nano.RUNTIME_REQUIREMENTS)
    assert {"mlx==0.32.5", "mlx-audio==0.6.10"} <= set(nano.RUNTIME_REQUIREMENTS)
    assert all("==" in requirement for requirement in nano.RUNTIME_REQUIREMENTS)
    assert ran[2] == [f"{staging}/bin/python", "-I", "-c", "import mlx.core, mlx_audio.stt.utils"]
    assert nano.runtime_installed() is True
    count = len(ran)
    nano.install_runtime()
    assert len(ran) == count  # installed: nothing run again


def test_where_it_cant_run_the_install_says_why(monkeypatch) -> None:
    monkeypatch.setattr(nano, "unsupported", lambda: "isn’t available on Linux yet")
    with pytest.raises(RuntimeError, match="Linux"):
        nano.install_runtime()


def test_fetch_installs_the_runtime_then_the_pinned_weights(tmp_path, monkeypatch) -> None:
    steps: list[str] = []
    monkeypatch.setattr(nano, "runtime_installed", lambda: False)
    monkeypatch.setattr(nano, "install_runtime", lambda **_kw: steps.append("runtime"))
    monkeypatch.setattr(
        nano,
        "model_path",
        lambda offline=True, **_kw: steps.append(f"weights {offline}") or tmp_path,
    )
    assert speech_model.fetch(NANO) == tmp_path
    assert steps == ["runtime", "weights False"]


def test_download_model_says_experimental_and_installs_the_runtime(monkeypatch, capsys) -> None:
    from talkies import cli

    monkeypatch.setattr(nano, "unsupported", lambda: None)
    monkeypatch.setattr(nano, "runtime_installed", lambda: False)
    monkeypatch.setattr(parakeet, "available", lambda _name: True)
    monkeypatch.setattr(speech_model, "local_path", lambda _name: None)
    fetched = []
    monkeypatch.setattr(
        speech_model, "fetch", lambda name, **kw: fetched.append((name, kw)) or Path("/ready")
    )
    assert cli._download_model(NANO) == 0
    assert fetched == [(NANO, {"terminal": True})]
    out = capsys.readouterr().out
    assert "experimental" in out and "runtime (MLX" in out and f'model = "{NANO}"' in out

    def unsupported(_name, **_kw):
        raise RuntimeError(f"{nano.LABEL} isn’t available on Linux yet")

    monkeypatch.setattr(speech_model, "fetch", unsupported)
    assert cli._download_model(NANO) == 1
    assert "Linux" in capsys.readouterr().err


def test_weights_cut_short_are_not_here(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(nano, "model_path", lambda offline=True, **_kw: tmp_path)
    for name in nano.FILES[:-1]:
        (tmp_path / name).write_text("{}")
    assert nano.weights_here() is False
    (tmp_path / "model.safetensors").write_bytes(b"0")
    assert nano.weights_here() is True


# --- what a dictation cost, beside its timing ---------------------------------------------------


class Recorder:
    """A recorder that leaves a real 16 kHz WAV of two seconds of noise."""

    def __init__(self) -> None:
        self.path: Path | None = None

    def start(self, path: Path, *, include_system_audio: bool = False) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(SR)
            out.writeframes((_speech(2) * 32767).astype("<i2").tobytes())
        self.path = path

    def stop(self) -> Path:
        assert self.path is not None
        return self.path


def test_each_dictation_keeps_nanos_numbers_beside_its_timing(tmp_path, monkeypatch, caplog):
    from test_service import service

    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(daemon, "publish", lambda _event: None)
    monkeypatch.setattr(instance, "warm_model_in_background", lambda: None)
    instance.config.behavior.live_transcription = False
    instance.recorder = Recorder()
    engine = ScriptedNano(["Ship it in twenty four hours.", "Fine tune it."])
    engine.warm = False  # the first dictation waits for the worker
    instance.transcriber = engine
    with caplog.at_level("INFO"):
        first = instance.handle({"command": "toggle", "mode": "dictation", "request_time": 1.0})
        first = instance.handle({"command": "toggle", "mode": "dictation", "request_time": 2.0})
    assert first["text"] == "Ship it in 24 hours."
    metadata = json.loads(instance.store.get(first["transcript_id"])["metadata_json"])
    assert metadata["timing"]["total"] >= metadata["timing"]["transcribe"] >= 0
    stats = metadata["nano"]
    assert stats["worker_cold"] is True and stats["pieces"] == 1 and stats["calls"] == 1
    assert stats["formatter"] == 1 and stats["fallbacks"] == 0 and stats["audio_seconds"] == 2.0
    assert "ship" not in json.dumps(stats).lower()
    logged = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Nano")]
    assert logged and "worker cold" in logged[0] and "Ship" not in logged[0]
    instance.handle({"command": "toggle", "mode": "dictation", "request_time": 3.0})
    second = instance.handle({"command": "toggle", "mode": "dictation", "request_time": 4.0})
    stats = json.loads(instance.store.get(second["transcript_id"])["metadata_json"])["nano"]
    assert stats["worker_cold"] is False and stats["calls"] == 1


def test_other_models_keep_no_such_numbers(tmp_path, monkeypatch) -> None:
    from test_service import service

    instance = service(tmp_path, monkeypatch)
    finished = None
    for request_time in (1.0, 2.0):
        finished = instance.handle(
            {"command": "toggle", "mode": "dictation", "request_time": request_time}
        )
    metadata = json.loads(instance.store.get(finished["transcript_id"])["metadata_json"])
    assert "timing" in metadata and "nano" not in metadata


def test_an_idle_nano_is_let_go_like_any_model(tmp_path, monkeypatch) -> None:
    from test_service import service

    instance = service(tmp_path, monkeypatch)
    instance.config.transcription.model_idle_timeout_seconds = 1800
    engine = ScriptedNano([])
    instance.transcriber = engine
    later = instance._last_model_activity + 1801
    assert instance.should_release_model(now=later) is True  # worker up: let go when idle
    engine.warm = False
    assert instance.should_release_model(now=later) is False  # nothing loaded, nothing to free
    engine.warm = True
    instance.config.transcription.model_idle_timeout_seconds = 0
    assert instance.should_release_model(now=later) is False  # 0 keeps it warm
