from pathlib import Path

import numpy as np
import pytest

from talkies import parakeet
from talkies.config import TranscriptionConfig
from talkies.transcriber import Transcriber, make_transcriber, resolve_model


@pytest.fixture
def cpu_model_selection(monkeypatch) -> None:
    """These cases assert CPU model priority, independently of the host's NVIDIA hardware."""
    from talkies import transcriber

    monkeypatch.setattr(transcriber, "nvidia_gpu", lambda _config: False)


@pytest.mark.usefixtures("cpu_model_selection")
def test_auto_picks_parakeet_v3_when_it_can_load(monkeypatch) -> None:
    monkeypatch.setattr(parakeet, "available", lambda _model: True)
    assert parakeet.DEFAULT == "parakeet-tdt-0.6b-v3"
    assert resolve_model(TranscriptionConfig()) == "parakeet-tdt-0.6b-v3"
    assert isinstance(make_transcriber(TranscriptionConfig()), parakeet.ParakeetTranscriber)
    # v3 knows 25 European languages: they get it too, however the code is written.
    for language in ("fr", "de-AT", "pt_BR", "UK"):
        assert resolve_model(TranscriptionConfig(language=language)) == "parakeet-tdt-0.6b-v3"
    # Other languages, any language, and Whisper by choice, stay on Whisper.
    assert resolve_model(TranscriptionConfig(language="ja")) == "small"
    assert resolve_model(TranscriptionConfig(language=None)) == "small"
    assert resolve_model(TranscriptionConfig(language="")) == "small"
    assert resolve_model(TranscriptionConfig(model="whisper:small.en")) == "small.en"
    assert resolve_model(TranscriptionConfig(model="large-v3-turbo")) == "large-v3-turbo"
    # v2 by name stays v2.
    assert resolve_model(TranscriptionConfig(model="parakeet-tdt-0.6b-v2")) == (
        "parakeet-tdt-0.6b-v2"
    )


@pytest.mark.usefixtures("cpu_model_selection")
def test_v2_from_before_stands_in_for_english_until_v3_is_downloaded(monkeypatch) -> None:
    monkeypatch.setattr(parakeet, "available", lambda model: model == "parakeet-tdt-0.6b-v2")
    assert resolve_model(TranscriptionConfig()) == "parakeet-tdt-0.6b-v2"
    assert make_transcriber(TranscriptionConfig()).config.model == "parakeet-tdt-0.6b-v2"
    # v2 is English only: German waits for v3 with Whisper.
    assert resolve_model(TranscriptionConfig(language="de")) == "small"
    # v3 by name is that model or Whisper, never v2 in its place.
    assert resolve_model(TranscriptionConfig(model="parakeet-tdt-0.6b-v3")) == "small.en"


def test_an_nvidia_gpu_puts_whisper_small_en_first_for_english(monkeypatch) -> None:
    from talkies import transcriber

    monkeypatch.setattr(transcriber.shutil, "which", lambda name: "/usr/bin/nvidia-smi")
    monkeypatch.setattr(transcriber, "_cuda_runs", lambda: True)
    monkeypatch.setattr(transcriber, "_gpu_memory", lambda: 4096)
    monkeypatch.setattr(parakeet, "available", lambda _model: True)
    monkeypatch.setattr(transcriber, "whisper_installed", lambda name: name == "small.en")
    english = TranscriptionConfig()
    assert transcriber.candidates(english) == [
        "small.en",
        "parakeet-tdt-0.6b-v3",
        "parakeet-tdt-0.6b-v2",
    ]
    assert resolve_model(english) == "small.en"
    # Without small.en downloaded, a Parakeet that is here still dictates.
    monkeypatch.setattr(transcriber, "whisper_installed", lambda _name: False)
    assert resolve_model(english) == "parakeet-tdt-0.6b-v3"
    # Other European languages keep v3 (Whisper small is far weaker there); a CPU setting too.
    assert transcriber.candidates(TranscriptionConfig(language="fr"))[0] == "parakeet-tdt-0.6b-v3"
    cpu = TranscriptionConfig(device="cpu")
    assert transcriber.candidates(cpu)[0] == "parakeet-tdt-0.6b-v3"
    monkeypatch.setattr(transcriber, "_cuda_runs", lambda: False)  # the driver, no CUDA
    assert transcriber.candidates(english)[0] == "parakeet-tdt-0.6b-v3"
    monkeypatch.setattr(transcriber.shutil, "which", lambda name: None)
    assert transcriber.candidates(english)[0] == "parakeet-tdt-0.6b-v3"
    assert transcriber.candidates(TranscriptionConfig(device="cuda"))[0] == "small.en"


def test_a_gpu_with_room_puts_the_whisper_that_mishears_least_first(monkeypatch) -> None:
    from talkies import speech_model, transcriber

    monkeypatch.setattr(transcriber.shutil, "which", lambda name: "/usr/bin/nvidia-smi")
    monkeypatch.setattr(transcriber, "_cuda_runs", lambda: True)
    monkeypatch.setattr(transcriber, "_gpu_memory", lambda: 8188)
    monkeypatch.setattr(parakeet, "available", lambda _model: False)
    here = {"small.en"}
    monkeypatch.setattr(transcriber, "whisper_installed", here.__contains__)
    monkeypatch.setattr(speech_model, "on_disk", here.__contains__)
    english = TranscriptionConfig()
    # Dictation goes on with small.en, and the window offers the other as a download.
    assert transcriber.candidates(english)[:2] == ["large-v3-turbo", "small.en"]
    assert resolve_model(english) == "small.en" and speech_model.ready(english)
    assert speech_model.upgrade(english) == "large-v3-turbo"
    here.add("large-v3-turbo")
    assert resolve_model(english) == "large-v3-turbo" and speech_model.upgrade(english) is None
    # On the CPU it would keep the user waiting, and French stays with Parakeet v3.
    for other in (TranscriptionConfig(device="cpu"), TranscriptionConfig(language="fr")):
        assert "large-v3-turbo" not in transcriber.candidates(other)


@pytest.mark.parametrize(
    ("answer", "memory"),
    [("8188\n", 8188), ("24576\n8188\n", 24576), ("[N/A]\n", 0), ("", 0), (None, 0)],
)
def test_how_much_memory_the_gpu_has(monkeypatch, answer, memory) -> None:
    from types import SimpleNamespace

    from talkies import transcriber

    def run(*_args, **_how):
        if answer is None:
            raise FileNotFoundError("nvidia-smi")
        return SimpleNamespace(stdout=answer)

    monkeypatch.setattr(transcriber.subprocess, "run", run)
    transcriber._gpu_memory.cache_clear()
    try:
        assert transcriber._gpu_memory() == memory
    finally:
        transcriber._gpu_memory.cache_clear()


@pytest.mark.usefixtures("cpu_model_selection")
def test_whisper_stands_in_when_parakeet_is_missing(monkeypatch) -> None:
    monkeypatch.setattr(parakeet, "available", lambda _model: False)
    assert resolve_model(TranscriptionConfig()) == "small.en"
    assert resolve_model(TranscriptionConfig(language="fr")) == "small"
    assert resolve_model(TranscriptionConfig(model="parakeet-tdt-0.6b-v2")) == "small.en"
    transcriber = make_transcriber(TranscriptionConfig())
    assert isinstance(transcriber, Transcriber) and transcriber.config.model == "small.en"


def test_parakeet_languages() -> None:
    assert parakeet.speaks("parakeet-tdt-0.6b-v3", "en-GB")
    assert parakeet.speaks("parakeet-tdt-0.6b-v3", "sv")
    assert not parakeet.speaks("parakeet-tdt-0.6b-v3", "zh")
    assert not parakeet.speaks("parakeet-tdt-0.6b-v2", "de")
    assert not parakeet.speaks("parakeet-tdt-0.6b-v3", None)
    assert len(parakeet.LANGUAGES["parakeet-tdt-0.6b-v3"]) == 25
    assert set(parakeet.LANGUAGES) == set(parakeet.MODELS)


class _BrokenParakeet:
    def __init__(self) -> None:
        self.config = TranscriptionConfig(model="parakeet-tdt-0.6b-v2")
        self.loaded = False
        self.closed = False
        self.loads = 0

    def load(self) -> None:
        self.loads += 1
        raise RuntimeError("Metal is not available")

    def close(self) -> None:
        self.closed = True


@pytest.mark.usefixtures("cpu_model_selection")
def test_an_installed_whisper_stands_in_when_parakeet_fails_to_load(monkeypatch) -> None:
    from talkies import transcriber as module

    monkeypatch.setattr(parakeet, "available", lambda _model: True)
    wrapped = make_transcriber(TranscriptionConfig(), fallback=True)
    assert isinstance(wrapped, module.ParakeetOrWhisper)
    assert wrapped.config.model == "parakeet-tdt-0.6b-v3"

    broken = _BrokenParakeet()
    whisper_loads = []
    monkeypatch.setattr(Transcriber, "load", lambda self: whisper_loads.append(self.config.model))
    monkeypatch.setattr(module, "whisper_installed", lambda name: name == "small.en")
    wrapped = module.ParakeetOrWhisper(broken, TranscriptionConfig(model="small.en"))
    wrapped.load()
    assert broken.closed and whisper_loads == ["small.en"]
    assert isinstance(wrapped.engine, Transcriber) and wrapped.config.model == "small.en"
    wrapped.load()
    assert broken.loads == 1  # the next dictation does not try Parakeet again

    # Without Whisper downloaded, the failure is reported as it was: nothing is fetched.
    monkeypatch.setattr(module, "whisper_installed", lambda _name: False)
    broken = _BrokenParakeet()
    wrapped = module.ParakeetOrWhisper(broken, TranscriptionConfig(model="small.en"))
    with pytest.raises(module.TranscriptionError, match="Metal"):
        wrapped.transcribe(Path("missing.wav"))
    assert wrapped.engine is broken

    # A model asked for by name (to compare or benchmark) is that model or nothing.
    assert isinstance(make_transcriber(TranscriptionConfig()), parakeet.ParakeetTranscriber)


def test_the_installer_written_small_en_reads_as_auto(tmp_path) -> None:
    from talkies.config import load_config

    path = tmp_path / "config.toml"
    path.write_text('[transcription]\nmodel = "small.en"\n', encoding="utf-8")
    assert load_config(path).transcription.model == "auto"
    path.write_text('[transcription]\nmodel = "whisper:small.en"\n', encoding="utf-8")
    assert load_config(path).transcription.model == "whisper:small.en"


def test_segments_carry_their_offset_and_skip_made_up_text(monkeypatch) -> None:
    transcriber = parakeet.ParakeetTranscriber(TranscriptionConfig(model="parakeet-tdt-0.6b-v2"))
    transcriber._model = object()
    from talkies.chunks import Piece

    pieces = [Piece(0, 30 * 16000, 0.0, 30.0), Piece(30 * 16000, 60 * 16000, 30.0, float("inf"))]
    monkeypatch.setattr(parakeet.chunks, "plan", lambda samples, *_limit, **_options: pieces)
    audio = np.zeros(60 * 16000, dtype=np.float32)
    audio[: 3 * 16000] = audio[30 * 16000 : 36 * 16000] = 0.1  # speech only where words are
    batches = [
        [(0.0, 2.0, "Ship it.", [0.0, 0.8])],
        [(1.0, 3.0, "[Music]", None), (3.0, 5.0, "Tomorrow.", None)],
    ]
    replies = iter(batches * 2)
    monkeypatch.setattr(transcriber, "_recognise", lambda _samples, **_options: next(replies))
    segments = transcriber.transcribe_samples(audio)
    assert segments == [(0.0, 2.0, "Ship it."), (33.0, 35.0, "Tomorrow.")]
    # A meeting keeps when each word starts, moved by the stretch's offset too.
    assert transcriber.transcribe_words(audio) == [
        (0.0, 2.0, "Ship it.", [0.0, 0.8]),
        (33.0, 35.0, "Tomorrow.", None),
    ]


def test_word_starts_come_from_tokens_that_begin_with_a_space() -> None:
    class Token:
        def __init__(self, text: str, start: float) -> None:
            self.text, self.start = text, start

    tokens = [
        Token(" It", 1.0),
        Token("'", 1.2),
        Token("s", 1.3),
        Token(" s", 1.5),
        Token("itt", 1.6),
    ]
    assert parakeet._word_starts(tokens) == [1.0, 1.5]
    assert parakeet._word_starts([Token("ok", 0.5)]) == [0.5]  # the first token starts a word
    assert parakeet._word_starts([Token(" a", 0.0), Token(" b c", 0.4)]) is None  # 2 for 3 words


def test_audio_gets_half_a_second_of_silence_after_it(monkeypatch) -> None:
    transcriber = parakeet.ParakeetTranscriber(TranscriptionConfig(model="parakeet-tdt-0.6b-v2"))
    seen = []

    class Model:
        def recognize(self, samples, sample_rate):
            seen.append(samples)
            return "ok"

    transcriber._model = Model()
    monkeypatch.setattr(parakeet, "use_mlx", lambda: False)
    speech = np.ones(16000, dtype=np.float32)
    assert transcriber._recognise(speech) == [(0.0, 1.0, "ok", None)]
    assert len(seen[0]) == 16000 + 8000 and not seen[0][16000:].any()


def test_onnx_runtime_options_are_lean() -> None:
    class Options:
        def __init__(self):
            self.entries = {}

        def add_session_config_entry(self, key, value):
            self.entries[key] = value

    class Runtime:
        SessionOptions = Options

        class ExecutionMode:
            ORT_SEQUENTIAL = "sequential"

    options = parakeet.onnxruntime_options(Runtime)
    assert options.intra_op_num_threads == 4 and options.inter_op_num_threads == 1
    assert options.enable_cpu_mem_arena is False
    assert options.entries == {"session.intra_op.allow_spinning": "0"}
    assert parakeet.onnxruntime_options(Runtime, 6).intra_op_num_threads == 6


def test_onnx_gives_word_times_for_meetings_only(monkeypatch) -> None:
    transcriber = parakeet.ParakeetTranscriber(TranscriptionConfig(model="parakeet-tdt-0.6b-v2"))

    class Result:
        text = "It's sitting now."
        tokens = [" It", "'", "s", " s", "itt", "ing", " now", "."]
        timestamps = [0.32, 0.4, 0.48, 0.64, 0.72, 0.8, 1.2, 1.36]

    class Model:
        def recognize(self, samples, sample_rate):
            return "It's sitting now."

        def with_timestamps(self):
            outer = self

            class Timed:
                def recognize(self, samples, sample_rate):
                    assert outer is not None
                    return Result()

            return Timed()

    transcriber._model = Model()
    monkeypatch.setattr(parakeet, "use_mlx", lambda: False)
    speech = np.ones(16000, dtype=np.float32)
    assert transcriber._recognise(speech, words=True) == [
        (0.0, 1.0, "It's sitting now.", [0.32, 0.64, 1.2])
    ]
    assert transcriber._recognise(speech) == [(0.0, 1.0, "It's sitting now.", None)]

    class Old(Model):  # an onnx-asr without timestamps: the text alone, as before
        def with_timestamps(self):
            raise AttributeError("with_timestamps")

    transcriber._model = Old()
    assert transcriber._recognise(speech, words=True) == [(0.0, 1.0, "It's sitting now.", None)]


def test_a_careful_pass_decodes_with_beam_search_on_mlx(monkeypatch) -> None:
    pytest.importorskip("parakeet_mlx")
    import parakeet_mlx.audio
    from parakeet_mlx import Beam

    transcriber = parakeet.ParakeetTranscriber(TranscriptionConfig(model="parakeet-tdt-0.6b-v3"))
    configs = []

    class Result:
        text = "ok"
        sentences: list = []

    class Model:
        preprocessor_config = None

        def generate(self, mel, decoding_config=None):
            configs.append(decoding_config)
            return [Result()]

    transcriber._model = Model()
    monkeypatch.setattr(parakeet, "use_mlx", lambda: True)
    monkeypatch.setattr(parakeet_mlx.audio, "get_logmel", lambda audio, config: audio)
    speech = np.ones(16000, dtype=np.float32)
    transcriber._recognise(speech, words=True)
    transcriber._recognise(speech, words=True, careful=True)
    assert configs[0] is None  # greedy, the model's default
    assert isinstance(configs[1].decoding, Beam) and configs[1].decoding.beam_size == 5
    transcriber.close()


def test_cuda_needs_cublas_but_not_cudnn(monkeypatch) -> None:
    """A laptop GPU ran Whisper with no cuDNN installed: asking for it sent dictation to the
    CPU for nothing. A GPU that fails when transcribing still hands over (WhisperOnGpu)."""

    import ctypes
    import sys
    import types

    from talkies import transcriber

    loaded: list[str] = []
    missing = {"libcudnn.so.9"}

    def cdll(name: str):
        loaded.append(name)
        if name in missing:
            raise OSError(f"{name}: cannot open shared object file")
        return object()

    fake = types.SimpleNamespace(get_cuda_device_count=lambda: 1)
    monkeypatch.setitem(sys.modules, "ctranslate2", fake)
    monkeypatch.setattr(ctypes, "CDLL", cdll)
    transcriber._cuda_runs.cache_clear()
    try:
        assert transcriber._cuda_runs() is True
        assert loaded == ["libcublas.so.12"]
        missing.add("libcublas.so.12")
        transcriber._cuda_runs.cache_clear()
        assert transcriber._cuda_runs() is False
    finally:
        transcriber._cuda_runs.cache_clear()


def test_a_gpu_that_fails_hands_dictation_to_the_cpu_choice(monkeypatch) -> None:
    from talkies import transcriber

    monkeypatch.setattr(transcriber.shutil, "which", lambda name: "/usr/bin/nvidia-smi")
    monkeypatch.setattr(transcriber, "_cuda_runs", lambda: True)
    monkeypatch.setattr(transcriber, "whisper_installed", lambda name: name == "small.en")
    monkeypatch.setattr(parakeet, "available", lambda _model: True)

    def load_on_gpu(self) -> None:
        self._model, self._device = object(), self.config.device
        if self._device == "auto":
            self._device = "cuda"

    def cuda_breaks(self, _path):
        if self._device == "cuda":
            raise RuntimeError("cuDNN failed to initialize")
        return "whisper on the cpu", {"model": self.config.model}

    monkeypatch.setattr(Transcriber, "load", load_on_gpu)
    monkeypatch.setattr(Transcriber, "_transcribe", cuda_breaks)
    parakeet_runs: list[str] = []
    monkeypatch.setattr(parakeet.ParakeetTranscriber, "load", lambda self: None)
    monkeypatch.setattr(parakeet.ParakeetTranscriber, "loaded", property(lambda self: True))
    monkeypatch.setattr(
        parakeet.ParakeetTranscriber,
        "transcribe",
        lambda self, path: parakeet_runs.append(path) or ("parakeet", {"model": self.config.model}),
    )

    dictation = make_transcriber(TranscriptionConfig(), fallback=True)
    assert dictation.config.model == "small.en"
    # Meetings treat it as the Whisper it is: no word times, no careful pass.
    assert getattr(dictation, "transcribe_words", None) is None

    # The GPU fails at inference: the CPU's own choice (Parakeet v3) takes over, not Whisper.
    assert dictation.transcribe(Path("one.wav"))[0] == "parakeet"
    assert dictation.config.model == "parakeet-tdt-0.6b-v3"
    assert callable(dictation.transcribe_words)
    assert dictation.transcribe(Path("two.wav"))[0] == "parakeet"
    assert parakeet_runs == [Path("one.wav"), Path("two.wav")]

    # Without Parakeet, Whisper itself moves to the CPU, as it did before.
    monkeypatch.setattr(parakeet, "available", lambda _model: False)
    dictation = make_transcriber(TranscriptionConfig(), fallback=True)
    assert dictation.transcribe(Path("one.wav"))[0] == "whisper on the cpu"
    assert dictation.config.model == "small.en" and dictation.config.device == "cpu"


def test_padded_decoder_times_end_at_actual_audio(monkeypatch) -> None:
    engine = parakeet.ParakeetTranscriber(TranscriptionConfig(model=parakeet.DEFAULT))
    engine._model = object()
    audio = np.full(16000, 0.1, dtype=np.float32)
    decoded = [(0.25, 1.31, "Ship Monday.", [0.25, 0.6])]
    monkeypatch.setattr(engine, "_recognise", lambda *_args, **_kwargs: decoded)
    try:
        assert engine.transcribe_samples(audio) == [(0.25, 1.0, "Ship Monday.")]
        assert engine.transcribe_words(audio) == [(0.25, 1.0, "Ship Monday.", [0.25, 0.6])]
    finally:
        engine.close()


def test_whisper_times_cannot_run_past_the_recording(monkeypatch) -> None:
    from types import SimpleNamespace

    from talkies.transcriber import Transcriber

    engine = Transcriber(TranscriptionConfig(model="small.en"))
    heard = SimpleNamespace(start=0.25, end=1.374, text="Ship Monday.")
    engine._model = SimpleNamespace(transcribe=lambda *_a, **_kw: ([heard], None))
    monkeypatch.setattr(engine, "load", lambda: None)
    assert engine.transcribe_samples(np.ones(16000, np.float32)) == [(0.25, 1.0, "Ship Monday.")]
