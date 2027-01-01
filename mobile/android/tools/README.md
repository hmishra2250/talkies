# Android build tools

First [prepare native TinyASR and the offline fallback](../../README.md#developer-builds).
Without recognition assets the recorder still works, but drafts are unavailable.

The normal project uses Android Gradle Plugin 8.9.0, Gradle 8.11.1, JDK 17 and
Android SDK 35. Open `mobile/android` in Android Studio or run the following with
Gradle installed and `ANDROID_HOME` pointing to the SDK.

```sh
gradle -p mobile/android :app:assembleDebug :wear:assembleDebug
```

The phone APK is in `app/build/outputs/apk/debug/app-debug.apk` and the standalone watch
APK is in `wear/build/outputs/apk/debug/wear-debug.apk`, relative to `mobile/android`.

## Standalone build on Apple Silicon

This fallback uses AAPT2, javac, D8 and the APK signing library directly. Its first
run downloads approximately 235 MB of tools into your user cache. It never runs
`sdkmanager`, changes the system Java installation, or accepts SDK license dialogs.
Python 3.11.8 or newer and curl are required.

```sh
python3 mobile/android/tools/build_debug.py --bootstrap --new-key
```

Use `--tools-dir /path/to/tools` to change the cache location. Later builds can
omit both options. `JAVA_HOME` can select a different JDK 17 installation.

The tool versions, download URLs and SHA-256 checksums are recorded in
`tools-lock.json`. The Android 35 compilation jar is pinned to a public mirror
revision. No downloaded tool is included in the application. The APK contains
Java bytecode, resources, and the contents of `app/src/main/assets`. Optional
native libraries in `app/src/main/jniLibs/<abi>` are included with 16 KiB ZIP
alignment. Libraries must themselves support the target device's page size.

Pass `--web-only` to generate `talkies-web-debug.apk` without native libraries, even if
they have already been built. This package can install on other CPU architectures. Drafts
require WebAssembly SIMD in Android System WebView. Live captions require a native build.
Both packages share an application ID. Back up recordings before switching builds.

Pass `--wear` to build only the [watch app](../wear/README.md). Its output is
`wear/build/outputs/apk/debug/talkies-wear-debug.apk`. No recognition assets are used.

By default the script writes `app/build/outputs/apk/debug/talkies-debug.apk` and its checksum.
It checks APK v2 and v3 signatures after signing. The known debug key password
provides no production signing security.

### Keep the signing key

`--new-key` creates `talkies-debug.p12` in the tools directory, which is a cache by
default. Copy it somewhere safe before putting a build on any phone or watch. Android
only updates an app signed by the same key. With another key the only way forward is to
uninstall, and that deletes every recording in the app. Backups are off, so nothing
restores them. If the key is missing the script stops instead of quietly making another.

Gradle signs with its own debug key, normally `~/.android/debug.keystore`, and CI makes a
new one for every run. A Gradle build therefore cannot replace a standalone build, or the
reverse. Choose one way for each device. Export the recordings you need before changing.

```sh
adb install -r mobile/android/app/build/outputs/apk/debug/talkies-debug.apk
python3 mobile/android/tools/test_build_debug.py
python3 mobile/android/tools/test_local.py
```

The five host packaging tests cover watch isolation, a missing signing key, resource and native-library alignment, content
preservation and rejection of modified tools. The builder checks the offsets in local
ZIP headers again after signing. These checks do not exercise Android audio,
permissions, WebView execution, UI rendering or device lifecycle behavior.

The JVM test runner compiles the library and draft validator against Java 8 and
Android 35. It exercises recovery, filenames, metadata, deletion, format rejection
and complete PCM chunk coverage. Pass the same `--tools-dir` used for the build.
