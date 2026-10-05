"""Parakeet and Moonshine through sherpa-onnx (optional ``engines`` extra).

Audio is decoded and split with the same Silero VAD faster-whisper uses, so every engine
sees the same speech regions. The PyPI sherpa-onnx wheel is CPU-only; asking for CUDA is
an error rather than a silent CPU run that would mislabel a benchmark row.
"""

from __future__ import annotations

import os
import tarfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import DecodeOptions, ModelSpec
from .provenance import file_sha256, package_version

RELEASE_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{asset}.tar.bz2"
SAMPLE_RATE = 16000
CHUNK_SECONDS = 30


@dataclass(frozen=True, slots=True)
class SherpaModel:
    asset: str
    kind: str  # "transducer" | "moonshine"
    license: str


SHERPA_MODELS = {
    "parakeet-tdt-0.6b-v2": SherpaModel(
        "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8", "transducer", "CC-BY-4.0"
    ),
    "parakeet-tdt-110m": SherpaModel(
        "sherpa-onnx-nemo-parakeet_tdt_transducer_110m-en-36000-int8", "transducer", "CC-BY-4.0"
    ),
    "moonshine-tiny": SherpaModel("sherpa-onnx-moonshine-tiny-en-int8", "moonshine", "MIT"),
    "moonshine-base": SherpaModel("sherpa-onnx-moonshine-base-en-int8", "moonshine", "MIT"),
}
# Moonshine v2 (2026-02-27 exports) is left out: with sherpa-onnx 1.13.8 its decoder fails
# with an ONNX broadcast error on every clip, and sherpa-onnx reports that as empty text.


def models_dir() -> Path:
    root = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(root) / "talkies" / "models" / "sherpa"


def model_path(name: str) -> Path:
    return models_dir() / _model(name).asset


def download(name: str) -> Path:
    target = model_path(name)
    if target.is_dir():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    archive = target.parent / f"{target.name}.tar.bz2"
    url = RELEASE_URL.format(asset=target.name)
    urllib.request.urlretrieve(url, archive)  # noqa: S310 - fixed https release URL
    (target.parent / f"{target.name}.tar.bz2.sha256").write_text(file_sha256(archive) + "\n")
    with tarfile.open(archive, "r:bz2") as bundle:
        bundle.extractall(target.parent, filter="data")
    archive.unlink()
    return target


class SherpaOnnxEngine:
    def __init__(self, spec: ModelSpec, options: DecodeOptions) -> None:
        if spec.device != "cpu":
            raise ValueError("The installed sherpa-onnx build only supports CPU")
        self.spec = spec
        self.options = options
        self.model = _model(spec.model)
        self.threads = min(8, os.cpu_count() or 1)
        self._recognizer: Any = None

    @property
    def loaded(self) -> bool:
        return self._recognizer is not None

    def load(self) -> None:
        if self._recognizer is not None:
            return
        import sherpa_onnx

        directory = model_path(self.spec.model)
        if not directory.is_dir():
            if self.options.offline:
                raise FileNotFoundError(
                    f"{self.spec.model} is not downloaded; run "
                    f"`talkies benchmark download {self.spec.model}`"
                )
            download(self.spec.model)
        tokens = str(directory / "tokens.txt")
        common = {"num_threads": self.threads, "provider": "cpu"}
        if self.model.kind == "transducer":
            self._recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
                encoder=_pick(directory, "encoder"),
                decoder=_pick(directory, "decoder"),
                joiner=_pick(directory, "joiner"),
                tokens=tokens,
                model_type="nemo_transducer",
                **common,
            )
        else:
            self._recognizer = sherpa_onnx.OfflineRecognizer.from_moonshine(
                preprocessor=_pick(directory, "preprocess"),
                encoder=_pick(directory, "encode"),
                uncached_decoder=_pick(directory, "uncached_decode"),
                cached_decoder=_pick(directory, "cached_decode"),
                tokens=tokens,
                **common,
            )

    def transcribe(self, audio_path: Path) -> tuple[str, dict[str, object]]:
        self.load()
        from faster_whisper.audio import decode_audio

        audio = decode_audio(str(audio_path), sampling_rate=SAMPLE_RATE)
        chunks = _speech_chunks(audio) if self.options.vad_filter else _fixed_chunks(audio)
        texts = []
        # Decode chunk by chunk, like faster-whisper does. sherpa-onnx reports a decoder
        # error as an empty result, so empty chunks are counted for the caller to check.
        for chunk in chunks:
            stream = self._recognizer.create_stream()
            stream.accept_waveform(SAMPLE_RATE, chunk)
            self._recognizer.decode_stream(stream)
            texts.append(stream.result.text.strip())
        text = " ".join(part for part in texts if part)
        return text.strip(), {
            "duration": len(audio) / SAMPLE_RATE,
            "chunks": len(chunks),
            "empty_chunks": sum(1 for part in texts if not part),
            "model": self.spec.model,
            "engine": self.spec.engine,
            "backend": f"cpu/{self.spec.compute_type}",
        }

    def unload(self) -> None:
        self._recognizer = None

    def provenance(self) -> dict[str, Any]:
        directory = model_path(self.spec.model)
        archive_digest = directory.parent / f"{directory.name}.tar.bz2.sha256"
        weights = None
        if directory.is_dir():
            first = "encoder" if self.model.kind != "moonshine" else "encode"
            weights = Path(_pick(directory, first))
        return {
            "engine": self.spec.engine,
            "engine_version": package_version("sherpa-onnx"),
            "runtime_version": package_version("sherpa-onnx-core"),
            "model": self.spec.model,
            "repository": RELEASE_URL.format(asset=self.model.asset),
            "license": self.model.license,
            "revision": archive_digest.read_text().strip() if archive_digest.is_file() else None,
            "weights_sha256": file_sha256(weights) if weights else None,
            "threads": self.threads,
            "chunk_seconds": CHUNK_SECONDS,
        }


def _model(name: str) -> SherpaModel:
    try:
        return SHERPA_MODELS[name]
    except KeyError as exc:
        raise ValueError(f"Unknown sherpa-onnx model: {name}") from exc


def _pick(directory: Path, prefix: str) -> str:
    matches = sorted(
        path
        for path in directory.iterdir()
        if path.name.startswith(prefix) and path.suffix in {".onnx", ".ort"}
    )
    # Prefer quantized weights when both precisions ship in one archive.
    preferred = [path for path in matches if ".int8." in path.name] or matches
    if not preferred:
        raise FileNotFoundError(f"No {prefix} model file in {directory}")
    return str(preferred[0])


def _speech_chunks(audio: Any) -> list[Any]:
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    regions = get_speech_timestamps(audio, VadOptions(max_speech_duration_s=CHUNK_SECONDS))
    return [audio[region["start"] : region["end"]] for region in regions]


def _fixed_chunks(audio: Any) -> list[Any]:
    step = CHUNK_SECONDS * SAMPLE_RATE
    return [audio[start : start + step] for start in range(0, len(audio), step)]
