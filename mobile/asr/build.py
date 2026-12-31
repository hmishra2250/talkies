#!/usr/bin/env python3
"""Build pinned offline TinyASR runtimes and language assets for Talkies."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
REVISION = "0b8ad96c026b90e3d47e20fa2b3d7b0c87a68239"
WEIGHTS = {
    "en-ru-uk.tzf": (
        "5215d4e6c90b9c119f1267862d83833ba5b6ea9c28c5df4ebefe4265e26f2f53",
        "78ab8bfdf294829dcc804ec9403283bb9ce4e69483ea59812c49ea5934b7ee69",
    ),
    "silero_vad.onnx": (
        "4f4fd094f7d05a852d037c5c190c91fd2c0b87047f4f788da63ad7322e7fbc13",
        "f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31",
    ),
}


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fetch(url: str, path: Path, expected: str) -> None:
    if path.is_file() and digest(path) == expected:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    request = urllib.request.Request(url, headers={"User-Agent": "Talkies-mobile-build"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response, partial.open("wb") as out:
            shutil.copyfileobj(response, out)
        if digest(partial) != expected:
            raise ValueError(f"Checksum mismatch for {path.name}")
        partial.replace(path)
    finally:
        partial.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=ROOT.parent / "talkies-lab/mobile-build/asr")
    parser.add_argument(
        "--runtime", type=Path, help="Optional existing, pinned TinyASR source tree"
    )
    parser.add_argument("--models", type=Path, help="Optional existing expanded model directory")
    parser.add_argument("--rustc", default=os.environ.get("RUSTC", "rustc"))
    parser.add_argument("--cargo", default=os.environ.get("CARGO", "cargo"))
    parser.add_argument(
        "--target",
        choices=("ios", "macos", "android", "web"),
        default="web",
        help="Android includes the WebAssembly fallback. macOS builds the Swift host test library.",
    )
    parser.add_argument("--ndk", type=Path, default=os.environ.get("ANDROID_NDK_HOME"))
    args = parser.parse_args()
    cache = args.cache.expanduser().resolve()
    runtime = args.runtime.resolve() if args.runtime else cache / "tinyasr"
    sources = json.loads((HERE / "sources.json").read_text())

    def source(item: tuple[str, str]) -> None:
        name, sha = item
        path = runtime / name
        if args.runtime:
            if not path.is_file() or digest(path) != sha:
                raise ValueError(f"Source differs from pinned revision: {name}")
        else:
            fetch(
                f"https://raw.githubusercontent.com/dkaraush/tinyasr/{sources['revision']}/{name}",
                path,
                sha,
            )

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(source, sources["files"].items()))
    models = args.models.resolve() if args.models else cache / "models"
    models.mkdir(parents=True, exist_ok=True)
    for name, (compressed_sha, expanded_sha) in WEIGHTS.items():
        target = models / name
        if not target.is_file() or digest(target) != expanded_sha:
            if args.models:
                raise ValueError(f"Model differs from pinned revision: {name}")
            compressed = models / (name + ".gz")
            fetch(
                f"https://huggingface.co/TelegramMessenger/TinyASR/resolve/{REVISION}/models/{name}.gz",
                compressed,
                compressed_sha,
            )
            partial = target.with_name(name + ".partial")
            with gzip.open(compressed, "rb") as src, partial.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            if digest(partial) != expanded_sha:
                partial.unlink(missing_ok=True)
                raise ValueError(f"Expanded checksum mismatch: {name}")
            partial.replace(target)

    if args.target != "web":
        from native import build_native

        build_native(args, runtime, models, cache)
        if args.target != "android":
            return

    bridge = cache / "bridge"
    (bridge / "src").mkdir(parents=True, exist_ok=True)
    manifest = (
        '[package]\nname="talkies-tiny"\nversion="0.1.0"\nedition="2024"\n'
        '[lib]\ncrate-type=["cdylib"]\n[dependencies]\n'
        f"tinyasr={{path={json.dumps(str(runtime))}}}\n"
        '[profile.release]\nopt-level=3\nlto="thin"\ncodegen-units=1\npanic="abort"\nstrip="symbols"\n'
    )
    (bridge / "Cargo.toml").write_text(manifest)
    shutil.copyfile(HERE / "bridge.rs", bridge / "src/lib.rs")
    shutil.copyfile(models / "silero_vad.onnx", bridge / "src/silero_vad.onnx")
    env = dict(os.environ)
    env["RUSTC"] = args.rustc
    env["RUSTFLAGS"] = (
        env.get("RUSTFLAGS", "") + " -C target-feature=+simd128 -C link-arg=--max-memory=536870912"
    )
    subprocess.run(
        [
            args.cargo,
            "build",
            "--offline",
            "--release",
            "--target",
            "wasm32-unknown-unknown",
            "--manifest-path",
            str(bridge / "Cargo.toml"),
        ],
        env=env,
        check=True,
    )
    assets = ROOT / "mobile/android/app/src/main/assets/asr"
    assets.mkdir(parents=True, exist_ok=True)
    for source_path, name in (
        (bridge / "target/wasm32-unknown-unknown/release/talkies_tiny.wasm", "tiny.wasm"),
        (models / "en-ru-uk.tzf", "model.tzf"),
        (HERE / "engine.js", "engine.js"),
        (HERE / "THIRD_PARTY_NOTICES.txt", "LICENSE"),
    ):
        shutil.copyfile(source_path, assets / name)
    if args.target == "android":
        shutil.copyfile(models / "silero_vad.onnx", assets / "silero_vad.onnx")
    record = {
        "source": sources["revision"],
        "weights": REVISION,
        "compiler": subprocess.check_output([args.rustc, "--version"], text=True).strip(),
        "files": {
            p.name: {"sha256": digest(p), "bytes": p.stat().st_size}
            for p in assets.iterdir()
            if p.is_file() and not p.name.startswith(".") and p.name != "build.json"
        },
    }
    (assets / "build.json").write_text(json.dumps(record, indent=2) + "\n")
    print(f"Built offline draft assets in {assets}")


if __name__ == "__main__":
    main()
