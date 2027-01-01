# Talkies on Wear OS

This development app records independently on a watch. It does not need the phone app or a
network connection. Recordings use mono 16 kHz PCM16 WAV in the watch's private storage.

Open Talkies, grant microphone access, then tap **Record**. The button changes to **Stop and
save** after audio starts arriving. One vibration confirms capture and two confirm a saved
stop. Three long vibrations and a **Recording stopped early** notification mean it ended by
itself. The timer measures captured samples. The recording service provides a Stop notification
and can keep running after leaving the app. Test screen-off capture on your watch before
relying on it. Calls, muted microphones, device changes, low storage or stalled audio stop the
session and keep captured audio for review. The limit is two hours.

**Recordings** opens the saved library. Tap a recording to play or export its WAV. Export
uses the watch's installed Files provider. Recordings cannot leave a watch without one,
so Talkies says this before the first recording. The WAV stays on the watch and plays there. For the debug build, an authorized ADB connection can copy it.

```sh
adb shell run-as com.talkies.wear ls no_backup/recordings
adb exec-out run-as com.talkies.wear cat no_backup/recordings/Talkies_TIMESTAMP_UUID.wav > recording.wav
```

Use the exact filename shown by the first command. Check playback of the exported copy before
deleting anything. ADB can also install the watch build with `adb install -r`.

The app reuses the phone recorder's platform-independent `Library.java` for recoverable WAVs,
metadata and deletion. It has its own foreground microphone service and a watch-sized
activity. No speech model, automatic phone transfer or Internet permission is bundled.
Uninstalling removes its private recordings.

Build from the repository root with Gradle or the existing standalone tools.

```sh
gradle -p mobile/android :wear:assembleDebug
python3 mobile/android/tools/build_debug.py --wear --tools-dir /path/to/prepared/tools
```

The two methods sign with different keys. [Keep the signing key](../tools/README.md#keep-the-signing-key)
and use one method per watch, because changing it means deleting the recordings there.

The standalone output is `wear/build/outputs/apk/debug/talkies-wear-debug.apk`. The app targets
SDK 35 with minimum API 26. The manifest requires watch hardware and declares a standalone
Wear OS application. This is a development APK that needs real watch microphone, speaker,
screen-lock, battery and interruption testing before distribution.

The host tests in `tests/com/talkies/wear/WearSmokeTest.java` cover explicit starts, permission,
locked-watch behavior, activity recreation, saved-audio deletion and small-screen layouts.
They run using the existing Robolectric host harness and do not emulate a physical watch.
