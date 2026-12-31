"""Exercise packaging contracts without a Java or Android toolchain."""

import importlib.util
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "build_debug", Path(__file__).with_name("build_debug.py")
)
build_debug = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(build_debug)


class PackagingTests(unittest.TestCase):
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
