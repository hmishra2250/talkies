# Distributing Talkies

Talkies is released as two files: a disk image for Macs with Apple silicon and a package for
Ubuntu 24.04. `.github/workflows/release.yml` builds both from a tag and leaves them in a draft
release. The rest of this page is how each is built, checked, installed and removed.

## Trying a change before release

For a pull request from a branch in this repository, include `[mac-preview]` in its description
when opening the PR. The next CI run builds the proposed merge on Apple silicon, mounts its
disk image and runs the checks in `scripts/check-dmg.sh`. Editing the description alone doesn't
start a run.

On the run's **Summary** page, download **Talkies-mac-preview-…** under **Artifacts** within
14 days. Unzip it and run `shasum -a 256 -c SHA256SUMS.txt` in the extracted folder. The image
is signed ad hoc. Expect a macOS warning. This build is for testing reviewed changes and has
no Apple notarization or automatic updates. It uses no release credentials and publishes no
release. Check the test jobs separately before trying it.

## Checking first-run screens

Every PR and release CI run opens the production dashboard in headless Chrome, in a disposable
profile, with controlled microphone, permission and model states. The **onboarding-…** artifact
contains screenshots and `summary.json` for both desktop layouts, light and dark, at normal and
150% size. The check exercises failed-download retry and the rehearsal field and rejects blank
panes, unreachable primary buttons, horizontal overflow and browser errors.

Run `python scripts/check-onboarding.py build/onboarding --browser /path/to/chrome` with the
project environment and Node 24. Chrome's built-in debugging interface is used without browser
packages. Model downloads, device signals and delivered rehearsal words are fixtures. These
screens do not verify macOS permission dialogs, real microphone recognition or native pasting.
Keep the packaged Mac opening and speech tests, and verify denial and recovery in a disposable
Mac account before release.

## Checking an older macOS

Talkies is built and tested on macOS 26 and supports macOS 14. Every PR and release CI run also
installs it from source on macOS 15, the oldest Mac GitHub still offers, loads every module, starts
the service on an empty history and runs `talkies doctor` (`scripts/check-older-mac.py`). That
catches a Python module that needs a newer macOS to load. It doesn't open the packaged app or its
Swift window, ask for a permission, record or paste, and nothing checks macOS 14 itself: try the
disk image on one before a release.

## Releasing: what only the owner can do

Once, in this order:

The Mac distribution uses Apple's [Developer ID and notarization workflow](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution).

1. Join the [Apple Developer Program](https://developer.apple.com/programs/) (paid, yearly). Note
   the ten-character Team ID under Membership details.
2. Make the certificate: Xcode → Settings → Accounts → Manage Certificates → + → **Developer ID
   Application**. Check that it is there with `security find-identity -v -p codesigning`.
3. Make an app-specific password for the notary at [account.apple.com](https://account.apple.com)
   (Sign-In and Security), and store it on this Mac as the profile `talkies-notary`:

   ```sh
   xcrun notarytool store-credentials talkies-notary --apple-id you@example.com --team-id TEAMID
   ```

4. Build, sign and notarize once here, and try the result before anyone else gets it (see
   [Library validation](#library-validation)):

   ```sh
   scripts/package-macos.sh --sign "Developer ID Application: Your Name (TEAMID)" --notarize talkies-notary
   scripts/check-dmg.sh --release dist/Talkies-*-arm64.dmg
   ```

5. In Keychain Access, export the certificate with its private key as a `.p12` file, with a
   password. On GitHub, under Settings → Environments, make an environment called `release`, let
   only tags matching `v*` use it, and give it these five secrets. Then delete the `.p12` file.

   | Secret | What it is |
   | --- | --- |
   | `MACOS_CERTIFICATE_P12` | the file, as text: `base64 -i certificate.p12 \| pbcopy` |
   | `MACOS_CERTIFICATE_PASSWORD` | the password you gave the file |
   | `APPLE_ID` | the Apple Account's email address |
   | `APPLE_TEAM_ID` | the Team ID |
   | `APPLE_APP_PASSWORD` | the app-specific password from step 3 |

   A tag build requires all five secrets. Missing signing credentials stop the Mac job before
   packaging. A manual workflow rehearsal with none of them can still produce an ad hoc image
   for testing. With only some secrets, either workflow stops and names the missing ones.

For each release:

1. Set the version in `pyproject.toml` and `src/talkies/__init__.py`, run `uv lock`, commit, and
   push `main`. A second preview of the same version (`-preview.2` after `-preview.1`) needs no
   change: builds are told apart by their commit. pip can't tell them apart, though. It leaves a
   wheel alone when the same version is installed, so people who use the Python package have to add
   `--force-reinstall`. The version after 0.1.0 preview 2 is 0.2.1 (0.2.0 was built but not published): the tag `v0.1.0`
   belongs to a commit from before the previews.
   Write what changed for the people who use it in `docs/releases/VERSION.md`. The draft's notes
   are made from it, and from the commits' subjects where there is no such file.
2. If you like, build and check both files here before anybody sees a tag, from that very commit
   with nothing uncommitted. Each build takes ten to twenty minutes, and nothing is installed or
   opened. `scripts/release-tag.sh v0.2.1` says whether the tag will be accepted.

   ```sh
   scripts/package-macos.sh && scripts/check-dmg.sh dist/Talkies-*.dmg   # on a Mac
   TALKIES_PACKAGE_ONLINE=1 scripts/package-linux.sh   # on Ubuntu, with the versions in uv.lock
   docker run --rm -v "$PWD/dist:/debs:ro" -v "$PWD/scripts/check-deb.sh:/check-deb.sh:ro" \
     ubuntu:24.04 bash /check-deb.sh "/debs/$(basename dist/talkies_*_amd64.deb)"
   ```

   Where uv's cache lacks something, the Mac's build stops and names it: add `--online`. This is a
   rehearsal: what is released is built again from the tag. A commit added or squashed afterwards
   gives the files another name.
3. Tag that commit and push the tag. A tag that doesn't name the version in the code is refused.

   ```sh
   git tag -a v0.2.1 -m "Talkies 0.2.1" && git push origin v0.2.1      # or v0.2.1-preview.1
   ```

4. Wait for the Release workflow. It runs the tests, builds every file, installs the Ubuntu package
   in a clean container over the one released before, reinstalls the same build, removes it,
   checks the Mac app inside the disk
   image and opens it on another machine, and makes a **draft** release with checksums, the licences
   in each file and a parts list (SBOM). Both apps also write down two known sentences. The Ubuntu
   package uses Parakeet v3 and the Mac app uses Whisper small.en. Parakeet on a Mac still needs a
   separate test. When any check fails there is no draft. It never publishes or changes a release
   that is published.
   Ubuntu checks compare recordings, configuration and an existing History database immediately
   after installation, upgrade and reinstall, and after removal. The package check uses an
   archived synthetic History fixture, separate from the disposable speech-test profile.
   Before changing a draft, `scripts/check-release.py` requires one signed Mac image and one
   Ubuntu package with the same clean build, the matching Python wheel, constraints, licences
   and SBOM. It verifies every asset against `SHA256SUMS.txt` and rejects missing, empty,
   duplicated or linked assets. The Mac job separately checks the actual Developer ID
   signature, Gatekeeper acceptance and stapled notarization tickets with `--release`.
5. Open the draft on GitHub, read the notes through, and download and try the disk image and the
   Ubuntu package: on a Mac without ffmpeg, go through setup to the first dictation.
6. Click **Publish release**. From then on Talkies offers it to people who check for updates.
   Previews are offered while there is no full release yet, and after that only to
   `talkies update --previews`.
7. Point the README's download links at it. They name one release each (preview 2 now), so they
   keep offering that one until they are changed. Put the sizes of its files there and on this page.

A release also carries Talkies as a Python package, as the previews did: the wheel, and
`Talkies-constraints.txt` with the library versions in `uv.lock` (`scripts/release-wheel.sh` makes
them, and installs them with pip once). It gives the `talkies` command alone. A wheel is named
after the version only, so two previews of 0.1.0 have wheels of the same name: they belong with
the constraints of their own release. The previews' source kit isn't made again, because GitHub adds
the source to every release, with the same install scripts.

The first signed release can't be offered to earlier copies of the Mac app: those are signed ad
hoc, so they have no team to compare it with, and Talkies tells their users to download it from
GitHub. Quit the old copy, replace it in Applications and reopen the installed copy. Preserve
the existing recordings and settings. The app's access check guides permission recovery if
macOS treats the new signature as a different installation. Only macOS can grant those approvals.
The generated release notes include these migration steps. With the second signed release,
check that **Settings → Updates** in the first installs it. That step has
only been tested with pretend signatures.

To rehearse without a tag, run the workflow by hand (Actions → Release → Run workflow). It does
everything except the draft, and the files are at the foot of the run's page. If the `release`
environment only admits tags, the Mac job will be refused there.

For a local release candidate, use `scripts/check-dmg.sh --release FILE.dmg`. An ad hoc image
is rejected before mounting. Keep `scripts/check-dmg.sh FILE.dmg` for ordinary local previews.
Neither check installs or opens the app. The portable release-file check does not verify Apple
signatures on Linux, so it supplements the Mac check and the separate packaged-app opening job.

## macOS: one Talkies.app in a disk image

`scripts/package-macos.sh` builds `dist/Talkies-<build>-arm64.dmg`, where `<build>` is the
version and the commit it was built from (`scripts/build-id.sh`: `0.1.0+412.g1a2b3c4d5`, with
`.dirty<time>` added when tracked files have uncommitted changes). Info.plist keeps it as
`TalkiesBuild`, with the commit count as `CFBundleVersion`. The app inside carries everything it
runs:

- its own Python 3.12, in `Contents/Resources/python`;
- Talkies' own programs, in `Contents/Helpers`: one for each Swift file in `src/talkies/native`.
  That folder is the only list of them, and a build with one missing, unsigned or unable to start
  fails (`scripts/build-mac-helpers.py --check`).
- The [native Nano runtime](nano-local-fast.md) and its licences in
  `Contents/Resources/transcribe-cpp-0.6.0-macos-arm64-metal`. The builder verifies
  the upstream files, signs the libraries with Talkies and records their resulting
  hashes inside the signed app. It checks that the signed interpreter can load the
  library. The packaged worker accepts only this copy. The model downloads separately.

An ad hoc build measured 86 MiB for the disk image and 399 MiB for the app, about half MLX's GPU
kernels for Parakeet. The script leaves out what Talkies never runs (the dependencies' test
suites, headers and command-line tools, and a second copy of ONNX Runtime), strips local
symbols from the binaries before signing them, and imports every module Talkies runs from the
result before it signs (`scripts/trim-site-packages.sh` is shared with the Linux package).

`Contents/Resources/THIRD-PARTY-LICENCES.txt` lists every Python package and library in the app,
the fonts and the native Nano runtime, with their licences (`scripts/licences.py`); the Ubuntu package has the same in
`/usr/share/doc/talkies`. PyAV's wheels also carry x264 and x265, which are GPL and which Talkies
never uses. Both packages have small libraries in their place that answer "no encoder", so
FFmpeg loads and every file still opens.

A Mac needs nothing else installed except the speech model, which is not bundled (see below).
An ffmpeg executable is optional: without one, Talkies records in-process with PyAV's own LGPL
FFmpeg libraries (see [ffmpeg](#ffmpeg)).

The script builds offline by default. It uses a verified native runtime from a
local source installation or downloads the pinned release from GitHub into the
build folder with `--online`. It stages a private copy of uv's managed CPython,
resolving directory aliases and rejecting links that point outside the copy before
trimming. It uses uv's package cache, pinned by
`uv.lock`. It installs the wheels built for the oldest macOS it supports (`--min-macos`,
default 14.2, which meetings' system audio needs). If a wheel for that macOS isn't cached, the
script stops and names it. Rerun with `--online` to let uv fetch it. Or pass
`--min-macos <this Mac's version>` to package what is cached; that app then only runs on this
macOS or later.

### Sending it to a teammate

1. Run `scripts/package-macos.sh` and send them `dist/Talkies-<build>-arm64-adhoc.dmg`, with its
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
   Accessibility and Input Monitoring take effect a few seconds after they are allowed: Talkies
   starts again by itself if macOS needs that, and its window says so.
5. **The speech model.** It is not in the app. The first time, Talkies' Home page shows
   **Download the speech model** with its size (Parakeet v3 on Apple Silicon, about 1.3 GB, or Cohere
   Nano and then Parakeet, 2.2 GB) and a Download button, and the menu bar has **Download Speech Model…**. The download shows its
   progress, and Talkies uses the model as soon as it is in, without a restart. A dictation
   before then says "Download the speech model first" and opens the window at that step. It is
   cached in `~/.cache/huggingface`. An install from before v3 keeps dictating with Parakeet v2;
   Home and the menu offer **Download the better speech model** (v3), and Talkies moves to it
   once it is in, between dictations. Terminal users can still run (see 7 for the command):

   ```sh
   talkies download-model auto
   ```

   For telling speakers apart in meetings, run the same command with `voices` instead of `auto`.
6. **Meeting notes.** Talkies writes up meetings with a local model server (Ollama, LM Studio
   or llama.cpp) when one runs. A teammate who uses Claude Code or Codex can pick it instead
   in Settings > Meetings > Write meeting notes with; Talkies says that transcripts then go to Anthropic or
   OpenAI and saves nothing until they confirm. Private meetings never leave the Mac.
7. **The `talkies` command.** The disk image puts none in place. **Settings › Connections ›
   Terminal command** does, with one press: a small script at `~/.local/bin/talkies` that runs the
   app's own Python (`Contents/Resources/python/bin/python3.12 -I -m talkies`). It is never put over
   another program's file, still works after an update or once a moved app was opened again, and is
   taken away in the same place. If your shell doesn't look in that folder, the line to add is shown.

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

An ad hoc app shows Gatekeeper's warning on every Mac that downloads it, and can't update itself.
Signing with a Developer ID avoids both: the certificate and the notary's password are steps 1 to
3 [above](#releasing-what-only-the-owner-can-do), and step 4 is the command. `--keychain` names
the keychain that holds them when it isn't the login one, as in the release workflow
(`scripts/release-keychain.sh`). The script does the following:

1. It signs every library and executable from the inside out, with the hardened runtime and a
   secure timestamp. The entitlements are:
   - `allow-unsigned-executable-memory`;
   - `device.audio-input`;
   - `automation.apple-events`;
   - `disable-library-validation`, in an ad hoc build only (see below).
2. It submits the app with `xcrun notarytool submit --keychain-profile … --wait`, then runs
   `xcrun stapler staple`.
3. It builds the disk image, signs it, and notarizes and staples that too.

Check the result with `scripts/check-dmg.sh dist/Talkies-<build>-arm64.dmg`. It asks Gatekeeper,
looks for the stapled tickets, and runs the app's Python from the disk image, with a home folder of
its own.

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

### Uninstalling the Mac app

Quit Talkies and drag it from Applications to the Bin. If **Open at Login** was on, that leaves its
login item behind, the `talkies` command if you had it put in place, and Talkies in the files of
the AI assistants you connected. To take those and the helpers Talkies made for itself out as well,
run this first:

```sh
/Applications/Talkies.app/Contents/Resources/python/bin/python3.12 -I -m talkies uninstall
```

It says what stays and what `--delete-data` does, as [on Linux](#uninstalling). The permissions
stay listed in System Settings → Privacy & Security until they are removed there, or with
`tccutil reset All dev.talkies.app`.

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

## Updates

**Settings → Updates**, **Check for Updates…** in the menu, and `talkies update` ask GitHub's API
which releases there are (`src/talkies/updater.py`). Nothing asks by itself unless the user turns
on **Checks for updates once a day**, which is off by default. The request carries no identifier
and no version, only `Talkies` as the client's name.

Talkies downloads the file for this kind of install and refuses it, saying why, unless its SHA-256
matches both `SHA256SUMS.txt` and the digest GitHub gives, where there is one. Then:

- **Mac, from the disk image:** the new app must be whole and signed by the same Apple team as the
  running one. Then the user can install it: Talkies quits, the new app takes the old one's place,
  and it opens again. An ad hoc copy has no team, so its user is told to download it by hand.
- **Ubuntu package:** installing needs a password, so the user is given the `apt` command to run.
- **From source, or `uv tool`:** nothing is downloaded; the user is given the command to run.

So a release's files must keep the names the scripts give them, and its `SHA256SUMS.txt`.
To try an update out, `TALKIES_UPDATE_API` names a test server in GitHub's place; only
`http://127.0.0.1` is accepted (`tests/test_updater.py` has one).

## Linux

Talkies for Linux ships as one Debian package, `talkies_<build>_amd64.deb`, for Ubuntu 24.04
on GNOME, on Xorg or Wayland. It needs no browser and nothing installed beforehand: apt brings the
desktop pieces, and Talkies brings its own Python.

### Building the package

On an x86_64 Linux machine with [uv](https://docs.astral.sh/uv/), `dpkg-deb` and a C compiler
(`build-essential`):

```bash
scripts/package-linux.sh
```

It writes `dist/talkies_<build>_amd64.deb` (about 79 MB; about 367 MB installed). `<build>` is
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
versions instead. The package's Maintainer field is Talkies at its GitHub address, unless
`TALKIES_MAINTAINER="Name <email>"` names another; it is never taken from git.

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

`scripts/check-deb.sh` checks a package in a clean container, never on a machine that has Talkies:
it installs it with its dependencies, runs it as a user, upgrades an older package if given one,
and removes and purges it, and fails if anything but the user's own files is left. Given the
recordings in `tests/data/speech`, it also has the package fetch its speech model and write one
down. The command is at the top of the script.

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
   670 MB, or a Whisper where English dictation runs on an NVIDIA GPU (faster there; see the
   README's Speech models): large-v3-turbo, about 1.6 GB, on one with 6 GB of memory, otherwise
   small.en, about 490 MB. Then the
   download's progress. Talkies uses the model as soon as it is in, without a restart. From a terminal,
   `talkies` downloads the speech models there instead (about 1.6 GB, or 2.5 GB with
   large-v3-turbo: that model, Whisper small.en as a fallback, and the models that tell meeting
   speakers apart), showing their
   progress, then opens the window. After this, transcription runs offline.

If a download fails, for example when you're offline, press **Try again** in the window, or run
`talkies setup` to try again. Run `talkies doctor` to check the setup. After an upgrade, the
next `talkies` command (opening Talkies is one) restarts the service and the top-bar icon on the new
version. While anything is being recorded, transcribed or written up it leaves them alone, the window
says that an update is waiting (a notification does too, once), and the next command that finds
Talkies idle restarts them. The same goes for the setup itself, when another Talkies is busy as the
package is first opened.

On Xorg, dictation pastes with xdotool and xclip. On Wayland ("Ubuntu", the default), GNOME asks
once to allow remote interaction (turn on Allow Remote Interaction, then choose Share), and the hold
key needs the user in the `input` group: `sudo usermod -aG input $USER`, then log out and back in.
The package doesn't change anyone's groups. See [wayland.md](wayland.md). Talkies transcribes on the
CPU. It uses an NVIDIA GPU only when the CUDA 12 cuBLAS library is installed, and falls back to the
CPU without it or when the GPU fails.

### Uninstalling

First, each user who ran Talkies runs this, while the package is still installed:

```bash
talkies uninstall            # --dry-run lists what would go and stay, and changes nothing
```

It stops the background service and the top-bar icon, takes Talkies' shortcuts out of GNOME's,
and deletes the helpers and runtimes Talkies made for itself. It refuses while something is being
recorded or saved. Then remove the package:

```bash
sudo apt purge talkies    # apt remove does the same, but keeps /etc/apparmor.d/talkies-window
```

A package removed without the first step leaves the user's service enabled with nothing to start,
and the shortcuts in Settings > Keyboard > Custom Shortcuts.

Each user's own files stay, and `talkies uninstall` lists them with their sizes: recordings,
meetings and notes in `~/.local/share/talkies`, history in `~/.local/state/talkies`, settings in
`~/.config/talkies`, and the speech models in `~/.cache/huggingface/hub`, by name, because other
programs may use the same ones. `talkies uninstall --delete-data` deletes those too, once "delete
my recordings" is typed at a terminal. No flag skips that question, and it can't be undone.
