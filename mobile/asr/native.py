"""Compile the verified TinyASR tree as native libraries. No extra Cargo dependencies."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
IOS = HERE.parent / "ios/TinySupport/Artifacts"
ANDROID = HERE.parent / "android/app/src/main"
ABIS = {"arm64-v8a": "aarch64-linux-android", "x86_64": "x86_64-linux-android"}
APPLE_TARGETS = ("aarch64-apple-ios", "aarch64-apple-ios-sim", "x86_64-apple-ios")


def build_native(args, runtime: Path, models: Path, cache: Path) -> None:
    build = cache / "native"
    env = dict(os.environ, RUSTC=args.rustc)
    if args.target == "android":
        if not args.ndk:
            raise SystemExit("Set ANDROID_NDK_HOME or pass --ndk /path/to/ndk.")
        targets = list(ABIS.values())
    elif args.target == "ios":
        targets = list(APPLE_TARGETS)
        env["IPHONEOS_DEPLOYMENT_TARGET"] = "17.0"
    else:
        targets = [("aarch64" if platform.machine() == "arm64" else "x86_64") + "-apple-darwin"]

    command = [
        args.cargo,
        "build",
        "--release",
        "--offline",
        "--features",
        "c-api",
        "--lib",
        "--manifest-path",
        runtime / "Cargo.toml",
        "--target-dir",
        build,
    ]
    for target in targets:
        command.extend(["--target", target])
    subprocess.run(command, check=True, env=env)
    libs = {t: build / t / "release/libtinyasr.a" for t in targets}

    if args.target == "android":
        link_android(args.ndk, runtime, libs)
        return

    include = IOS / "include"
    include.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(runtime / "include/tinyasr.h", include / "tinyasr.h")
    (include / "module.modulemap").write_text('module CTinyASR { header "tinyasr.h" export * }\n')
    shutil.copyfile(models / "en-ru-uk.tzf", IOS / "model.tzf")
    shutil.copyfile(models / "silero_vad.onnx", IOS / "silero_vad.onnx")
    shutil.copyfile(HERE / "THIRD_PARTY_NOTICES.txt", IOS / "LICENSE.txt")
    if args.target == "ios":
        (IOS / "iphoneos").mkdir(exist_ok=True)
        (IOS / "iphonesimulator").mkdir(exist_ok=True)
        shutil.copyfile(libs[targets[0]], IOS / "iphoneos/libtinyasr.a")
        subprocess.run(
            [
                "lipo",
                "-create",
                libs[targets[1]],
                libs[targets[2]],
                "-output",
                IOS / "iphonesimulator/libtinyasr.a",
            ],
            check=True,
        )
        # Let an unprepared source checkout continue to build with system speech alone.
        shutil.copyfile(IOS.parent / "Tiny.xcconfig", IOS / "Prepared.xcconfig")
    else:
        (IOS / "macos").mkdir(exist_ok=True)
        shutil.copyfile(libs[targets[0]], IOS / "macos/libtinyasr.a")
    print(f"Prepared {args.target} TinyASR in {IOS}")


def link_android(ndk: Path, runtime: Path, libs: dict[str, Path]) -> None:
    host = {"Darwin": "darwin-x86_64", "Linux": "linux-x86_64"}.get(platform.system())
    if not host:
        raise SystemExit("Build Android native libraries on macOS or Linux.")
    clang = ndk / "toolchains/llvm/prebuilt" / host / "bin/clang"
    if not clang.is_file():
        raise SystemExit(f"Android NDK compiler missing at {clang}")
    for abi, target in ABIS.items():
        directory = ANDROID / "jniLibs" / abi
        directory.mkdir(parents=True, exist_ok=True)
        name = "libtalkies_tinyasr.so"
        subprocess.run(
            [
                clang,
                f"--target={target}26",
                "-O3",
                "-shared",
                "-fPIC",
                "-Wall",
                "-Werror",
                "-Wl,-z,defs",
                "-Wl,-z,max-page-size=16384",
                "-Wl,--exclude-libs,ALL",
                "-Wl,--gc-sections",
                "-Wl,-s",
                f"-Wl,-soname,{name}",
                "-I",
                runtime / "include",
                ANDROID / "cpp/tinyasr_jni.c",
                libs[target],
                "-ldl",
                "-llog",
                "-lm",
                "-o",
                directory / name,
            ],
            check=True,
        )
        print(f"Linked {abi} {name}")
