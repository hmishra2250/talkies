#!/usr/bin/env python3
"""Verify Apple build target wiring and command routing without the iOS SDK."""

import json
import os
import plistlib
import re
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent


class AppleProjectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = subprocess.check_output(
            ["plutil", "-convert", "json", "-o", "-", HERE / "Talkies.xcodeproj/project.pbxproj"]
        )
        cls.objects = json.loads(data)["objects"]
        cls.targets = {
            value["name"]: value
            for value in cls.objects.values()
            if value["isa"] == "PBXNativeTarget"
        }

    def settings(self, name):
        config = self.objects[self.targets[name]["buildConfigurationList"]]
        return [self.objects[key]["buildSettings"] for key in config["buildConfigurations"]]

    def test_embedded_products_have_build_dependencies(self):
        host = self.targets["Talkies"]
        names = {self.objects[self.objects[key]["target"]]["name"] for key in host["dependencies"]}
        self.assertEqual(names, {"TalkiesControls", "TalkiesWatch"})
        embedded = {}
        for key in host["buildPhases"]:
            phase = self.objects[key]
            if phase["isa"] == "PBXCopyFilesBuildPhase":
                for member in phase["files"]:
                    embedded[self.objects[self.objects[member]["fileRef"]]["path"]] = phase
        self.assertEqual(embedded["TalkiesControls.appex"]["dstSubfolderSpec"], "13")
        self.assertEqual(embedded["TalkiesWatch.app"]["dstPath"], "$(CONTENTS_FOLDER_PATH)/Watch")

    def test_correct_shared_source_membership(self):
        for name, expected in {
            "TalkiesControls": {
                "Talkies/RecordingIntents.swift",
                "Talkies/RecordingActivity.swift",
            },
            "TalkiesWatch": {"Talkies/Library.swift"},
        }.items():
            target = self.targets[name]
            files = set()
            for key in target["buildPhases"]:
                phase = self.objects[key]
                if phase["isa"] == "PBXSourcesBuildPhase":
                    for member in phase["files"]:
                        source = self.objects[self.objects[member]["fileRef"]]["path"]
                        files.add(source)
                        self.assertTrue((HERE / source).is_file())
            self.assertEqual(files, expected)
            for key in target["fileSystemSynchronizedGroups"]:
                group = self.objects[key]
                self.assertTrue((HERE / group["path"]).is_dir())
                self.assertIn(
                    "Info.plist", self.objects[group["exceptions"][0]]["membershipExceptions"]
                )

    def test_platform_versions_and_extension_configuration(self):
        for settings in self.settings("TalkiesControls"):
            self.assertEqual(settings["IPHONEOS_DEPLOYMENT_TARGET"], "17.0")
            self.assertIn(
                "TALKIES_CONTROLS_EXTENSION", settings["SWIFT_ACTIVE_COMPILATION_CONDITIONS"]
            )
            self.assertEqual(settings["APPLICATION_EXTENSION_API_ONLY"], "YES")
        for settings in self.settings("TalkiesWatch"):
            self.assertEqual(settings["SDKROOT"], "watchos")
            self.assertEqual(settings["WATCHOS_DEPLOYMENT_TARGET"], "10.0")
            self.assertEqual(settings["TARGETED_DEVICE_FAMILY"], "4")
        with (HERE / "Watch/Info.plist").open("rb") as stream:
            info = plistlib.load(stream)
        self.assertTrue(info["WKApplication"])
        self.assertTrue(info["WKRunsIndependentlyOfCompanionApp"])
        self.assertEqual(
            info["WKCompanionAppBundleIdentifier"],
            self.settings("Talkies")[0]["PRODUCT_BUNDLE_IDENTIFIER"],
        )

    def test_only_iphone_links_optional_speech_engines(self):
        nano = (HERE / "NanoSupport/Nano.xcconfig").read_text()
        self.assertNotRegex(nano, r"(?m)^(OTHER_LDFLAGS|FRAMEWORK_SEARCH_PATHS)\s*=")
        for settings in self.settings("Talkies"):
            self.assertIn("$(NANO_OTHER_LDFLAGS)", settings["OTHER_LDFLAGS"])
            self.assertIn(
                "$(NANO_SWIFT_CONDITIONS)", settings["SWIFT_ACTIVE_COMPILATION_CONDITIONS"]
            )
        for name in ("TalkiesControls", "TalkiesWatch"):
            for settings in self.settings(name):
                self.assertNotIn("OTHER_LDFLAGS", settings)
                self.assertNotIn("FRAMEWORK_SEARCH_PATHS", settings)

    def test_privacy_manifests_declare_elapsed_time_use(self):
        # App Store Connect refuses uploads that read the system clock without a reason.
        for folder in ("Talkies", "Watch"):
            sources = "".join(path.read_text() for path in (HERE / folder).glob("*.swift"))
            with (HERE / folder / "PrivacyInfo.xcprivacy").open("rb") as stream:
                declared = {
                    entry["NSPrivacyAccessedAPIType"]: entry["NSPrivacyAccessedAPITypeReasons"]
                    for entry in plistlib.load(stream)["NSPrivacyAccessedAPITypes"]
                }
            used = re.search(r"\bsystemUptime\b|\bmach_absolute_time\b", sources) is not None
            reasons = declared.get("NSPrivacyAccessedAPICategorySystemBootTime", [])
            self.assertEqual(reasons, ["35F9.1"] if used else [], folder)

    def test_script_inputs_match_each_tinyasr_configuration(self):
        support = HERE / "TinySupport"
        (phase,) = [
            self.objects[key]
            for key in self.targets["Talkies"]["buildPhases"]
            if self.objects[key]["isa"] == "PBXShellScriptBuildPhase"
        ]
        for config, mode in [("Optional", "NO"), ("Tiny", "YES")]:
            self.assertIn(f"TINY_ENABLED = {mode}", (support / f"{config}.xcconfig").read_text())
            (inputs,) = phase["inputFileListPaths"]
            path = inputs.replace("$(SRCROOT)", str(HERE)).replace("$(TINY_ENABLED)", mode)
            expected = {"$(SRCROOT)/TinySupport/embed.sh"}
            if mode == "YES":
                expected.update(
                    f"$(SRCROOT)/TinySupport/Artifacts/{name}"
                    for name in ["model.tzf", "silero_vad.onnx", "LICENSE.txt"]
                )
            self.assertEqual(set(Path(path).read_text().splitlines()), expected)

    def test_shared_schemes_resolve_to_targets(self):
        for name in self.targets:
            scheme = HERE / f"Talkies.xcodeproj/xcshareddata/xcschemes/{name}.xcscheme"
            references = ET.parse(scheme).findall(".//BuildActionEntry/BuildableReference")
            self.assertEqual(len(references), 1)
            self.assertEqual(
                self.objects[references[0].attrib["BlueprintIdentifier"]]["name"], name
            )

    def test_build_script_routes_targets_and_extra_arguments(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            fake = directory / "xcodebuild"
            fake.write_text(
                '#!/bin/sh\nif [ "$1" = -version ]; then echo "Xcode 16.4"; exit 0; fi\n'
                'printf "%s\\n" "$@" > "$TALKIES_TEST_BUILD_ARGS"\n'
            )
            fake.chmod(0o755)
            env = dict(os.environ)
            env["PATH"] = str(directory) + os.pathsep + env["PATH"]
            env["TALKIES_TEST_BUILD_ARGS"] = str(directory / "arguments")
            for option, scheme, destination in [
                ([], "Talkies", "generic/platform=iOS Simulator"),
                (["--controls"], "TalkiesControls", "generic/platform=iOS Simulator"),
                (["--watch"], "TalkiesWatch", "generic/platform=watchOS Simulator"),
            ]:
                subprocess.run([str(HERE / "build.sh"), *option, "clean"], env=env, check=True)
                arguments = (directory / "arguments").read_text().splitlines()
                self.assertEqual(arguments[arguments.index("-scheme") + 1], scheme)
                self.assertEqual(arguments[arguments.index("-destination") + 1], destination)
                self.assertEqual(arguments[-2:], ["clean", "build"])


if __name__ == "__main__":
    unittest.main()
