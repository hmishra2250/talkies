"""Qwen3-ASR for Hindi and Hinglish: where Settings offers and suggests it, its runtime's
install, the worker process and its protocol, long audio, and English left as it was.

No PyTorch here: the worker's model is a fake, run in a real process with this Python.
"""

from __future__ import annotations

import io
import json
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from talkies import parakeet, qwen, qwen_worker, speech_model, transcriber
from talkies.config import TranscriptionConfig
from talkies.transcriber import (
    AUTO_LANGUAGE,
    ModelUnavailableError,
    ParakeetOrWhisper,
    TranscriptionError,
    candidates,
    make_transcriber,
    resolve_model,
)

REAL_HINDI_DETECTED = qwen.hindi_detected
REAL_UNSUPPORTED = qwen.unsupported
V3 = parakeet.DEFAULT
QWEN = qwen.MODEL
SR = qwen.SAMPLE_RATE


def _have(monkeypatch, *names: str, runtime: bool = False) -> None:
    """These models are downloaded, no others; Qwen's runtime installed or not."""

    monkeypatch.setattr(speech_model, "on_disk", lambda name: name in names)
    monkeypatch.setattr(speech_model, "whisper_installed", lambda name: name in names)
    monkeypatch.setattr(transcriber, "whisper_installed", lambda name: name in names)
    monkeypatch.setattr(parakeet, "runtime_installed", lambda: True)
    monkeypatch.setattr(parakeet, "use_mlx", lambda: True)
    monkeypatch.setattr(parakeet, "available", lambda name: name in names)
    monkeypatch.setattr(qwen, "runtime_installed", lambda: runtime)
    monkeypatch.setattr(qwen, "available", lambda name=QWEN: name in names)
    monkeypatch.setattr(transcriber, "nvidia_gpu", lambda _config: False)


# --- English and "auto" are unchanged -------------------------------------------------------------


def test_auto_never_picks_qwen_for_any_language(monkeypatch) -> None:
    _have(monkeypatch, V3, QWEN, "small", runtime=True)
    assert candidates(TranscriptionConfig()) == [V3, parakeet.PREVIOUS, "small.en"]
    assert resolve_model(TranscriptionConfig()) == V3
    assert resolve_model(TranscriptionConfig(language=AUTO_LANGUAGE)) == V3
    # Hindi with "auto" stays on Whisper small, as before: nobody's model changes by itself.
    assert candidates(TranscriptionConfig(language="hi")) == ["small"]
    assert resolve_model(TranscriptionConfig(language="hi")) == "small"


def test_english_model_choices_dont_offer_qwen(monkeypatch) -> None:
    _have(monkeypatch, V3)
    values = [choice["value"] for choice in speech_model.model_choices(TranscriptionConfig())]
    assert QWEN not in values
    auto = TranscriptionConfig(language=AUTO_LANGUAGE)
    assert QWEN not in [choice["value"] for choice in speech_model.model_choices(auto)]


# --- by name ----------------------------------------------------------------------------------


def test_qwen_by_name_has_whisper_behind_it(monkeypatch) -> None:
    config = TranscriptionConfig(model=QWEN, language="hi")
    _have(monkeypatch, "small")
    assert candidates(config) == [QWEN, "small"]
    assert resolve_model(config) == "small"  # not downloaded yet: Whisper stands in
    _have(monkeypatch, "small", QWEN, runtime=True)
    assert resolve_model(config) == QWEN
    engine = make_transcriber(config, fallback=True)
    assert isinstance(engine, ParakeetOrWhisper)
    assert isinstance(engine.engine, qwen.QwenTranscriber)
    assert isinstance(make_transcriber(config), qwen.QwenTranscriber)


def test_strict_qwen_is_qwen_or_an_error(monkeypatch) -> None:
    config = TranscriptionConfig(model=QWEN, language="hi")
    _have(monkeypatch, "small")
    with pytest.raises(ModelUnavailableError, match="runtime is not installed"):
        resolve_model(config, strict=True)
    monkeypatch.setattr(qwen, "runtime_installed", lambda: True)
    monkeypatch.setattr(qwen, "weights_here", lambda: False)
    with pytest.raises(ModelUnavailableError, match="not downloaded"):
        resolve_model(config, strict=True)
    monkeypatch.setattr(qwen, "weights_here", lambda: True)
    assert resolve_model(config, strict=True) == QWEN


def test_installed_models_list_qwen_once_it_is_here(monkeypatch) -> None:
    _have(monkeypatch, V3, QWEN, runtime=True)
    assert QWEN in transcriber.installed_models()


# --- Settings ---------------------------------------------------------------------------------


def test_hindi_suggests_qwen_in_the_model_picker(monkeypatch) -> None:
    _have(monkeypatch, V3)
    choices = {
        choice["value"]: choice
        for choice in speech_model.model_choices(TranscriptionConfig(language="hi"))
    }
    assert choices[QWEN] == {
        "value": QWEN,
        "label": "Qwen3-ASR",
        "description": "Hindi and English, also mixed in one sentence. Installs PyTorch with it",
        "downloaded": False,
        "size": qwen.WEIGHTS_BYTES + qwen.runtime_bytes(),
        "speaks": True,
        "note": "Hindi + English, Hinglish",
        "suggested": True,
    }
    assert not any(choice.get("suggested") for value, choice in choices.items() if value != QWEN)
    assert choices[V3]["speaks"] is False  # Parakeet doesn't know Hindi


def test_auto_offers_qwen_where_hindi_is_one_of_the_computers_languages(monkeypatch) -> None:
    _have(monkeypatch, V3)
    monkeypatch.setattr(qwen, "hindi_detected", lambda: True)
    choices = {
        choice["value"]: choice
        for choice in speech_model.model_choices(TranscriptionConfig(language=AUTO_LANGUAGE))
    }
    assert choices[QWEN]["speaks"] is True
    assert "suggested" not in choices[QWEN]  # suggested for Hindi chosen, not for Auto


def test_qwen_stays_offered_once_chosen(monkeypatch) -> None:
    _have(monkeypatch, V3, QWEN, runtime=True)
    config = TranscriptionConfig(model=QWEN, language="en")
    choices = {choice["value"]: choice for choice in speech_model.model_choices(config)}
    assert choices[QWEN]["speaks"] is True and choices[QWEN]["downloaded"] is True
    assert speech_model.model_speaks(QWEN, "de") is False
    assert speech_model.model_speaks(QWEN, "hi-IN") is True


def test_choosing_hindi_chooses_qwen_and_offers_its_download(monkeypatch) -> None:
    _have(monkeypatch, V3)
    hindi = next(
        choice
        for choice in speech_model.language_choices(TranscriptionConfig())
        if choice["value"] == "hi"
    )
    assert hindi["model"] == QWEN and hindi["ready"] is False and hindi["needs"] == "Qwen3-ASR"
    _have(monkeypatch, V3, QWEN, runtime=True)
    hindi = next(
        choice
        for choice in speech_model.language_choices(TranscriptionConfig())
        if choice["value"] == "hi"
    )
    assert hindi == {
        "value": "hi",
        "label": "Hindi",
        "ready": True,
        "model": QWEN,
        "uses": "Qwen3-ASR",
    }


def test_a_whisper_for_hindi_already_here_is_still_used_without_a_download(monkeypatch) -> None:
    _have(monkeypatch, V3, "large-v3-turbo")
    hindi = next(
        choice
        for choice in speech_model.language_choices(TranscriptionConfig())
        if choice["value"] == "hi"
    )
    assert hindi["model"] == "whisper:large-v3-turbo" and hindi["ready"] is True


def test_the_wanted_model_and_the_download_follow_qwen(monkeypatch) -> None:
    _have(monkeypatch, "small")
    config = TranscriptionConfig(model=QWEN, language="hi")
    assert speech_model.wanted(config) == QWEN
    assert speech_model.upgrade(config) == QWEN  # Whisper small stands in meanwhile
    assert speech_model.source(QWEN) == (qwen.REPO, qwen.FILES)
    assert speech_model.revision(qwen.REPO) == qwen.REVISION
    assert speech_model.label(QWEN) == speech_model.version_label(QWEN) == "Qwen3-ASR"
    assert "Qwen3-ASR" in speech_model.missing_message(config)


def test_hindi_detected_reads_the_locale(monkeypatch) -> None:
    for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    detect = REAL_HINDI_DETECTED.__wrapped__
    monkeypatch.setenv("LANG", "en_IN.UTF-8")
    assert detect() is False
    monkeypatch.setenv("LANGUAGE", "en_GB:hi_IN")
    assert detect() is True


# --- the runtime ------------------------------------------------------------------------------


def test_runtime_is_installed_only_with_the_packages_asked_for(tmp_path, monkeypatch) -> None:
    folder = tmp_path / "rt"
    monkeypatch.setattr(qwen, "runtime_dir", lambda: folder)
    assert qwen.runtime_installed() is False
    (folder / "bin").mkdir(parents=True)
    (folder / "bin" / "python").write_text("")
    marker = folder / qwen.RUNTIME_MARKER
    marker.write_text(json.dumps({"requirements": ["torch==1.0"]}))
    assert qwen.runtime_installed() is False  # an older Talkies' runtime
    marker.write_text(json.dumps({"requirements": qwen._requirements()}))
    assert qwen.runtime_installed() is True
    monkeypatch.setenv("TALKIES_QWEN_PYTHON", str(tmp_path / "missing"))
    assert qwen.runtime_installed() is False


def _fake_uv(monkeypatch, tmp_path, *, fail_at: str | None = None) -> list[list[str]]:
    ran: list[list[str]] = []

    class Done:
        def __init__(self, code: int) -> None:
            self.returncode, self.stdout, self.stderr = code, "", "error: no wheel for you\n"

    def run(command, **_options):
        ran.append(command)
        if command[1] == "venv":
            (Path(command[-1]) / "bin").mkdir(parents=True)
            (Path(command[-1]) / "bin" / "python").write_text("")
        if fail_at and fail_at in command:
            return Done(1)
        return Done(0)

    monkeypatch.setattr(qwen, "find_uv", lambda: "/fake/uv")
    monkeypatch.setattr(qwen.subprocess, "run", run)
    monkeypatch.setattr(qwen, "runtime_dir", lambda: tmp_path / "runtimes" / "qwen3-asr")
    return ran


def test_installing_the_runtime_builds_its_own_environment(tmp_path, monkeypatch) -> None:
    ran = _fake_uv(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "platform", "darwin")
    folder = qwen.install_runtime()
    assert folder == tmp_path / "runtimes" / "qwen3-asr"
    staging = str(folder.with_name("qwen3-asr.partial"))
    assert ran[0][:4] == ["/fake/uv", "venv", "--quiet", "--relocatable"]
    assert ran[1][-len(qwen.RUNTIME_REQUIREMENTS) :] == list(qwen.RUNTIME_REQUIREMENTS)
    assert "--torch-backend" not in ran[1]
    assert ran[2][-2:] == ["--no-deps", qwen.RUNTIME_PACKAGE]
    assert ran[3] == [f"{staging}/bin/python", "-I", "-c", "import qwen_asr, torch"]
    assert qwen.runtime_installed() is True
    assert not Path(staging).exists()


def test_linux_lets_uv_pick_pytorchs_cpu_or_cuda_build(tmp_path, monkeypatch) -> None:
    ran = _fake_uv(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "platform", "linux")
    qwen.install_runtime()
    assert ran[1][ran[1].index("--torch-backend") + 1] == "auto"


def test_a_failed_install_leaves_the_old_runtime_and_says_why(tmp_path, monkeypatch) -> None:
    ran = _fake_uv(monkeypatch, tmp_path, fail_at="--no-deps")
    old = tmp_path / "runtimes" / "qwen3-asr"
    old.mkdir(parents=True)
    (old / "keep").write_text("old")
    with pytest.raises(RuntimeError, match="no wheel for you"):
        qwen.install_runtime()
    assert (old / "keep").exists()
    assert not old.with_name("qwen3-asr.partial").exists()
    assert len(ran) == 3


def test_without_uv_the_install_says_what_to_do(monkeypatch) -> None:
    monkeypatch.setattr(qwen, "find_uv", lambda: None)
    with pytest.raises(RuntimeError, match="needs uv"):
        qwen.install_runtime()


def test_fetch_installs_the_runtime_then_the_weights(tmp_path, monkeypatch) -> None:
    steps: list[str] = []
    monkeypatch.setattr(qwen, "runtime_installed", lambda: False)
    monkeypatch.setattr(qwen, "install_runtime", lambda **_kw: steps.append("runtime"))
    monkeypatch.setattr(
        qwen, "model_path", lambda offline=True: steps.append(f"weights {offline}") or tmp_path
    )
    assert speech_model.fetch(QWEN) == tmp_path
    assert steps == ["runtime", "weights False"]
    steps.clear()
    monkeypatch.setattr(qwen, "runtime_installed", lambda: True)
    speech_model.fetch(QWEN)
    assert steps == ["weights False"]


# --- long audio and text ----------------------------------------------------------------------


def test_short_audio_is_one_piece_and_long_audio_is_cut_in_pauses_keeping_every_sample() -> None:
    rng = np.random.default_rng(7)
    assert qwen.pieces(np.zeros(10 * SR, dtype=np.float32)) == [(0, 10 * SR)]
    # 70 s of "speech" (noise) with a half-second pause every 7 s.
    audio = (0.1 * rng.standard_normal(70 * SR)).astype(np.float32)
    for second in range(7, 70, 7):
        audio[second * SR : second * SR + SR // 2] = 0.0
    cuts = qwen.pieces(audio)
    assert cuts[0][0] == 0 and cuts[-1][1] == len(audio)
    assert all(a[1] == b[0] for a, b in zip(cuts, cuts[1:], strict=False))  # nothing dropped
    assert all(end - start <= 25 * SR for start, end in cuts)
    for _start, end in cuts[:-1]:
        assert audio[end - 100 : end + 100].std() == 0.0  # each cut is in a pause


def test_a_reply_that_is_only_a_hesitation_sound_is_no_speech() -> None:
    assert qwen.clean("嗯。") == ""
    assert qwen.clean(" 呃, 嗯 ") == ""
    assert qwen.clean("हाँ, कल meeting है।") == "हाँ, कल meeting है।"
    assert qwen.clean("OK.") == "OK."


def test_the_language_heard_most_is_reported_as_a_code() -> None:
    assert qwen.language_code(["Hindi", "Hindi,English", "English"]) == "hi"
    assert qwen.language_code(["English"]) == "en"
    assert qwen.language_code([]) is None


def test_it_is_offered_for_hindi_english_and_auto() -> None:
    assert qwen.speaks("hi") and qwen.speaks("en-IN") and qwen.speaks(AUTO_LANGUAGE)
    assert not qwen.speaks("de") and not qwen.speaks("")


# --- the worker -------------------------------------------------------------------------------


class _Echo:
    """A model that says how many samples it heard."""

    def transcribe(self, samples):
        if len(samples) == 3:
            raise ValueError("too short")
        return f"मैंने {len(samples)} samples सुने", "Hindi"


def test_the_worker_answers_each_request_then_stops_at_the_end_of_its_input() -> None:
    samples = np.arange(5, dtype="<f4")
    requests = io.BytesIO(
        json.dumps({"op": "transcribe", "samples": 5}).encode()
        + b"\n"
        + samples.tobytes()
        + b"not json\n"
        + json.dumps({"op": "transcribe", "samples": 3}).encode()
        + b"\n"
        + np.zeros(3, dtype="<f4").tobytes()
        + b'{"op": "quit"}\n'
        + b'{"op": "transcribe", "samples": 1}\n'
    )
    replies = io.StringIO()
    released = []
    qwen_worker.serve(_Echo(), requests, replies, lambda: released.append(1))
    lines = [json.loads(line) for line in replies.getvalue().splitlines()]
    assert lines == [
        {"text": "मैंने 5 samples सुने", "language": "Hindi"},
        {"error": "not a request"},
        {"error": "ValueError: too short"},
    ]
    assert len(released) == 2


def test_the_worker_picks_the_apple_gpu_in_float16_else_cuda_else_the_cpu() -> None:
    class Flag:
        def __init__(self, value):
            self.value = value

        def is_available(self):
            return self.value

    class Torch:
        float16, bfloat16, float32 = "f16", "bf16", "f32"

        def __init__(self, cuda, mps):
            self.cuda = Flag(cuda)
            self.cuda.is_bf16_supported = lambda: True
            self.backends = type("B", (), {"mps": Flag(mps)})()

    assert qwen_worker.pick_device(Torch(False, True), "auto") == ("mps", "f16")
    assert qwen_worker.pick_device(Torch(True, False), "auto") == ("cuda:0", "bf16")
    assert qwen_worker.pick_device(Torch(False, True), "cpu") == ("cpu", "f32")
    assert qwen_worker.pick_device(Torch(False, False), "cuda") == ("cpu", "f32")


FAKE_WORKER = """
import json, os, sys
sys.path.insert(0, {src!r})
from talkies import qwen_worker

class Model:
    def transcribe(self, samples):
        if len(samples) and float(samples.max()) == 0.0:
            return "嗯。", "Chinese"
        return "आज का standup {{}} s".format(round(len(samples) / 16000)), "Hindi,English"

replies = os.fdopen(os.dup(1), "w", encoding="utf-8")
os.dup2(2, 1)
sys.stdout = sys.stderr
print("noise from a library")  # goes to stderr, not into a reply
if "--fail" in sys.argv:
    print("RuntimeError: MPS backend out of memory", file=sys.stderr)
    sys.exit(3)
qwen_worker.reply(replies, {{"ready": True, "device": "mps", "precision": "float16",
                            "torch": "2.15.0", "qwen_asr": "0.0.6"}})
qwen_worker.serve(Model(), sys.stdin.buffer, replies)
"""


def _worker(tmp_path, monkeypatch, *extra: str) -> qwen.QwenTranscriber:
    script = tmp_path / "fake_worker.py"
    script.write_text(FAKE_WORKER.format(src=str(Path(qwen.__file__).parents[1])))
    monkeypatch.setenv("TALKIES_QWEN_PYTHON", sys.executable)
    monkeypatch.setattr(qwen, "worker_script", lambda: script)
    monkeypatch.setattr(qwen, "model_path", lambda offline=True: tmp_path)
    engine = qwen.QwenTranscriber(TranscriptionConfig(model=QWEN, language="hi"))
    if extra:
        original = qwen.subprocess.Popen

        def popen(command, **options):
            return original([*command, *extra], **options)

        monkeypatch.setattr(qwen.subprocess, "Popen", popen)
    return engine


def test_transcribing_through_the_worker_process(tmp_path, monkeypatch) -> None:
    engine = _worker(tmp_path, monkeypatch)
    rng = np.random.default_rng(3)
    speech = (0.1 * rng.standard_normal(40 * SR)).astype(np.float32)
    speech[20 * SR : 20 * SR + SR // 2] = 0.0
    try:
        assert engine.loaded is False
        engine.load()
        assert engine.loaded and engine.backend == "torch/mps-float16"
        segments = engine.transcribe_samples(speech)
        assert [text for _s, _e, text in segments] == ["आज का standup 20 s", "आज का standup 20 s"]
        assert segments[0][0] == 0.0 and segments[-1][1] == 40.0
        # A clip of silence: the worker's hesitation sound is no text.
        assert engine.transcribe_samples(np.zeros(SR, dtype=np.float32)) == []
        wav = tmp_path / "clip.wav"
        import wave

        with wave.open(str(wav), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(SR)
            out.writeframes((speech[: 5 * SR] * 32767).astype("<i2").tobytes())
        text, metadata = engine.transcribe(wav)
        assert text == "आज का standup 5 s"
        assert metadata["language"] == "hi" and metadata["model"] == QWEN
        assert engine.runtime_identity()["repository"] == qwen.REPO
    finally:
        engine.close()
    assert engine.loaded is False


def test_a_worker_that_fails_to_load_says_why(tmp_path, monkeypatch) -> None:
    engine = _worker(tmp_path, monkeypatch, "--fail")
    with pytest.raises(TranscriptionError, match="out of memory"):
        engine.load()
    assert engine.loaded is False


def test_no_runtime_says_how_to_get_it(monkeypatch) -> None:
    monkeypatch.setattr(qwen, "runtime_installed", lambda: False)
    engine = qwen.QwenTranscriber(replace(TranscriptionConfig(), model=QWEN))
    with pytest.raises(TranscriptionError, match="download-model qwen3-asr-0.6b"):
        engine.load()


def test_download_model_installs_the_runtime_or_says_why_not(monkeypatch, capsys) -> None:
    from talkies import cli

    monkeypatch.setattr(qwen, "runtime_installed", lambda: False)
    monkeypatch.setattr(speech_model, "local_path", lambda _name: Path("/weights"))
    fetched = []
    monkeypatch.setattr(
        speech_model, "fetch", lambda name, **kw: fetched.append((name, kw)) or Path("/ready")
    )
    assert cli._download_model(QWEN) == 0
    assert fetched == [(QWEN, {"terminal": True})]  # weights here, runtime not: still fetched
    assert "Installing Qwen3-ASR's runtime" in capsys.readouterr().out

    def no_uv(_name, **_kw):
        raise RuntimeError(qwen.NEEDS_UV)

    monkeypatch.setattr(speech_model, "fetch", no_uv)
    assert cli._download_model(QWEN) == 1
    assert "needs uv" in capsys.readouterr().err


# --- where it can't run, and what goes wrong -------------------------------------------------


def test_pytorchs_build_runs_on_apple_silicon_with_macos_14_and_on_linux(monkeypatch) -> None:
    import platform

    def computer(system, machine, release=""):
        monkeypatch.setattr(sys, "platform", system)
        monkeypatch.setattr(platform, "machine", lambda: machine)
        monkeypatch.setattr(platform, "mac_ver", lambda: (release, ("", "", ""), ""))
        return REAL_UNSUPPORTED()

    assert computer("darwin", "arm64", "15.4") is None
    assert computer("darwin", "arm64", "13.6") == "Qwen3-ASR needs macOS 14 or later"
    assert computer("darwin", "x86_64", "15.0") == "Qwen3-ASR needs a Mac with Apple silicon"
    assert computer("linux", "x86_64") is None
    assert computer("linux", "aarch64") is None
    assert "processor" in computer("linux", "riscv64")


def test_where_it_cant_run_hindi_offers_whisper_and_no_qwen(monkeypatch) -> None:
    _have(monkeypatch, V3)
    monkeypatch.setattr(qwen, "unsupported", lambda: "Qwen3-ASR needs macOS 14 or later")
    config = TranscriptionConfig(language="hi")
    assert QWEN not in [c["value"] for c in speech_model.model_choices(config)]
    assert speech_model.suggested(config) is None
    hindi = next(
        c for c in speech_model.language_choices(TranscriptionConfig()) if c["value"] == "hi"
    )
    assert hindi.get("model") != QWEN and hindi["needs"] == "Whisper small"
    with pytest.raises(RuntimeError, match="macOS 14"):
        qwen.install_runtime()
    with pytest.raises(ModelUnavailableError, match="macOS 14"):
        resolve_model(TranscriptionConfig(model=QWEN, language="hi"), strict=True)


def test_the_runtime_gets_its_own_python_3_12(tmp_path, monkeypatch) -> None:
    ran = _fake_uv(monkeypatch, tmp_path)
    qwen.install_runtime()
    assert ran[0][ran[0].index("--python") + 1] == "3.12"


def test_a_second_install_waits_and_finds_the_first_ones_runtime(tmp_path, monkeypatch) -> None:
    ran = _fake_uv(monkeypatch, tmp_path)
    qwen.install_runtime()
    count = len(ran)
    qwen.install_runtime()  # installed meanwhile: nothing run again
    assert len(ran) == count


def test_a_new_runtime_replaces_the_old_one_only_once_it_is_built(tmp_path, monkeypatch) -> None:
    ran = _fake_uv(monkeypatch, tmp_path)
    old = tmp_path / "runtimes" / "qwen3-asr"
    old.mkdir(parents=True)
    (old / "keep").write_text("an older Talkies' runtime")
    qwen.install_runtime()
    assert not (old / "keep").exists() and (old / qwen.RUNTIME_MARKER).exists()
    assert not old.with_name("qwen3-asr.previous").exists()
    assert len(ran) == 4


def test_a_download_cut_short_is_not_weights_here(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(qwen, "model_path", lambda offline=True: tmp_path)
    for name in qwen.FILES[:-1]:
        (tmp_path / name).write_text("{}")
    assert qwen.weights_here() is False  # model.safetensors missing
    (tmp_path / "model.safetensors").write_bytes(b"0")
    assert qwen.weights_here() is True


STUCK_WORKER = """
import json, os, sys, time
replies = os.fdopen(os.dup(1), "w", encoding="utf-8")
os.dup2(2, 1)
replies.write(json.dumps({"ready": True, "device": "cpu", "precision": "float32"}) + "\\n")
replies.flush()
time.sleep(600)  # never reads its input again
"""


def test_a_worker_that_stops_reading_times_out_and_the_next_request_starts_another(
    tmp_path, monkeypatch
) -> None:
    script = tmp_path / "stuck.py"
    script.write_text(STUCK_WORKER)
    monkeypatch.setenv("TALKIES_QWEN_PYTHON", sys.executable)
    monkeypatch.setattr(qwen, "worker_script", lambda: script)
    monkeypatch.setattr(qwen, "model_path", lambda offline=True: tmp_path)
    engine = qwen.QwenTranscriber(TranscriptionConfig(model=QWEN, language="hi"))
    original = engine._reply

    def quick(process, timeout, request=b""):
        return original(process, min(timeout, 2.0), request)

    monkeypatch.setattr(engine, "_reply", quick)
    try:
        engine.load()
        first = engine._process
        # 20 s of audio: far more than a pipe holds, so the write itself would block.
        with pytest.raises(TranscriptionError, match="didn’t answer"):
            engine._recognise(np.zeros(20 * SR, dtype=np.float32) + 0.1)
        assert first.poll() is not None  # stopped, not left holding the GPU
        assert engine.loaded is False
    finally:
        engine.close()


def test_where_it_cant_run_a_qwen_in_the_config_downloads_whisper_instead(monkeypatch) -> None:
    _have(monkeypatch, "small")
    monkeypatch.setattr(qwen, "unsupported", lambda: "Qwen3-ASR needs a Mac with Apple silicon")
    config = TranscriptionConfig(model=QWEN, language="hi")
    assert speech_model.wanted(config) == "small"


def test_download_model_fetches_again_when_the_weights_are_incomplete(monkeypatch, capsys) -> None:
    from talkies import cli

    monkeypatch.setattr(qwen, "runtime_installed", lambda: True)
    monkeypatch.setattr(qwen, "weights_here", lambda: False)
    monkeypatch.setattr(speech_model, "local_path", lambda _name: Path("/weights"))
    fetched = []
    monkeypatch.setattr(
        speech_model, "fetch", lambda name, **kw: fetched.append(name) or Path("/ready")
    )
    assert cli._download_model(QWEN) == 0
    assert fetched == [QWEN]
    assert "Already available" not in capsys.readouterr().out
