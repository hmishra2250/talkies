#!/usr/bin/env python3
"""Build a signed development APK using checksum-pinned standalone tools.

Use Gradle with Android SDK 35 for the normal build. The optional bootstrap here
provides a small Apple Silicon build environment without an Android Studio install.
Tools and development signing keys stay outside the repository.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import struct
import subprocess
import tarfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
LOCK = Path(__file__).with_name("tools-lock.json")


def run(*args: str | Path) -> None:
    subprocess.run([str(arg) for arg in args], check=True)


def verify(path: Path, expected: str) -> None:
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != expected:
        raise ValueError(f"Checksum mismatch for {path.name}")


def bootstrap(tools: Path, lock: dict) -> None:
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise SystemExit("--bootstrap supports Apple Silicon. Use Gradle on other hosts.")
    tools.mkdir(parents=True, exist_ok=True)
    for name, artifact in lock.items():
        target = tools / name
        if not target.exists():
            partial = target.with_suffix(target.suffix + ".part")
            run("curl", "--fail", "--location", "--retry", "2", artifact["url"], "-o", partial)
            verify(partial, artifact["sha256"])
            partial.replace(target)
        verify(target, artifact["sha256"])
    if not (tools / "jdk").exists():
        with tarfile.open(tools / "jdk.tar.gz") as archive:
            top = archive.getmembers()[0].name.split("/")[0]
            archive.extractall(tools, filter="data")
        (tools / top).rename(tools / "jdk")
    with zipfile.ZipFile(tools / "aapt2.jar") as archive:
        (tools / "aapt2").write_bytes(archive.read("aapt2"))
    (tools / "aapt2").chmod(0o755)


def aligned_apk(base: Path, dex: Path, native: Path, target: Path) -> None:
    """Store resources at four-byte offsets and native libraries at 16 KiB offsets."""
    entries: dict[str, bytes] = {}
    with zipfile.ZipFile(base) as archive:
        for name in archive.namelist():
            if not name.endswith("/"):
                entries[name] = archive.read(name)
    for path in dex.glob("*.dex"):
        entries[path.name] = path.read_bytes()
    if native.exists():
        for path in sorted(native.rglob("*.so")):
            entries["lib/" + path.relative_to(native).as_posix()] = path.read_bytes()
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, content in sorted(entries.items()):
            item = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            alignment = 16384 if name.endswith(".so") else 4
            offset = archive.fp.tell()
            padding = -(offset + 30 + len(name.encode("utf-8")) + 6) % alignment
            item.extra = struct.pack("<HHH", 0xD935, padding + 2, alignment) + bytes(padding)
            archive.writestr(item, content)
    verify_alignment(target)


def verify_alignment(target: Path) -> None:
    """The signer may rewrite local headers independently of the ZIP directory."""
    with zipfile.ZipFile(target) as archive, target.open("rb") as stream:
        for item in archive.infolist():
            if item.compress_type != zipfile.ZIP_STORED:
                continue
            stream.seek(item.header_offset + 26)
            name_size, extra_size = struct.unpack("<HH", stream.read(4))
            offset = stream.tell() + name_size + extra_size
            alignment = 16384 if item.filename.endswith(".so") else 4
            if offset % alignment:
                raise ValueError(f"Misaligned APK entry {item.filename}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--tools-dir", type=Path, default=Path.home() / ".cache/talkies/android-tools"
    )
    parser.add_argument(
        "--bootstrap",
        action="store_true",
        help="Download checksum-pinned macOS Apple Silicon tools",
    )
    parser.add_argument(
        "--new-key",
        action="store_true",
        help="Create a signing key. Needed once, before the first build",
    )
    variants = parser.add_mutually_exclusive_group()
    variants.add_argument(
        "--web-only", action="store_true", help="Build a portable APK without native libraries"
    )
    variants.add_argument(
        "--wear", action="store_true", help="Build the independent Wear OS recorder"
    )
    args = parser.parse_args()
    tools = args.tools_dir.expanduser().resolve()
    lock = json.loads(LOCK.read_text())
    if args.bootstrap:
        bootstrap(tools, lock)
    for name in ("android-35.jar", "aapt2.jar", "r8.jar", "apksig.jar"):
        if not (tools / name).is_file():
            raise SystemExit(f"Missing {name}. Run with --bootstrap or supply --tools-dir.")
        verify(tools / name, lock[name]["sha256"])
    with zipfile.ZipFile(tools / "aapt2.jar") as archive:
        if not (tools / "aapt2").exists():
            (tools / "aapt2").write_bytes(archive.read("aapt2"))
            (tools / "aapt2").chmod(0o755)
        verify(tools / "aapt2", hashlib.sha256(archive.read("aapt2")).hexdigest())
    key = tools / "talkies-debug.p12"
    if not key.exists() and not args.new_key:
        raise SystemExit(
            f"No signing key at {key}. If Talkies from an earlier build is installed anywhere, "
            "restore that key. Android refuses an update signed by another key, and uninstalling "
            "deletes every recording in the app. For a first build, run again with --new-key."
        )
    java_home = Path(os.environ.get("JAVA_HOME", tools / "jdk/Contents/Home"))
    java, javac, keytool = [java_home / "bin" / name for name in ("java", "javac", "keytool")]
    if not javac.is_file():
        raise SystemExit("Set JAVA_HOME to a JDK 17 installation or use --bootstrap.")
    module = PROJECT / ("wear" if args.wear else "app")
    main_dir = module / "src/main"
    build = module / "build/standalone" if args.wear else PROJECT / "build/standalone"
    build.mkdir(parents=True, exist_ok=True)
    for child in ("classes", "generated", "dex", "signer"):
        directory = build / child
        if directory.exists():
            shutil.rmtree(directory)
        directory.mkdir()
    ET.register_namespace("android", "http://schemas.android.com/apk/res/android")
    manifest = ET.parse(main_dir / "AndroidManifest.xml")
    manifest.getroot().set("package", "com.talkies.wear" if args.wear else "com.talkies.mobile")
    manifest.write(build / "AndroidManifest.xml", encoding="utf-8", xml_declaration=True)
    link: list[str | Path] = [
        tools / "aapt2",
        "link",
        "--manifest",
        build / "AndroidManifest.xml",
        "--min-sdk-version",
        "26",
        "--target-sdk-version",
        "35",
        "--version-code",
        "1",
        "--version-name",
        "0.1.0",
        "--debug-mode",
        "-I",
        tools / "android-35.jar",
        "--java",
        build / "generated",
        "-o",
        build / "resources.apk",
    ]
    resources = main_dir / "res"
    if resources.exists() and any(resources.rglob("*.*")):
        run(tools / "aapt2", "compile", "--dir", resources, "-o", build / "resources.zip")
        link.append(build / "resources.zip")
    if (main_dir / "assets").exists():
        link.extend(["-A", main_dir / "assets"])
    run(*link)
    sources = sorted((main_dir / "java").rglob("*.java"))
    sources += sorted((PROJECT / "shared/src/main/java").rglob("*.java"))
    sources += sorted((build / "generated").rglob("*.java"))
    run(
        javac,
        "-encoding",
        "UTF-8",
        "--release",
        "8",
        "-classpath",
        tools / "android-35.jar",
        "-d",
        build / "classes",
        *sources,
    )
    with zipfile.ZipFile(build / "classes.jar", "w") as archive:
        for path in sorted((build / "classes").rglob("*.class")):
            archive.write(path, path.relative_to(build / "classes").as_posix())
    run(
        java,
        "-cp",
        tools / "r8.jar",
        "com.android.tools.r8.D8",
        "--debug",
        "--min-api",
        "26",
        "--lib",
        tools / "android-35.jar",
        "--output",
        build / "dex",
        build / "classes.jar",
    )
    aligned_apk(
        build / "resources.apk",
        build / "dex",
        (build / "no-native" if args.web_only or args.wear else main_dir / "jniLibs"),
        build / "unsigned.apk",
    )
    if not key.exists():
        run(
            keytool,
            "-genkeypair",
            "-keystore",
            key,
            "-storetype",
            "PKCS12",
            "-storepass",
            "android",
            "-keypass",
            "android",
            "-alias",
            "talkies-debug",
            "-keyalg",
            "RSA",
            "-keysize",
            "2048",
            "-validity",
            "10000",
            "-dname",
            "CN=Talkies Local Development",
        )
        key.chmod(0o600)
    run(javac, "-cp", tools / "apksig.jar", "-d", build / "signer", PROJECT / "tools/SignApk.java")
    filename = "talkies-debug.apk"
    if args.wear:
        filename = "talkies-wear-debug.apk"
    elif args.web_only:
        filename = "talkies-web-debug.apk"
    output = module / "build/outputs/apk/debug" / filename
    output.parent.mkdir(parents=True, exist_ok=True)
    run(
        java,
        "-cp",
        os.pathsep.join([str(build / "signer"), str(tools / "apksig.jar")]),
        "SignApk",
        key,
        build / "unsigned.apk",
        output,
    )
    verify_alignment(output)
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    output.with_suffix(".apk.sha256").write_text(f"{digest}  {output.name}\n")
    print(f"Built {output} ({output.stat().st_size:,} bytes)\nSHA256 {digest}")


if __name__ == "__main__":
    main()
