import numpy as np

from talkies import parakeet
from talkies.config import TranscriptionConfig
from talkies.transcriber import Transcriber, make_transcriber, resolve_model


def test_auto_picks_parakeet_for_english_when_it_can_load(monkeypatch) -> None:
    monkeypatch.setattr(parakeet, "available", lambda _model: True)
    assert resolve_model(TranscriptionConfig()) == "parakeet-tdt-0.6b-v2"
    assert isinstance(make_transcriber(TranscriptionConfig()), parakeet.ParakeetTranscriber)
    # Other languages, and Whisper by choice, stay on Whisper.
    assert resolve_model(TranscriptionConfig(language="fr")) == "small"
    assert resolve_model(TranscriptionConfig(model="whisper:small.en")) == "small.en"
    assert resolve_model(TranscriptionConfig(model="large-v3-turbo")) == "large-v3-turbo"


def test_whisper_stands_in_when_parakeet_is_missing(monkeypatch) -> None:
    monkeypatch.setattr(parakeet, "available", lambda _model: False)
    assert resolve_model(TranscriptionConfig()) == "small.en"
    assert resolve_model(TranscriptionConfig(model="parakeet-tdt-0.6b-v2")) == "small.en"
    transcriber = make_transcriber(TranscriptionConfig())
    assert isinstance(transcriber, Transcriber) and transcriber.config.model == "small.en"


def test_the_installer_written_small_en_reads_as_auto(tmp_path) -> None:
    from talkies.config import load_config

    path = tmp_path / "config.toml"
    path.write_text('[transcription]\nmodel = "small.en"\n', encoding="utf-8")
    assert load_config(path).transcription.model == "auto"
    path.write_text('[transcription]\nmodel = "whisper:small.en"\n', encoding="utf-8")
    assert load_config(path).transcription.model == "whisper:small.en"


def test_long_audio_goes_in_stretches_of_speech(monkeypatch) -> None:
    short = np.zeros(16000 * 10, dtype=np.float32)
    assert [offset for offset, _ in parakeet._stretches(short)] == [0.0]

    from faster_whisper import vad

    spans = [{"start": 0, "end": 16000 * 20}, {"start": 16000 * 30, "end": 16000 * 50}]
    monkeypatch.setattr(vad, "get_speech_timestamps", lambda *_a, **_k: spans)
    long = np.zeros(16000 * 60, dtype=np.float32)
    stretches = parakeet._stretches(long)
    assert [offset for offset, _ in stretches] == [0.0, 30.0]
    assert [len(samples) for _, samples in stretches] == [16000 * 20, 16000 * 20]


def test_segments_carry_their_offset_and_skip_made_up_text(monkeypatch) -> None:
    transcriber = parakeet.ParakeetTranscriber(TranscriptionConfig(model="parakeet-tdt-0.6b-v2"))
    transcriber._model = object()
    monkeypatch.setattr(parakeet, "_stretches", lambda samples: [(0.0, samples), (30.0, samples)])
    replies = iter([[(0.0, 2.0, "Ship it.")], [(1.0, 3.0, "[Music]"), (3.0, 5.0, "Tomorrow.")]])
    monkeypatch.setattr(transcriber, "_recognise", lambda _samples: next(replies))
    segments = transcriber.transcribe_samples(np.zeros(160, dtype=np.float32))
    assert segments == [(0.0, 2.0, "Ship it."), (33.0, 35.0, "Tomorrow.")]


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
    assert transcriber._recognise(speech) == [(0.0, 1.0, "ok")]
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
