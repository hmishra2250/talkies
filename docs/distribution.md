# Distributing Talkies

## macOS: one Talkies.app in a disk image

`scripts/package-macos.sh` builds `dist/Talkies-<build>-arm64.dmg`, where `<build>` is the
version and the commit it was built from (`scripts/build-id.sh`: `0.1.0+412.g1a2b3c4d5`, with
`.dirty<time>` added when tracked files have uncommitted changes). Info.plist keeps it as
`TalkiesBuild`, with the commit count as `CFBundleVersion`. The app inside carries everything it
runs:

- its own Python 3.12, in `Contents/Resources/python`;
- the Talkies window and the meeting audio helper, in `Contents/Helpers`.

The disk image is about 97 MB and the app about 450 MB once copied, half of it MLX's GPU
kernels for Parakeet. The script leaves out what Talkies never runs (the dependencies' test
suites, headers and command-line tools, and a second copy of ONNX Runtime), strips local
symbols from the binaries before signing them, and imports every module Talkies runs from the
result before it signs (`scripts/trim-site-packages.sh` is shared with the Linux package).

A Mac needs nothing else installed except the speech model, which is not bundled (see below).
An ffmpeg executable is optional: without one, Talkies records in-process with PyAV's own LGPL
FFmpeg libraries (see [ffmpeg](#ffmpeg)).

The script downloads nothing. It uses uv's managed CPython and uv's package cache, pinned by
`uv.lock`. It installs the wheels built for the oldest macOS it supports (`--min-macos`,
default 14.2, which meetings' system audio needs). If a wheel for that macOS isn't cached, the
script stops and names it. Rerun with `--online` to let uv fetch it. Or pass
`--min-macos <this Mac's version>` to package what is cached; that app then only runs on this
macOS or later.

### Sending it to a teammate

1. Run `scripts/package-macos.sh` and send them `dist/Talkies-<version>-arm64.dmg`, with its
   checksum from `shasum -a 256 dist/Talkies-*.dmg` sent another way (a chat message, say).
   They can compare it with `shasum -a 256 ~/Downloads/Talkies-*.dmg` before opening it. Check
   the macOS the app needs first: `--min-macos` sets it, and a teammate on an older macOS can't
   open it.
2. They open the disk image and drag Talkies to Applications.
3. The build is signed ad hoc, not by a registered developer, so macOS blocks the first open.
   They click Done, then go to System Settings → Privacy & Security and click "Open Anyway".
4. Talkies appears in the menu bar. macOS asks for three permissions, each for "Talkies":
   - **Microphone**: asked on the first recording.
   - **Accessibility**: for pasting, and for keeping fn and Esc to Talkies while dictating.
   - **Input Monitoring**: for hearing the hold key.

   The menu shows which permissions are missing and opens the right pane in System Settings.
   Accessibility and Input Monitoring take effect a couple of seconds after they are allowed.
5. **The speech model.** It is not in the app. The first time, Talkies' Home page shows
   **Download the speech model** with its size (Parakeet v3 on Apple Silicon, about 2.5 GB) and a
   Download button, and the menu bar has **Download Speech Model…**. The download shows its
   progress, and Talkies uses the model as soon as it is in, without a restart. A dictation
   before then says "Download the speech model first" and opens the window at that step. It is
   cached in `~/.cache/huggingface`. An install from before v3 keeps dictating with Parakeet v2;
   Home and the menu offer **Download the better speech model** (v3), and Talkies moves to it
   once it is in, between dictations. Terminal users can still run:

   ```sh
   /Applications/Talkies.app/Contents/Resources/python/bin/python3.12 -I -m talkies download-model auto
   ```

   For telling speakers apart in meetings, run the same command with `voices` instead of `auto`.
6. **Meeting notes.** Talkies writes up meetings with a local model server (Ollama, LM Studio
   or llama.cpp) when one runs. A teammate who uses Claude Code or Codex can pick it instead
   in Settings > Write meeting notes with; Talkies says that transcripts then go to Anthropic or
   OpenAI and saves nothing until they confirm. Private meetings never leave the Mac.

### ffmpeg

Talkies records the microphone through AVFoundation and, for meetings, the speaker side from
`talkies-systap`, in one of three ways, chosen when the service starts (`audio.recorder`, or
`TALKIES_RECORDER`; `"auto"` by default):

- `talkies-mic`, the packaged microphone helper (`native/mic.swift`, `mic.py`). This is `"auto"`;
- in-process with PyAV (`capture.py`), whose wheel ships LGPL FFmpeg libraries with the
  AVFoundation input. It stands in where there is no helper;
- an `ffmpeg` process, only when it is chosen. FFmpeg's AVFoundation input keeps one waiting
  buffer and overwrites it, so on a Mac the program loses 11 to 13% of all sound, and PyAV some
  when the process is busy.

So a packaged app needs no ffmpeg executable to record. `talkies-mic` needs the
`com.apple.security.device.audio-input` entitlement, which the script gives every executable.
To check a packaged one without a microphone, `talkies-mic --test tone --seconds 2 | wc -c`
prints 64000. Transcribing files does not use
ffmpeg either; PyAV decodes those with its own LGPL libraries.

The launcher puts `Contents/Helpers` first on `PATH`, so an ffmpeg packaged there is the one
Talkies uses when it is chosen. Pass a self-contained build with `--ffmpeg /path/to/ffmpeg`. The script refuses:

- a build that loads libraries from outside the system, as Homebrew's does;
- a build made with `--enable-nonfree`, which cannot be redistributed.

An LGPL build (configured without `--enable-gpl`) is the easy one to ship: include its licence
and say where its source is. A GPL build also obliges you to offer its source.

Homebrew's ffmpeg is not suitable for any Mac but this one:

- it is GPL (`--enable-gpl`, x264, x265);
- it loads 27 dylibs from `/opt/homebrew`;
- it is built for the macOS it was installed on.

Without a packaged ffmpeg, choosing it uses the one on `PATH` (`brew install ffmpeg`); where there
is none, Settings doesn't offer it.

### Developer ID and notarization

An ad hoc app shows Gatekeeper's warning on every Mac that downloads it. To avoid that you need:

- a paid [Apple Developer Program](https://developer.apple.com/programs/) membership;
- a "Developer ID Application" certificate in your login keychain, created in Xcode → Settings
  → Accounts → Manage Certificates, or on developer.apple.com.

Then store notarization credentials once. This step prompts for an app-specific password, which
you create at account.apple.com; the script never sees it:

```sh
xcrun notarytool store-credentials talkies-notary --apple-id you@example.com --team-id TEAMID
```

and package:

```sh
scripts/package-macos.sh --sign "Developer ID Application: Your Name (TEAMID)" --notarize talkies-notary
```

The script does the following:

1. It signs every library and executable from the inside out, with the hardened runtime and a
   secure timestamp. The entitlements are:
   - `allow-unsigned-executable-memory`;
   - `device.audio-input`;
   - `automation.apple-events`;
   - `disable-library-validation`, in an ad hoc build only (see below).
2. It submits the app with `xcrun notarytool submit --keychain-profile … --wait`, then runs
   `xcrun stapler staple`.
3. It builds the disk image, signs it, and notarizes and staples that too.

Check the result with `spctl -a -vv dist/…/Talkies.app`; it should say "Notarized Developer ID".

#### Library validation

With library validation on, the hardened runtime lets Talkies load only code signed by Talkies'
own team (or by Apple). That stops a library planted where Talkies looks for one from running
with Talkies' Microphone, Accessibility and Input Monitoring permissions.

- **Developer ID build:** the entitlement that turns validation off is dropped. The script
  re-signs every dylib and Python extension module in the bundle (the wheels' onnxruntime, MLX,
  PyAV and the rest) with your identity, so all of them carry your team ID and load. Everything
  else Talkies loads comes from the system, which validation always allows; ffmpeg and the
  helpers run as processes of their own, not as libraries.
- **Ad hoc build:** it keeps `disable-library-validation`. An ad hoc signature has no team ID,
  so with validation on the app could not load even the libraries the script just signed.

This could not be tested with a real Developer ID certificate. After the first signed build,
check it before sending it: open Talkies.app, dictate once, record a short meeting, and open
the window. A library that failed validation shows in Console as a "library load disallowed by
system policy" or "different Team IDs" error for Talkies, and the step that needed it fails. If
that happens, find the library that isn't signed by your team with
`codesign -dv --verbose=2 <path>` and make sure the signing step covers it, rather than putting
the entitlement back.

The bundle's Python starts isolated (`-I`), so the working directory and `PYTHON*` variables
can't put other code ahead of Talkies' own, and it reads its notification helper only from the
signed copy in `Contents/Helpers`.

### The Mac App Store

The Mac App Store is not realistic for Talkies as it is. Every Mac App Store app must use the
App Sandbox, and App Review would block what makes Talkies useful.

- **Paste into any app.** Talkies posts ⌘V with `CGEventPost`. Apple's DTS says posting events
  is compatible with the sandbox, but App Review has rejected clipboard tools for it under
  guideline 2.4.5 ("Accessibility features should not be used for non-accessibility purposes").
  See [forum thread 820594](https://developer.apple.com/forums/thread/820594) and the
  [App Review Guidelines](https://developer.apple.com/app-store/review/guidelines/).
- **Reading the focused field.** Talkies reads it through the Accessibility API (`AXUIElement`)
  for context. The sandbox forbids "use of accessibility APIs in assistive apps"
  ([Protecting user data with App Sandbox](https://developer.apple.com/documentation/security/protecting-user-data-with-app-sandbox)),
  and DTS confirms a sandboxed app cannot use the Accessibility privilege
  ([thread 780626](https://developer.apple.com/forums/thread/780626)). This feature breaks.
- **The hold key.** A listen-only event tap works in the sandbox with Input Monitoring
  ([thread 707680](https://developer.apple.com/forums/thread/707680)). Talkies' active tap,
  which swallows fn and Esc while dictating, is not documented either way.
- **System audio for meetings.** Core Audio process taps document only the
  `NSAudioCaptureUsageDescription` prompt
  ([Capturing system audio](https://developer.apple.com/documentation/coreaudio/capturing-system-audio-with-core-audio-taps)).
  Nothing says whether they work inside the sandbox. This would need testing.
- **Helpers and Python.** These can stay, but every helper must be embedded and signed with
  `app-sandbox` plus `inherit` only
  ([Embedding a helper tool in a sandboxed app](https://developer.apple.com/documentation/xcode/embedding-a-helper-tool-in-a-sandboxed-app)).
  The localhost dashboard needs `network.server`. osascript to mute the output would need
  replacing with Core Audio. Downloading models is data, not code, which is likely acceptable
  under 2.4.5(iv).
- **Precedent.** MacWhisper's App Store edition leaves out "dictation into any text field"
  ([MacWhisper docs](https://docs.macwhisper.com/article/40-macwhisper-whisper-transcription-difference)).
  Superwhisper and Wispr Flow ship their Mac apps outside the store.

A store edition would be a reduced Talkies: dictate to the clipboard, no auto-paste, no
context. Developer ID with notarization is the route for the real app.

## Linux

Talkies for Linux ships as one Debian package, `talkies_<build>_amd64.deb`, for Ubuntu 24.04
on GNOME, on Xorg or Wayland. It needs no browser and nothing installed beforehand: apt brings the
desktop pieces, and Talkies brings its own Python.

### Building the package

On an x86_64 Linux machine with [uv](https://docs.astral.sh/uv/) and `dpkg-deb`:

```bash
scripts/package-linux.sh
```

It writes `dist/talkies_<build>_amd64.deb` (about 90 MB; about 400 MB installed). `<build>` is
the version and the commit built (`scripts/build-id.sh`, as for the Mac), and is the package's
version, so apt installs each new build over the last, and `talkies-package.json` records it,
so the first command after an upgrade sets the user up again even when the version number has
not changed. The commit count orders builds, so it needs the whole history: from a shallow clone
or a copy that isn't a git checkout, set `TALKIES_BUILD_ID` (a version without a hyphen, such as
`0.1.0+500.ci`) and `TALKIES_BUILD_NUMBER` (a whole number that grows with each build) instead.
It runs
offline: the Python is a copy of a uv-managed CPython (3.12 if installed, else 3.13; set
`TALKIES_PYTHON_VERSION` to choose), and the dependencies come from uv's cache. When the cache
lacks some of `uv.lock`'s versions, it installs the newest cached versions `pyproject.toml`
allows and lists the differences. `TALKIES_PACKAGE_ONLINE=1` lets uv download the locked
versions instead. `TALKIES_MAINTAINER="Name <email>"` sets the package's Maintainer field.

The package installs:

| Path | What it is |
| --- | --- |
| `/opt/talkies/python/` | Talkies and its dependencies in a self-contained CPython (`talkies-package.json` lists the paths below) |
| `/usr/bin/talkies` | the `talkies` command |
| `/opt/talkies/bin/talkies-window` | the window's launcher: the system Python (python3-gi) running GTK 4, libadwaita and WebKit |
| `/etc/apparmor.d/talkies-window` | lets that launcher create the user namespace WebKit's sandbox (bubblewrap) needs on Ubuntu 24.04, as Ubuntu's own profiles do for browsers |
| `/usr/lib/systemd/user/talkies.service` | the background service, enabled for each user on first run |
| `/usr/share/applications/dev.talkies.Window.desktop`, hicolor icon | Talkies in the app grid |

The speech models aren't in the package. Each user downloads them on first run.

### Installing it (for a teammate)

Copy the `.deb` over with its checksum (`sha256sum dist/talkies_*.deb`, sent another way).
They check it with `sha256sum talkies_*.deb`, then:

```bash
sudo apt install ./talkies_0.1.0+412.g1a2b3c4d5_amd64.deb
```

The `./` matters: it tells apt this is a file, so apt also installs the dependencies (GTK 4,
libadwaita, WebKitGTK, ffmpeg, xdotool, xclip and a few X11 tools; Xorg sessions paste with
the last ones). Installing loads the
AppArmor profile for the window. Nothing else needs to be set up.

### First run

Open **Talkies** from the app grid, or run `talkies` in a terminal. The first time, Talkies sets
itself up for you:

1. It enables and starts the background service (`systemctl --user status talkies`), and the
   top-bar icon (`talkies-tray`), which Ubuntu's AppIndicator extension shows at the right of
   the top bar. Without that extension (plain GNOME) there is no icon; Talkies works the same.
2. It adds the GNOME shortcuts: Ctrl+Super+Space to dictate (press, speak, press again),
   Ctrl+Super+N for a voice note and Ctrl+Super+M to paste the meeting so far.
3. The speech model. From the app grid, Talkies opens its window, whose Home page shows
   **Download the speech model** with its size and a Download button: Parakeet v3, about
   670 MB, or Whisper small.en, about 490 MB, where English dictation runs on an NVIDIA GPU
   (faster there, with about as many mistakes; see the README's Speech models). Then the
   download's progress. Talkies uses the model as soon as it is in, without a restart. From a terminal,
   `talkies` downloads the speech models there instead (up to about 1.6 GB: that model, Whisper
   small.en as a fallback, and the models that tell meeting speakers apart), showing their
   progress, then opens the window. After this, transcription runs offline.

If a download fails, for example when you're offline, press Retry in the window, or run
`talkies setup` to try again. Run `talkies doctor` to check the setup. After an upgrade, the
next `talkies` command restarts the service and the top-bar icon on the new version.

On Xorg, dictation pastes with xdotool and xclip. On Wayland ("Ubuntu", the default), GNOME asks
once to allow remote interaction (choose Share), and the hold key needs the user in the `input`
group: `sudo usermod -aG input $USER`, then log out and back in. The package doesn't change
anyone's groups. See [wayland.md](wayland.md). Talkies transcribes on the CPU. It uses an NVIDIA GPU only when the CUDA 12
cuBLAS library is installed, and falls back to the CPU without it or when the GPU fails.

### Uninstalling

First, each user who ran Talkies stops its services, while the units are still installed:

```bash
systemctl --user disable --now talkies.service talkies-tray.service
```

Then remove the package:

```bash
sudo apt remove talkies   # the program; also unloads the window's AppArmor profile
sudo apt purge talkies    # also deletes /etc/apparmor.d/talkies-window
```

`apt remove` keeps the AppArmor profile file, as Debian keeps every file in /etc until a purge.
It grants nothing then: it applies only to `/opt/talkies/bin/talkies-window`, which is gone.

Each user's own files stay until that user deletes them. Transcripts and recordings are in
`~/.local/share/talkies`, settings are in `~/.config/talkies`, and state is in
`~/.local/state/talkies`. The models are in `~/.cache/huggingface/hub`:
`models--istupakov--parakeet-tdt-0.6b-v3-onnx` (and `-v2-onnx` from before),
`models--Systran--faster-whisper-small.en`,
`models--csukuangfj--sherpa-onnx-pyannote-segmentation-3-0` and
`models--csukuangfj--speaker-embedding-models`. The shortcuts are in Settings > Keyboard >
Custom Shortcuts.
