"""Exercise packaging contracts without a Java or Android toolchain."""

import contextlib
import importlib.util
import io
import json
import os
import shutil
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

SPEC = importlib.util.spec_from_file_location(
    "build_debug", Path(__file__).with_name("build_debug.py")
)
build_debug = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(build_debug)


class PackagingTests(unittest.TestCase):
    def test_wear_build_isolated_from_phone_models_and_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            tools = root / "tools"
            tools.mkdir()
            for name in ("android-35.jar", "r8.jar", "apksig.jar"):
                (tools / name).touch()
            with zipfile.ZipFile(tools / "aapt2.jar", "w") as archive:
                archive.writestr("aapt2", b"tool")
            javac = tools / "jdk/Contents/Home/bin/javac"
            javac.parent.mkdir(parents=True)
            javac.touch()
            (tools / "talkies-debug.p12").touch()
            lock = tools / "lock.json"
            lock.write_text(
                json.dumps(
                    {
                        name: {"sha256": "unused"}
                        for name in (
                            "android-35.jar",
                            "aapt2.jar",
                            "r8.jar",
                            "apksig.jar",
                        )
                    }
                )
            )
            shared = root / "shared/src/main/java/com/talkies/mobile/Library.java"
            shared.parent.mkdir(parents=True)
            shared.touch()
            for module in ("app", "wear"):
                main = root / module / "src/main"
                (main / "java").mkdir(parents=True)
                (main / "assets").mkdir()
                (main / "jniLibs/arm64-v8a").mkdir(parents=True)
                (main / "AndroidManifest.xml").write_text("<manifest><application/></manifest>")
                (main / "java/Test.java").touch()
                (main / "assets" / ("model.tzf" if module == "app" else "watch.txt")).write_text(
                    module
                )
                (main / "jniLibs/arm64-v8a/libmodel.so").write_text(module)
            phone_output = root / "app/build/outputs/apk/debug/talkies-debug.apk"
            phone_output.parent.mkdir(parents=True)
            phone_output.write_bytes(b"existing phone APK")
            (root / "build/standalone").mkdir(parents=True)
            sentinel = root / "build/standalone/phone-sentinel"
            sentinel.touch()
            calls = []

            def fake_run(*args):
                calls.append(args)
                if args[1] == "link":
                    output = args[args.index("-o") + 1]
                    assets = args[args.index("-A") + 1]
                    with zipfile.ZipFile(output, "w") as archive:
                        archive.writestr("AndroidManifest.xml", b"compiled watch manifest")
                        for asset in assets.iterdir():
                            archive.writestr("assets/" + asset.name, asset.read_bytes())
                elif "SignApk" in args:
                    shutil.copyfile(args[-2], args[-1])

            with (
                mock.patch.object(build_debug, "PROJECT", root),
                mock.patch.object(build_debug, "LOCK", lock),
                mock.patch.object(build_debug, "verify"),
                mock.patch.object(build_debug, "run", side_effect=fake_run),
                mock.patch.dict(os.environ, {"JAVA_HOME": str(javac.parent.parent)}),
                mock.patch("sys.argv", ["build_debug", "--wear", "--tools-dir", str(tools)]),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                build_debug.main()
            watch = root / "wear/build/outputs/apk/debug/talkies-wear-debug.apk"
            with zipfile.ZipFile(watch) as archive:
                self.assertEqual(archive.read("assets/watch.txt"), b"wear")
                self.assertNotIn("assets/model.tzf", archive.namelist())
                self.assertFalse(any(name.endswith(".so") for name in archive.namelist()))
            self.assertEqual(phone_output.read_bytes(), b"existing phone APK")
            self.assertTrue(sentinel.exists())
            manifest = root / "wear/build/standalone/AndroidManifest.xml"
            self.assertIn('package="com.talkies.wear"', manifest.read_text())
            signing = next(call for call in calls if "SignApk" in call)
            self.assertEqual(signing[-3], (tools / "talkies-debug.p12").resolve())
            compilation = next(call for call in calls if "--release" in call)
            self.assertIn(root / "wear/src/main/java/Test.java", compilation)
            self.assertIn(shared, compilation)
            self.assertNotIn(root / "app/src/main/java/Test.java", compilation)

    def test_a_missing_signing_key_stops_the_build(self):
        with tempfile.TemporaryDirectory() as temporary:
            tools = Path(temporary)
            for name in ("android-35.jar", "r8.jar", "apksig.jar"):
                (tools / name).touch()
            with zipfile.ZipFile(tools / "aapt2.jar", "w") as archive:
                archive.writestr("aapt2", b"tool")
            with (
                mock.patch.object(build_debug, "verify"),
                mock.patch.object(build_debug, "run") as run,
                mock.patch("sys.argv", ["build_debug", "--wear", "--tools-dir", str(tools)]),
                self.assertRaisesRegex(SystemExit, "deletes every recording.*--new-key"),
            ):
                build_debug.main()
            run.assert_not_called()
            self.assertFalse((tools / "talkies-debug.p12").exists())

    def test_native_libraries_and_resources_are_aligned_without_data_loss(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "dex").mkdir()
            (root / "dex/classes.dex").write_bytes(b"dex\n035\x00" + bytes(500))
            library = root / "jni/arm64-v8a/libtinyasr.so"
            library.parent.mkdir(parents=True)
            library.write_bytes(bytes(range(256)))
            with zipfile.ZipFile(root / "base.apk", "w") as archive:
                archive.writestr("AndroidManifest.xml", b"compiled manifest")
                archive.writestr("resources.arsc", b"compiled resources")
                archive.writestr("assets/asr/model.onnx", b"model weights")
            build_debug.aligned_apk(root / "base.apk", root / "dex", root / "jni", root / "out.apk")
            with zipfile.ZipFile(root / "out.apk") as archive:
                self.assertEqual(archive.read("lib/arm64-v8a/libtinyasr.so"), bytes(range(256)))
                self.assertEqual(archive.read("classes.dex"), b"dex\n035\x00" + bytes(500))
                self.assertEqual(archive.read("assets/asr/model.onnx"), b"model weights")
                for item in archive.infolist():
                    offset = item.header_offset + 30 + len(item.filename.encode()) + len(item.extra)
                    self.assertEqual(offset % (16384 if item.filename.endswith(".so") else 4), 0)
                    # Android's signer reads the declared alignment from the first two
                    # payload bytes of the ZIP alignment field, before the padding.
                    self.assertEqual(
                        struct.unpack_from("<HHH", item.extra),
                        (
                            0xD935,
                            len(item.extra) - 4,
                            16384 if item.filename.endswith(".so") else 4,
                        ),
                    )
                    self.assertEqual(item.compress_type, zipfile.ZIP_STORED)

    def test_verification_uses_local_file_header_after_signing(self):
        with tempfile.TemporaryDirectory() as temporary:
            apk = Path(temporary) / "test.apk"
            name = "lib/arm64-v8a/libtinyasr.so"
            entry = zipfile.ZipInfo(name)
            # Signers can change the local header without updating the central extra field.
            size = 16384 - 30 - len(name)
            entry.extra = struct.pack("<HHH", 0xD935, size - 4, 16384) + bytes(size - 6)
            with zipfile.ZipFile(apk, "w") as archive:
                archive.writestr(entry, b"audio")
            build_debug.verify_alignment(apk)
            with apk.open("r+b") as stream:
                stream.seek(28)
                stream.write(struct.pack("<H", size - 4))
            with self.assertRaisesRegex(ValueError, "Misaligned APK entry"):
                build_debug.verify_alignment(apk)

    def test_changed_tools_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "tool.jar"
            path.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "Checksum mismatch"):
                build_debug.verify(path, "0" * 64)


if __name__ == "__main__":
    unittest.main()
