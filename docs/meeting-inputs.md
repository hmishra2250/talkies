# Choosing what a meeting records

On macOS 14.2 or newer, **Settings → Meetings → Call audio** can limit the call's sound to one application. Pick the app from the list of those on your Mac, or choose **Another app, by its ID…** and enter its exact bundle ID, for example `us.zoom.xos` for Zoom. Browsers and FaceTime are not in the list, because their sound can come from a helper process with an ID of its own. Choose **All of the Mac's sound** to record the Mac's full system output. The microphone is a separate track and is recorded in both cases.

One app's sound can be recorded only on a Mac: on Linux the setting is refused.

You can also set the next meeting's source in `~/.config/talkies/config.toml` and restart Talkies.

```toml
[audio]
system_audio_app = "us.zoom.xos"
```

Open the app's call before starting the recording. When Talkies sees a call in another app, it says that only your side would be recorded as it offers to record, and again as the recording begins. Talkies uses Core Audio's exact process identity. An unavailable app or system-audio helper prevents the meeting from starting, and the message names this setting. It does not fall back to recording all applications or a loopback device. Recovery uses the same selected app. Changes to this option apply to a new meeting. Pausing and resuming keeps the current meeting’s original choice.

An older bundled system-audio helper must be updated before app-only recording can start. Talkies checks its capability through a command that exits without capturing audio, including on older helpers.

A browser is one application. This setting cannot isolate a single tab, and some apps play audio through separate helper identities. Confirm that the call is audible in the live transcript before relying on a recording. If it is not, stop recording and check the app's bundle identity. The feature has automated scope and failure tests and has been typechecked for macOS 14.2. Live call capture on hardware remains to be verified.

## Change microphones without ending the meeting

Pause the meeting, choose a microphone in **Settings → Speech**, then resume. The microphone and call capture close while paused. Resume opens the newly selected microphone and retains the meeting's recording rate, timeline, and original app audio scope. A microphone that cannot open leaves the meeting paused and displays an error. The transcript records the pause.

Changing the system's output device can trigger the existing native audio-format recovery. The app audio scope remains selected through recovery. An explicit device picker for the call's output is not provided by this change.
