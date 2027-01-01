# Talkies for iPhone and Android

These are development builds for in-person conversations and voice notes. Recordings live
in app-private storage on the phone. They stay there after export. Removing the app also
removes its private library, so export important audio first. The phone apps have no
Talkies account, telemetry, automatic uploads or remote microphone.

## Record a conversation

1. Ask the other people before recording. Keep the phone near the speakers.
2. Open Talkies and press **Record**. Grant the microphone when prompted. Wait for the
   running timer and check that the meter responds. Haptics depend on the device and settings.
3. Press **Stop**. Find the clip in the library. Play it, change its title, make or correct a
   local draft, or export the WAV. Search includes titles and saved draft text.
4. Listen to the end of any interrupted clip. On relaunch, Talkies tries to recover unfinished
   audio into a playable WAV. If a call or device change interrupts capture, check what was
   kept before starting a new recording. On Android and Wear OS, a **Recording stopped early**
   or **Recording did not start** notification and three long vibrations warn you. On the
   phone, the **Vibrate on start and stop** setting covers this vibration too. A saved draft
   may be wrong or incomplete.

### A quicker start

Do a short test recording in the app first. Grant microphone access, stop and play it back.
Then choose a way to start. Talkies may ask you to unlock the device.

- **iPhone, iOS 17 or later** — select **Talkies → Record or stop** in Shortcuts. On a
  supported iPhone, choose **Settings → Action Button → Shortcut** and select that shortcut.
  Hold the button once to start and again to save. You can also say “Start recording in
  Talkies” or “Stop recording in Talkies” to Siri. The action brings Talkies forward.
- **Lock Screen and Control Center** — on iOS 18 or later, edit either surface, search for
  Talkies and add **Record or stop**. Separate **Start recording** and **Stop and save**
  controls are also available. During recording, a Live Activity can show elapsed time and
  **Stop and save** on the Lock Screen or Dynamic Island. If it says **Check recording**,
  open Talkies to see the recorder’s current state.
- **Android 8 or later** — add the **Record with Talkies** home screen widget, or edit Quick
  Settings and drag the Talkies tile into place. On Android 13 or later you can also choose
  **Setup → Add recording tile**. Tap once to start and again to save. Allow notifications
  for the ongoing Stop control. With notifications off, open Talkies to stop.

In **Recording controls** on iPhone or **Setup** on Android, vibration defaults on and short
recording sounds default off. The first sound plays before the mic opens. Wait for the timer
or start vibration before speaking. Device settings can suppress sounds and vibrations.

For a compatible keyboard or Bluetooth remote, turn on **Use a recording key**. Choose
**Ctrl + Shift + R** or **F8**. Android also accepts a camera key if the phone passes it
through. Close settings and keep the recorder visible. The key pauses while you type.

Recording is intended to continue after the screen locks. This still needs verification on
physical phones. The iPhone limit is four hours. Android stops at six hours or earlier if
storage gets low. A WAV uses approximately 115 MB per hour. Neither app captures the audio
stream of a phone call or another meeting app.

## Record on a watch

- [Apple Watch](ios/Watch/README.md) on watchOS 10 or later records independently. Tap
  **Record** or use **Record or stop on watch**. Choose **Send to iPhone** on a saved clip
  and wait for confirmation. The original stays on the watch. Transcribe on the phone.
- [Wear OS](android/wear/README.md) records and plays back locally. Export needs a Files
  provider on the watch. Without one, the debug build supports copying via ADB. There is
  no automatic phone transfer.

Both watches have a two-hour limit. Test with the screen off and check a saved clip before
relying on the watch for a meeting.

## Live preview

With native TinyASR installed, choose **Start live preview** on iPhone or **Try live captions**
on Android during recording. Choose English, Russian or Ukrainian to match the speakers.
The preview starts from that point and reads the audio already being saved. It can revise
or drop words. Only the recording is saved. For a full transcript, make a draft after stopping.

Previews use extra power and only run while Talkies is visible. Leaving the recorder clears
the text. More than ten seconds of backlog or fifteen seconds without new audio stops the
preview independently of the recorder. Check the timer and meter if this happens.

## Drafts and desktop meetings

| Build | Local recognition |
| --- | --- |
| Prepared iPhone and native Android | TinyASR for English, Russian or Ukrainian. Pick one language per draft. Limit of 60 minutes. |
| iPhone with system speech | Apple Speech on supported devices and locales. Separate Speech permission required. Longer clips can stop early. |
| iPhone with optional Nano | Cohere Nano Q4, about 335 MB of weights. See the [native profile](ios/NanoSupport/README.md) for its 14 languages. |
| Android compatibility APK | Saved TinyASR drafts using Android System WebView with WebAssembly SIMD. No live captions. |

On iPhone, the prepared app selects TinyASR for supported device languages and Apple Speech
otherwise. You can switch engines. With Nano included, **Refine with Nano** creates a new
English draft from the original audio. Check **Previous draft** to compare or restore the
last version before choosing **Save changes**. Leaving the screen discards unsaved edits.
Android saves a first draft automatically. If a draft already exists, review the candidate
and choose **Keep previous** or **Use new draft**. Android keeps unsaved edits and a draft
awaiting review when you leave the screen, and shows them when you open the recording again.

For new recordings in a native TinyASR build, turn on **Make a draft automatically** and
select English, Russian or Ukrainian. This is off by default. Leave the recorder open to
work through queued clips. A new recording takes priority. Closing the app can interrupt
drafting, so reopen the clip to make a draft manually if needed. Turning the feature off
cancels pending work and keeps the audio and your edits.

Keep Talkies visible while transcribing. Android keeps the screen on until the draft ends. No remote fallback runs. Check names, numbers,
negations and owners against the audio before acting.

On iPhone choose **Share audio** and AirDrop or save to Files. On Android choose **Export
recording** and pick a destination in Files. Copy to a computer over USB or through your
chosen file service. A service can read the exported copy under its own privacy settings.
Keep the original filename and file dates when copying. This transfers only the audio.
Title edits, draft corrections and speaker names do not sync between devices.

Use the [recording inbox](../docs/recording-inbox.md) to import as a private meeting with
duplicate detection. Choose when to generate meeting notes on desktop. A successful
export only confirms the file was written. Check the desktop result before deleting anything.

## Developer builds

Open [Talkies.xcodeproj](ios/Talkies.xcodeproj) in Xcode 16 or newer with the iOS and
watchOS SDKs. Select an iPhone
simulator, or choose your signing team and connected phone. Choose a unique signing identifier
if needed. Keep the Watch companion identifier in `Watch/Info.plist` in sync with the phone
identifier and give each embedded target the matching prefix. A clean checkout starts with Apple Speech only. The prepared Xcode archive
includes TinyASR and needs no asset download. To prepare from source, use Python 3.11+,
Cargo and Rust. Run these commands from the repository root on a Mac.

```sh
rustup target add aarch64-apple-ios aarch64-apple-ios-sim x86_64-apple-ios
python3 mobile/asr/build.py --target ios
mobile/ios/build.sh clean
```

Use `mobile/ios/build.sh --watch` or `mobile/ios/build.sh --controls` to build each
embedded target separately. Run `python3 mobile/ios/test_project.py` and
`mobile/ios/Tests/run.sh` for project and host behavior checks.

To check the native engine on macOS, run `python3 mobile/asr/build.py --target macos`
followed by `mobile/ios/TinySupport/test.sh`. For the optional second engine run
`mobile/ios/prepare-nano.sh` if its assets are missing, then build with
`mobile/ios/build.sh -xcconfig "$PWD/mobile/ios/NanoSupport/Nano.xcconfig"`.

For Android, install the NDK (tested with r28c) and set `ANDROID_NDK_HOME` to its root.
Use JDK 17, Gradle 8.11.1 and SDK 35 or the [standalone Apple Silicon build](android/tools/README.md).
The native APK targets arm64-v8a and x86_64. For other architectures the standalone tool
can produce a separate compatibility APK with `--web-only`.

```sh
rustup target add wasm32-unknown-unknown aarch64-linux-android x86_64-linux-android
python3 mobile/asr/build.py --target android
node mobile/asr/test-engine.cjs
gradle -p mobile/android :app:assembleDebug :wear:assembleDebug
```

Both [TinyASR](asr/README.md) and Nano retrieve checksum-pinned inputs during preparation.
Generated weights, toolchains, keys and audio are excluded from source control. The Android
app has no Internet permission. The Android debug signature is for local testing only.

## Verification before distribution

Run the [mobile workflow](../.github/workflows/mobile.yml) and the desktop import tests.
The host tests exercise saved audio, corruption, recovery and recognition. Test actual capture
separately on each target device.

- Deny, allow and revoke the microphone. Check that launching the app alone never records.
- Record a known phrase using the foreground control and shortcut. Check the first and last
  words, the timer, start and stop haptics, and that the system mic indicator clears on stop.
- Repeat with the screen off, notification permission denied, battery saver, a call, a
  disconnected Bluetooth headset and little free space. Check for gaps and warnings.
- Force process death during a test recording. Reopen, verify recovery, edit the title and
  draft, restart, then delete the test clip and confirm it stays deleted.
- Turn preview on mid-recording, lock the phone and reopen. Check that temporary text
  clears and the saved audio includes the whole conversation. Retry with preview off.
- In airplane mode, generate and cancel drafts. Decline a replacement and verify that edits
  survive. Accept a replacement and reopen it. Export twice, import the folder twice,
  and verify one private meeting, its recorded start and unchanged source audio.
- Start from every enabled shortcut, cancel during preparation, then try a repeated or
  delayed Stop. Confirm it cannot stop a later recording. Check alerts when saving fails.
- Send the same Watch clip twice. Confirm there is one recording on the phone and any title
  or draft corrections survive. Test Wear OS export with and without a Files provider.
- Record an hour in a room and in a pocket. Measure dropped audio, heat, memory, battery and
  recognition on midrange hardware before making reliability or wearable replacement claims.
