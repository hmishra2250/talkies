"""The speech model on this computer: which one dictation needs, whether it is here, its size,
and fetching it.

``transcription.offline`` means transcribing never contacts the network. Fetching the model is
the one exception, and only when the user asks for it: the window's Download button, the menu
bar's Download Speech Model, or ``talkies download-model``. Nothing downloads it on its own.
"""

from __future__ import annotations

import contextlib
import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from . import languages, nano, outbound, parakeet, qwen
from .config import TranscriptionConfig
from .transcriber import (
    AUTO_LANGUAGE,
    WHISPER_REVISIONS,
    candidates,
    whisper_installed,
    whisper_path,
    whisper_stand_in,
)

LOG = logging.getLogger(__name__)

# What each download weighs, in bytes: the files Talkies fetches for it, measured in a
# Hugging Face cache (not the whole repository). Shown before a download starts; the download
# itself asks the hub for the exact size.
SIZES: dict[str, int] = {
    "mlx-community/parakeet-tdt-0.6b-v2": 2_471_596_080,
    parakeet.HALF_SIZE: 1_254_428_468,
    "mlx-community/parakeet-tdt-0.6b-v3": 2_508_532_829,
    "istupakov/parakeet-tdt-0.6b-v2-onnx": 661_191_781,
    "istupakov/parakeet-tdt-0.6b-v3-onnx": 670_480_039,
    "Systran/faster-whisper-small.en": 486_098_798,
    "Systran/faster-distil-whisper-large-v3": 1_516_479_628,
    "mobiuslabsgmbh/faster-whisper-large-v3-turbo": 1_621_665_983,
    qwen.REPO: qwen.WEIGHTS_BYTES,
    **{nano.repo(model): nano.weights_bytes(model) for model in nano.MODELS},
}
# The files faster-whisper's download_model fetches for a Whisper model.
WHISPER_FILES = [
    "config.json",
    "preprocessor_config.json",
    "model.bin",
    "tokenizer.json",
    "vocabulary.*",
]
POLL_SECONDS = 0.5
HINDI = "hi"  # Settings suggests Qwen3-ASR for it


def runnable(config: TranscriptionConfig) -> list[str]:
    """The candidates for the settings that can run here, best first (Parakeet needs its
    runtime: parakeet-mlx on Apple Silicon, onnx-asr elsewhere; Qwen3-ASR's is installed with
    its download)."""

    names = [
        name
        for name in candidates(config)
        if (not parakeet.is_parakeet(name) or parakeet.runtime_installed())
        and not (qwen.is_qwen(name) and qwen.unsupported())  # its PyTorch can't run here
        and not (nano.is_nano(name) and nano.runtime_for(name).unsupported())
    ]
    return names or [whisper_stand_in(config)]


def wanted(config: TranscriptionConfig) -> str:
    """The model dictation should have for ``transcription.model``: "auto" resolved as
    resolve_model resolves it once everything is downloaded."""

    return runnable(config)[0]


def on_disk(name: str) -> bool:
    """Downloaded, so it loads without the network."""

    if parakeet.is_parakeet(name):
        return parakeet.available(name)
    if qwen.is_qwen(name):
        return qwen.available(name)
    if nano.is_nano(name):
        return nano.available(name)
    return whisper_installed(name)


def stand_ins(config: TranscriptionConfig) -> list[str]:
    """What resolve_model hands dictation to while the wanted model is missing, in order: for
    "auto", Parakeet v2 (the default before v3) where it knows the language, then Whisper."""

    return runnable(config)[1:]


def ready(config: TranscriptionConfig) -> bool:
    """Whether dictation can transcribe now: the wanted model is here, or one that stands in
    for it while it is missing."""

    return on_disk(wanted(config)) or any(on_disk(name) for name in stand_ins(config))


def upgrade(config: TranscriptionConfig) -> str | None:
    """The wanted model, when dictation works without it (another model stands in) and it is
    not downloaded yet: offered as a download, never fetched on its own."""

    name = wanted(config)
    if on_disk(name) or not any(on_disk(other) for other in stand_ins(config)):
        return None
    return name


def source(name: str) -> tuple[str, list[str] | None]:
    """The Hugging Face repository a model comes from, and which of its files are fetched."""

    if parakeet.is_parakeet(name):
        repo = parakeet.repo(name)
        return repo, parakeet.files(repo)
    if qwen.is_qwen(name):
        return qwen.REPO, qwen.FILES
    if nano.is_nano(name):
        return nano.repo(name), nano.files_for(name)
    from faster_whisper.utils import _MODELS

    return (name if "/" in name else _MODELS.get(name, name)), WHISPER_FILES


def _sources(name: str) -> list[tuple[str, list[str] | None]]:
    """Where a download of the model may come from: the next one when one hasn't got it."""

    first = source(name)
    if not parakeet.is_parakeet(name):
        return [first]
    repos = parakeet.repos(name)
    return [(repo, parakeet.files(repo)) for repo in repos[repos.index(first[0]) :]]


def revision(repo: str) -> str | None:
    """The commit a download of ``repo`` is pinned to, if it is."""

    if repo == qwen.REPO:
        return qwen.REVISION
    for model in nano.MODELS:
        if repo == nano.repo(model):
            return nano.revision(model)
    return parakeet.REVISIONS.get(repo) or WHISPER_REVISIONS.get(repo)


def runtime_of(name: str) -> Any:
    """The module of a model whose runtime is an environment of its own, installed with its
    download (qwen for Qwen3-ASR, nano for Cohere Transcribe 2 Nano); None for the others."""

    if qwen.is_qwen(name):
        return qwen
    if nano.is_nano(name):
        return nano.runtime_for(name)
    return None


def approximate_size(name: str) -> int | None:
    """The download's size in bytes, before asking the hub; None when it isn't known. For
    Qwen3-ASR or Nano, with its runtime when that isn't installed yet (about what it adds on
    disk)."""

    try:
        repo, _files = source(name)
    except ImportError:
        return None
    size = SIZES.get(repo)
    runtime = runtime_of(name)
    if size is not None and runtime is not None and not runtime.runtime_installed():
        size += runtime.runtime_bytes()
    return size


def also_wanted(config: TranscriptionConfig) -> str | None:
    """The model a download fetches after dictation's: Parakeet v3, for the meetings and voice
    notes of a new install whose Automatic is Nano. None when it is here, or meetings have a model
    of their own."""

    chosen = nano.automatic(config) and not config.meeting_model
    return parakeet.DEFAULT if chosen and not on_disk(parakeet.DEFAULT) else None


def download_size(config: TranscriptionConfig) -> int | None:
    """The bytes a press of Download fetches for these settings, both models counted."""

    size = approximate_size(wanted(config))
    other = also_wanted(config)
    return size + (approximate_size(other) or 0) if size is not None and other else size


def label(name: str) -> str:
    """How people know a model: "Parakeet", "Qwen3-ASR" or "Whisper small.en"."""

    if qwen.is_qwen(name):
        return qwen.LABEL
    if nano.is_nano(name):
        return nano.label(name)
    return "Parakeet" if parakeet.is_parakeet(name) else f"Whisper {name}"


def version_label(name: str) -> str:
    """How Settings names a model: "Parakeet v3", "Whisper small"."""

    if parakeet.is_parakeet(name):
        return "Parakeet " + name.rsplit("-", 1)[-1]
    return label(name)


def missing_message(config: TranscriptionConfig) -> str:
    """Why transcribing failed when the speech model is not downloaded: names the model the
    settings ask for, not the Whisper that would have stood in for it."""

    name = wanted(config)
    return (
        f"The speech model ({label(name)}, {name}) isn’t downloaded yet. "
        "Download it in the Talkies window, or run talkies download-model"
    )


def plan(name: str) -> tuple[int | None, str | None]:
    """The bytes still to download and the biggest file among them, asked of the hub (part of
    the download the user asked for). The approximate size and no file when the hub can't say."""

    module = runtime_of(name)
    runtime = module.runtime_bytes() if module and not module.runtime_installed() else 0
    pending = None
    for repo, files in _sources(name):
        try:
            from huggingface_hub import snapshot_download

            with outbound.download(f"the speech model {version_label(name)}"):
                found = snapshot_download(
                    repo, revision=revision(repo), allow_patterns=files, dry_run=True
                )
            pending = [item for item in found if item.will_download]
            break
        except Exception as exc:  # noqa: BLE001 - an older hub without dry_run, or no answer yet
            LOG.info("Couldn't ask the hub for %s's size: %s", repo, exc)
    if pending is None:
        return approximate_size(name), None
    if not pending:
        runtime_label = (
            "MLX" if module is nano else "Native runtime" if nano.is_nano(name) else "PyTorch"
        )
        return runtime, runtime_label if runtime else None
    biggest = max(pending, key=lambda item: item.file_size)
    return sum(int(item.file_size) for item in pending) + runtime, biggest.filename


def cache_bytes(repo: str) -> int:
    """Bytes in the repository's folder of the Hugging Face cache, partial files included.

    A download's progress is read from here: faster-whisper turns the hub's progress bars off
    (its disabled_tqdm), and the hub's own progress bars have changed shape between versions,
    while a download has always written into ``blobs/<etag>.incomplete``.
    """

    from huggingface_hub import constants
    from huggingface_hub.file_download import repo_folder_name

    folder = Path(constants.HF_HUB_CACHE) / repo_folder_name(repo_id=repo, repo_type="model")
    total = 0
    for path in (folder / "blobs").glob("*"):
        with contextlib.suppress(OSError):
            total += path.lstat().st_size
    return total


def local_path(name: str) -> Path | None:
    """The model's folder when it is downloaded, without contacting the network."""

    try:
        if parakeet.is_parakeet(name):
            return parakeet.model_path(name, offline=True)
        if qwen.is_qwen(name):
            return qwen.model_path(offline=True)
        if nano.is_nano(name):
            return nano.model_path(offline=True, model=name)
        return Path(whisper_path(name, offline=True))
    except Exception:  # noqa: BLE001 - not in the cache
        return None


def fetch(
    name: str,
    progress: Callable[..., None] | None = None,
    *,
    terminal: bool = False,
) -> Path:
    """Download ``name`` into the Hugging Face cache; the network use the user asked for.

    ``progress`` hears the bytes written so far, every half second, and also the new total when a
    larger copy has to be fetched instead of the one that was planned; ``terminal`` shows the
    hub's progress bars, for ``talkies download-model`` and ``talkies setup``. Qwen3-ASR's
    runtime is installed first when it isn't yet; its progress is what it has put on disk.
    """

    if parakeet.is_parakeet(name) and not parakeet.runtime_installed():
        raise RuntimeError(
            f"{name} needs parakeet-mlx (Apple Silicon) or onnx-asr: run the installer again"
        )
    sources = [repo for repo, _files in _sources(name)]
    repo = sources[0]
    stop = threading.Event()
    watcher = None
    module = runtime_of(name) or qwen
    runtime = runtime_of(name) is not None and not module.runtime_installed()
    if progress is not None:
        start = sum(map(cache_bytes, sources))
        staging = module.runtime_dir().with_name(module.runtime_dir().name + ".partial")
        installed = [0]  # the runtime's bytes once it is in place

        def watch() -> None:
            while not stop.wait(POLL_SECONDS):
                if runtime and not installed[0]:
                    installed[0] = (
                        qwen.folder_bytes(module.runtime_dir()) * module.runtime_installed()
                    )
                building = 0 if installed[0] or not runtime else qwen.folder_bytes(staging)
                written = sum(map(cache_bytes, sources)) - start
                progress(max(0, written) + installed[0] + building)

        watcher = threading.Thread(target=watch, name="talkies-download-progress", daemon=True)
        watcher.start()

    def larger(repo: str) -> None:
        size = SIZES[repo]
        LOG.info("Fetching the larger copy of %s instead, %d bytes", name, size)
        if terminal:
            print(f"Fetching the larger copy instead, {size / 1e9:.1f} GB…")
        if progress is not None:
            written = max(0, sum(map(cache_bytes, sources)) - start)
            progress(written, written + size)

    try:
        if parakeet.is_parakeet(name):
            return parakeet.model_path(name, offline=False, larger=larger)
        if qwen.is_qwen(name) or nano.is_nano(name):
            if runtime:
                module.install_runtime(terminal=terminal)
            if nano.is_nano(name):
                return nano.model_path(offline=False, model=name)
            return qwen.model_path(offline=False)
        from faster_whisper import utils as whisper_utils

        with (
            outbound.download(f"the speech model {version_label(name)}"),
            contextlib.ExitStack() as stack,
        ):
            if terminal and hasattr(whisper_utils, "disabled_tqdm"):
                # faster-whisper hides the download's progress (its disabled_tqdm): show it,
                # as the other models' downloads do. A first download is hundreds of megabytes.
                from unittest import mock

                from tqdm.auto import tqdm

                stack.enter_context(mock.patch.object(whisper_utils, "disabled_tqdm", tqdm))
            return Path(whisper_utils.download_model(name, revision=revision(repo)))
    finally:
        stop.set()
        if watcher is not None:
            watcher.join(timeout=2)


class Download:
    """The speech model downloading in the background, for the window and the menu bar.

    ``snapshot()`` is what the service's status reports: state ("downloading", then "loading"
    while the new model loads, "done" or "failed"), bytes done and total, the file, the error.

    ``size``, ``plan`` and ``fetch`` are this module's, unless the model is not a speech model
    (meaning.py's).
    """

    def __init__(
        self,
        *,
        size: Callable[[str], int | None] | None = None,
        plan: Callable[[str], tuple[int | None, str | None]] | None = None,
        fetch: Callable[[str, Callable[[int], None]], object] | None = None,
    ) -> None:
        self._size, self._plan, self._fetch = size, plan, fetch
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self.model: str | None = None
        self.state: str | None = None
        self.done = 0
        self.total: int | None = None
        self.file: str | None = None
        self.error: str | None = None
        self.load_failed = False
        self.larger = False  # the planned copy couldn't be had, and a larger one is coming

    @property
    def running(self) -> bool:
        return self.state in {"downloading", "loading"}

    def snapshot(self) -> dict[str, Any] | None:
        with self._lock:
            if self.state is None:
                return None
            total = self.total
            done = min(self.done, total) if total else self.done
            return {
                "state": self.state,
                "model": self.model,
                "done": done,
                "total": total,
                "percent": int(done * 100 / total) if total else None,
                "file": self.file,
                "error": self.error,
                **({"load_failed": True} if self.load_failed else {}),
                **({"larger": True} if self.larger and self.state == "downloading" else {}),
            }

    def start(
        self,
        name: str,
        on_done: Callable[[], None],
        *,
        load_only: bool = False,
        after: Callable[[], None] | None = None,
    ) -> bool:
        """Begin downloading ``name``; False when a download is already under way.

        ``on_done`` runs on the download's thread once the files are in, to load the model, and
        ``after`` once that has worked and another download may start.
        With ``load_only``, retry loading files already here without contacting the network.
        """

        with self._lock:
            if self.running:
                return False
            self.model, self.state, self.done, self.file, self.error = (
                name,
                "loading" if load_only else "downloading",
                0,
                None,
                None,
            )
            self.load_failed = self.larger = False
            self.total = (self._size or approximate_size)(name)
            if load_only:
                self.done = self.total or 0
            self._thread = threading.Thread(
                target=self._run,
                args=(name, on_done, load_only, after),
                name="talkies-download",
                daemon=True,
            )
            self._thread.start()
        return True

    def report_load_failure(self, name: str, exc: Exception) -> bool:
        """Report a cached model that could not warm up, without replacing a live download."""

        with self._lock:
            if self.running:
                return False
            self.model, self.state, self.file = name, "failed", None
            self.total = (self._size or approximate_size)(name)
            self.done = self.total or 0
            self.error, self.load_failed = _plain_error(exc), True
        return True

    def clear_load_failure(self, name: str) -> bool:
        """Forget an older settings choice's load failure, keeping any live transfer."""

        with self._lock:
            if self.state != "failed" or not self.load_failed or self.model != name:
                return False
            self.model, self.state, self.file, self.error = None, None, None, None
            self.done, self.total, self.load_failed = 0, None, False
        return True

    def wait(self, timeout: float | None = None) -> None:
        thread = self._thread
        if thread is not None:
            thread.join(timeout)

    def _progress(self, done: int, total: int | None = None) -> None:
        with self._lock:
            if total is not None:  # another copy than planned: the bar starts over
                self.done, self.total, self.larger = done, total, True
            self.done = max(self.done, done)

    def _run(
        self,
        name: str,
        on_done: Callable[[], None],
        load_only: bool = False,
        after: Callable[[], None] | None = None,
    ) -> None:
        started = time.monotonic()
        try:
            if not load_only:
                total, biggest = (self._plan or plan)(name)
                with self._lock:
                    if total:
                        self.total = total
                    self.file = biggest
                (self._fetch or fetch)(name, self._progress)
                with self._lock:
                    self.done = self.total or self.done
                    self.state = "loading"
                LOG.info("Downloaded %s in %.0f s", name, time.monotonic() - started)
            on_done()
        except Exception as exc:  # noqa: BLE001 - shown in the window, with Retry
            LOG.exception("Downloading %s failed", name)
            with self._lock:
                self.load_failed = self.state == "loading"
                self.state = "failed"
                self.error = _plain_error(exc)
            return
        with self._lock:
            self.state = "done"
        if after is not None:
            after()


# --- the Settings pickers -------------------------------------------------------------------------

# The models Settings offers by name, beside Automatic: (transcription.model, label, what it is).
# Parakeet's only where its runtime is installed; Whisper's run everywhere.
CHOICES: tuple[tuple[str, str, str], ...] = (
    (parakeet.DEFAULT, "Parakeet v3", "Dictation and meetings in 25 European languages"),
    (parakeet.PREVIOUS, "Parakeet v2", "English only, the default before v3"),
    (
        qwen.MODEL,
        qwen.LABEL,
        "Hindi and English, also mixed in one sentence. Installs PyTorch with it",
    ),
    (
        nano.NANO_4BIT,
        nano.label(nano.NANO_4BIT),
        "Smaller download and faster dictation. Checks names against your vocabulary.",
    ),
    (
        nano.LARGE_4BIT,
        nano.label(nano.LARGE_4BIT),
        "Prioritizes accuracy on technical speech. Uses more memory than Nano.",
    ),
    (
        nano.NATIVE,
        nano.label(nano.NATIVE),
        "Experimental dictation. English, with seven more languages in an opt-in beta. "
        "Local Metal/CPU runtime. "
        "No vocabulary hints or word timing. Meetings and voice notes use Parakeet v3.",
    ),
    (
        nano.MODEL,
        f"{nano.LABEL} (experimental)",
        "Experimental. English dictation only: meetings and voice notes use Parakeet v3",
    ),
    ("whisper:small.en", "Whisper small.en", "English only, a smaller download, slower"),
    ("whisper:small", "Whisper small", "About 100 languages, a smaller download, slower"),
    ("whisper:distil-large-v3", "Whisper distil-large-v3", "English only, accurate, slower"),
    (
        "whisper:large-v3-turbo",
        "Whisper large-v3-turbo",
        "About 100 languages. Most accurate, for an NVIDIA card with 6 GB; slow without one",
    ),
)
# Whisper models that know one language: the ".en" ones and the distilled ones.
_ENGLISH_ONLY_WHISPER = ("distil-",)


def _whisper_name(model: str) -> str:
    return model.removeprefix("whisper:")


def _english_only_whisper(name: str) -> bool:
    return name.endswith(".en") or name.startswith(_ENGLISH_ONLY_WHISPER)


def model_speaks(model: str, language: str | None, *, native_language_beta: bool = False) -> bool:
    """Whether ``model`` (transcription.model) transcribes ``language`` (transcription.language):
    "auto" finds a model for any language; Parakeet knows its list (v3 also hears which of them
    is spoken), Whisper all of its own unless it is an English one."""

    code = (language or "").lower().replace("_", "-").split("-")[0]
    if model == "auto":
        return True
    if qwen.is_qwen(model):
        return qwen.speaks(language)
    if nano.is_nano(model):
        return nano.speaks(language, model, native_language_beta=native_language_beta)
    if parakeet.is_parakeet(model):
        if language == AUTO_LANGUAGE:
            return len(parakeet.LANGUAGES.get(model, ())) > 1
        return parakeet.speaks(model, language)
    return code == "en" if _english_only_whisper(_whisper_name(model)) else True


def takes_language(model: str) -> bool:
    """Whether ``model`` is told which language is spoken: a Whisper for many languages.
    Parakeet v3 and Qwen3-ASR hear it for themselves, and the others know one."""

    if parakeet.is_parakeet(model) or qwen.is_qwen(model) or nano.is_nano(model):
        return False
    return not _english_only_whisper(_whisper_name(model))


def downloaded_multilingual_whisper() -> str | None:
    """The best Whisper model for many languages that is downloaded, if one is."""

    try:
        from faster_whisper.utils import _MODELS
    except ImportError:
        return None
    for name in dict.fromkeys(["large-v3-turbo", "small", *_MODELS]):
        if name in _MODELS and not _english_only_whisper(name) and whisper_installed(name):
            return name
    return None


def language_choices(config: TranscriptionConfig) -> list[dict[str, Any]]:
    """Settings' Language picker: Auto, English, Hindi, then the other languages Parakeet v3
    knows, then Whisper's others only where a Whisper model for them is downloaded. Each says
    whether dictation works with it now, else the model it needs and that model's size.

    Hindi suggests Qwen3-ASR: choosing it with a model that doesn't know Hindi chooses Qwen3-ASR
    too (downloaded first when it isn't here), unless a Whisper for many languages is already
    downloaded and Qwen3-ASR isn't, when that Whisper is used as before."""

    european = sorted(parakeet.LANGUAGES[parakeet.DEFAULT] - {"en"}, key=languages.name)
    codes = [AUTO_LANGUAGE, "en", HINDI, *european]
    multilingual = downloaded_multilingual_whisper()
    if multilingual:
        others = set(languages.NAMES) - set(codes)
        codes += sorted(others, key=languages.name)
    current = config.language or ""
    if current not in codes:
        codes.insert(2, current)  # a code written in config.toml ("en-GB") stays choosable
    found: dict[str, bool] = {}

    def here(name: str) -> bool:
        if name not in found:
            found[name] = on_disk(name)
        return found[name]

    choices = []
    for code in codes:
        # A model that doesn't know the language goes back to Automatic (see the service).
        model = (
            config.model
            if model_speaks(config.model, code, native_language_beta=config.native_language_beta)
            else "auto"
        )
        names = runnable(replace(config, language=code, model=model))
        choice: dict[str, Any] = {
            "value": code,
            "label": "Auto"
            if code == AUTO_LANGUAGE
            else languages.name(code) or "Any language, with Whisper",
            "ready": any(here(name) for name in names),
        }
        if (
            code == HINDI
            and model == "auto"
            and qwen.unsupported() is None
            and (here(qwen.MODEL) or not multilingual)
        ):
            # Qwen3-ASR, the suggested model for Hindi, comes with the language.
            choice["model"] = qwen.MODEL
            choice["ready"] = here(qwen.MODEL)
            if choice["ready"]:
                choice["uses"] = qwen.LABEL
            else:
                choice["needs"] = qwen.LABEL
                choice["size"] = approximate_size(qwen.MODEL)
        elif (
            not choice["ready"]
            and model == "auto"
            and multilingual
            and not is_parakeet_language(code)
        ):
            # Whisper small would stand in, but a Whisper for many languages is already here:
            # choosing the language chooses that model too, rather than a download.
            choice["ready"] = True
            choice["model"] = f"whisper:{multilingual}"
            choice["uses"] = version_label(multilingual)
        elif not choice["ready"]:
            choice["needs"] = version_label(names[0])
            choice["size"] = approximate_size(names[0])
        choices.append(choice)
    return choices


def qwen_offered(config: TranscriptionConfig) -> bool:
    """Settings offers Qwen3-ASR for Hindi, or for Auto where Hindi is among this computer's
    languages; and always once it is chosen."""

    language = config.language or ""
    if qwen.is_qwen(config.model):
        return True
    if qwen.unsupported() is not None:  # an Intel Mac, macOS 13: PyTorch's build won't run
        return False
    if language.lower().split("-")[0].split("_")[0] == HINDI:
        return True
    return language == AUTO_LANGUAGE and qwen.hindi_detected()


def nano_offered(config: TranscriptionConfig, model: str) -> bool:
    """Offer experimental downloads where their runtimes run; keep cached legacy Nano."""

    if config.model == model:
        return True
    return nano.runtime_for(model).unsupported() is None and (model != nano.MODEL or on_disk(model))


def suggested(config: TranscriptionConfig) -> str | None:
    """The model Settings suggests for the language: Qwen3-ASR for Hindi."""

    language = (config.language or "").lower().replace("_", "-").split("-")[0]
    return qwen.MODEL if language == HINDI and qwen.unsupported() is None else None


def is_parakeet_language(code: str) -> bool:
    """Parakeet v3 transcribes it, or hears which of its languages is spoken ("auto")."""

    return code == AUTO_LANGUAGE or parakeet.speaks(parakeet.DEFAULT, code)


def model_choices(config: TranscriptionConfig) -> list[dict[str, Any]]:
    """Settings' Speech model picker: Automatic, then the models that can run here, each with
    whether it is downloaded, its download size, a line on what it is, and whether it knows the
    language chosen."""

    automatic = wanted(replace(config, model="auto"))
    choices: list[dict[str, Any]] = [
        {
            "value": "auto",
            "label": "Automatic",
            "description": f"Chooses a model for your language, now {version_label(automatic)}",
            "downloaded": on_disk(automatic),
            "size": approximate_size(automatic),
            "speaks": True,
        }
    ]
    runs = parakeet.runtime_installed()
    suggestion = suggested(config)
    for value, name, description in CHOICES:
        if parakeet.is_parakeet(value) and not runs:
            continue
        if qwen.is_qwen(value) and not qwen_offered(config):
            continue
        if nano.is_nano(value) and not nano_offered(config, value):
            continue
        model = (
            value
            if parakeet.is_parakeet(value) or qwen.is_qwen(value) or nano.is_nano(value)
            else _whisper_name(value)
        )
        choice = {
            "value": value,
            "label": name,
            "description": description,
            "downloaded": on_disk(model),
            "size": approximate_size(model),
            "speaks": model_speaks(
                value, config.language, native_language_beta=config.native_language_beta
            ),
        }
        if qwen.is_qwen(value):
            choice["note"] = "Hindi + English, Hinglish"
        if nano.is_nano(value):
            choice["note"] = "experimental"
            choice["experimental"] = True
            choice["weights_size"] = nano.weights_bytes(value)
            runtime = nano.runtime_for(value)
            choice["runtime_size"] = 0 if runtime.runtime_installed() else runtime.runtime_bytes()
            if choice["runtime_size"] and runtime is nano and qwen.find_uv() is None:
                choice["runtime_note"] = "Install uv from docs.astral.sh/uv before downloading"
        if value == suggestion:
            choice["suggested"] = True
        choices.append(choice)
    if config.model not in {choice["value"] for choice in choices}:
        # A model written in config.toml by hand: shown, so the picker doesn't misreport it.
        named = (
            parakeet.is_parakeet(config.model)
            or qwen.is_qwen(config.model)
            or nano.is_nano(config.model)
        )
        model = config.model if named else _whisper_name(config.model)
        choices.append(
            {
                "value": config.model,
                "label": version_label(model),
                "description": "Chosen in config.toml",
                "downloaded": on_disk(model),
                "size": approximate_size(model),
                "speaks": model_speaks(
                    config.model, config.language, native_language_beta=config.native_language_beta
                ),
            }
        )
    return choices


def cached_copy(name: str) -> int | None:
    """Size of a complete, known snapshot. This only reads the shared hub cache.

    The load itself still checks the model. A cache can disappear after this check.
    Arbitrary configured paths and unpinned repositories are never advertised here.
    """

    from huggingface_hub import constants
    from huggingface_hub.file_download import repo_folder_name

    try:
        repo, _patterns = source(name)
        pinned = revision(repo)
        if not pinned or not on_disk(name):
            return None
        folder = local_path(name)
        if folder is None:
            return None
        hub = Path(constants.HF_HUB_CACHE).resolve()
        root = (hub / repo_folder_name(repo_id=repo, repo_type="model")).resolve()
        if root.parent != hub:
            return None
        folder = folder.resolve()
        revisions = parakeet.versions(repo) if parakeet.is_parakeet(name) else (pinned,)
        if folder.parent != root / "snapshots" or folder.name not in revisions:
            return None
        if parakeet.is_parakeet(name):
            files = (
                ["config.json", "model.safetensors"]
                if parakeet.use_mlx()
                else [
                    "config.json",
                    "vocab.txt",
                    "encoder-model.int8.onnx",
                    "decoder_joint-model.int8.onnx",
                ]
            )
        elif qwen.is_qwen(name):
            files = qwen.FILES
        elif nano.is_nano(name):
            files = nano.files_for(name)
        else:
            files = ["config.json", "preprocessor_config.json", "model.bin", "tokenizer.json"]
        total = 0
        for file in files:
            item = (folder / file).resolve(strict=True)
            # Recent hub versions share content-addressed blobs between repositories.
            trusted = item.is_relative_to(root) or item.is_relative_to(hub / "blobs")
            if not trusted or not item.is_file():
                return None
            size = item.stat().st_size
            if not size:
                return None
            total += size
        if name != nano.NATIVE:
            config = folder / "config.json"
            if config.stat().st_size > 2_000_000:
                return None
            if not isinstance(json.loads(config.read_text(encoding="utf-8")), dict):
                return None
        return total
    except (OSError, ValueError, KeyError, ImportError, RuntimeError):
        return None


def cached_models(config: TranscriptionConfig) -> list[dict[str, Any]]:
    """Known complete copies that can serve the chosen language, without a download."""

    found = []
    for choice in model_choices(config):
        if choice["value"] == "auto" or not choice["downloaded"] or not choice["speaks"]:
            continue
        name = disk_name(choice["value"])
        size = cached_copy(name)
        if size:
            found.append({"value": choice["value"], "label": choice["label"], "bytes": size})
    return found


def disk_name(model: str) -> str:
    """The model a choice by name loads ("whisper:small.en" is small.en), as on_disk takes it."""

    return model if parakeet.is_parakeet(model) else _whisper_name(model)


def runs_here(model: str) -> bool:
    """Whether the model supports this computer and its available runtimes."""

    if nano.is_nano(model):
        return nano.runtime_for(model).unsupported() is None
    return not parakeet.is_parakeet(model) or parakeet.runtime_installed()


def _whole_lines(model: str, language: str) -> dict[str, str]:
    """What to know before meetings are transcribed with a model without word times: only
    Parakeet gives them (``transcribe_words``)."""

    if parakeet.is_parakeet(model) or nano.is_nano(model):  # Nano never does meetings
        return {}
    name = qwen.LABEL if qwen.is_qwen(model) else "Whisper"
    note = f"{name} can’t split a line in which the speaker changes: it goes to one person whole"
    knows = language == AUTO_LANGUAGE or parakeet.speaks(parakeet.DEFAULT, language)
    return {"note": f"{note}. Parakeet can" if knows else note}


def meeting_model_choices(config: TranscriptionConfig) -> list[dict[str, Any]]:
    """Settings' "Transcribe meetings with": the same model as dictation (""), then the models
    by name that run here, as the Speech model picker lists them (a model written in
    config.toml by hand among them). Never Nano (experimental, for dictation only): with Nano
    for dictation, "Same as dictation" is Parakeet v3."""

    chosen = config.meeting_model or "auto"
    named = [
        {
            **choice,
            "runs": runs_here(choice["value"]),
            **_whole_lines(choice["value"], config.language),
        }
        for choice in model_choices(replace(config, model=chosen))
        if choice["value"] != "auto" and not nano.is_nano(choice["value"])
    ]
    nano_dictation = nano.dictates(config)
    same = {
        "value": "",
        "label": "Parakeet v3 (default)" if nano_dictation else "Same as dictation",
        "description": "Parakeet v3 handles meetings and voice notes by default"
        if nano_dictation
        else "The speech model above",
        "downloaded": not nano_dictation or on_disk(parakeet.DEFAULT),
        "size": approximate_size(parakeet.DEFAULT) if nano_dictation else None,
        "speaks": True,
        "runs": True,
        **({} if nano_dictation else _whole_lines(wanted(config), config.language)),
    }
    return [same, *named]


def _plain_error(exc: Exception) -> str:
    """The failure in words for the window: the network named when that is what failed."""

    text = str(exc).strip() or type(exc).__name__
    names = {type(item).__name__ for item in _chain(exc)}
    if names & {"ConnectionError", "ConnectError", "Timeout", "ReadTimeout", "ConnectTimeout"}:
        return "Couldn’t reach the model hub. Check the internet connection and try again"
    if any(isinstance(item, OSError) and item.errno == 28 for item in _chain(exc)):
        return "There isn’t enough disk space for the model"
    return text.splitlines()[0][:200]


def _chain(exc: BaseException) -> list[BaseException]:
    seen: list[BaseException] = []
    current: BaseException | None = exc
    while current is not None and current not in seen:
        seen.append(current)
        current = current.__cause__ or current.__context__
    return seen
