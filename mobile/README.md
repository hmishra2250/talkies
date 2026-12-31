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
   kept before starting a new recording. A saved draft may be wrong or incomplete.

### A quicker start

- **iPhone with iOS 17 or later** — after microphone setup, find **Start a recording** and
  **Stop and save a recording** in Apple Shortcuts. Assign one to the Action Button on
  supported phones. These actions open Talkies in the foreground and require authentication.
- **Android 8 or later** — after microphone setup, add the **Record with Talkies** widget to
  the home screen. It opens the recorder and starts a recording when unlocked. Allow
  notifications for the ongoing Stop control. With notifications off, open Talkies to stop.

Recording is intended to continue after the screen locks. This still needs verification on
physical phones. The iPhone limit is four hours. Android stops at six hours or earlier if
storage gets low. A WAV uses approximately 115 MB per hour. Neither app captures the audio
stream of a phone call or another meeting app.

## Drafts and desktop meetings

| Build | Local recognition |
| --- | --- |
| iPhone, standard | Apple Speech on supported devices and locales. Speech permission is separate. Longer clips can stop early. Check the ending before saving. |
| iPhone, Nano | Bundled Cohere Nano Q4, about 335 MB of weights. See the [native profile](ios/NanoSupport/README.md) for languages. |
| Android with draft assets | TinyASR, one selected language per draft. English, Russian or Ukrainian, up to 60 minutes. Requires Android System WebView with WebAssembly SIMD. |

No remote fallback runs when recognition is unavailable. Keep Talkies visible while
transcribing. Check names, numbers, negations and owners against the audio before acting.

On iPhone choose **Share audio** and AirDrop or save to Files. On Android choose **Export
recording** and pick a destination in Files. Copy to a computer over USB or through your
chosen file service. A service can read the exported copy under its own privacy settings.
Keep the original filename to preserve the recorded time. This transfers only the audio.
Title edits, draft corrections and speaker names do not sync between devices.

Use the [recording inbox](../docs/recording-inbox.md) to import as a private meeting with
duplicate detection. The current branch also recognizes an original phone WAV dropped into
the desktop file importer. Choose when to generate meeting notes on desktop. A successful
export only confirms the file was written. Check the desktop result before deleting anything.

## Developer builds

Open [Talkies.xcodeproj](ios/Talkies.xcodeproj) in Xcode 16 or newer. Select an iPhone
simulator, or choose your signing team and connected phone. Choose a unique signing identifier
if needed. The normal build uses Apple Speech. To build both profiles from the repository root:

```sh
mobile/ios/build.sh
mobile/ios/prepare-nano.sh
mobile/ios/build.sh -xcconfig "$PWD/mobile/ios/NanoSupport/Nano.xcconfig"
```

For Android, prepare the [TinyASR assets](asr/README.md) before packaging. Python 3.11+,
Cargo and Rust with its wasm32 target are required. Use JDK 17, Gradle 8.11.1 and SDK 35,
or the [standalone Apple Silicon build](android/tools/README.md).

```sh
rustup target add wasm32-unknown-unknown
python3 mobile/asr/build.py
node mobile/asr/test-engine.cjs
gradle -p mobile/android assembleDebug
```

Both optional engine builds retrieve checksum-pinned inputs on the developer computer.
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
- In airplane mode, generate and cancel drafts. Export twice, import the folder twice,
  and verify one private meeting, its recorded start and unchanged source audio.
- Record an hour in a room and in a pocket. Measure dropped audio, heat, memory, battery and
  recognition on midrange hardware before making reliability or wearable replacement claims.
