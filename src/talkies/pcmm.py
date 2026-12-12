"""Pinned, opt-in Linux evaluation package for Parakeet v3. No downloads."""

import hashlib
import logging
import os
import sys
from functools import lru_cache
from pathlib import Path

ENV = "TALKIES_EXPERIMENTAL_V3_PCMM"
FILES = {
    "config.json": "666903c76b9798caf2c210afd4f6cd60b08a8dbf9800ec8d7a3bc0d2148ac466",
    "decoder_joint-model.onnx": "eea7483ee3d1a30375daedc8ed83e3960c91b098812127a0d99d1c8977667a70",
    "encoder-model.onnx": "ae31ba1adc891d82dd7570a6010f65b01d98ceecd031cde118d63e8112e67c7e",
    "vocab.txt": "d58544679ea4bc6ac563d1f545eb7d474bd6cfa467f0a6e2c1dc1c7d37e3c35d",
}


def _identity(path: Path) -> tuple[int, ...]:
    info = path.stat(follow_symlinks=False)
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@lru_cache(maxsize=8)
def _verify_file(path: Path, digest: str, identity: tuple[int, ...]) -> None:
    """Reuse successful checks only for the same unchanged file in this process."""
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError(f"Parakeet PCMM checksum mismatch for {path.name}")
    if _identity(path) != identity:
        raise ValueError("Parakeet PCMM file changed during verification")


def verify(directory: Path) -> None:
    """Only allow the evaluated graph and its three matching local files."""
    if directory.is_symlink() or {p.name for p in directory.iterdir()} != FILES.keys():
        raise ValueError("Expected a standalone four-file Parakeet PCMM directory")
    for name, digest in FILES.items():
        path = directory / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Expected a regular file for {name}")
        _verify_file(path, digest, _identity(path))


def selected(model: str) -> Path | None:
    value = os.environ.get(ENV)
    if not value or sys.platform != "linux" or model != "parakeet-tdt-0.6b-v3":
        return None
    directory = Path(value)
    if not directory.is_absolute():
        logging.getLogger(__name__).warning("Ignoring relative PCMM path. Using shipped v3.")
        return None
    return directory
