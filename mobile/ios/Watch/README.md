# Talkies on Apple Watch

Open Talkies and press Record. Allow the watch microphone when asked. Check the running timer
and microphone meter. A start vibration follows a successful start. Stop and save keeps the
recording on the watch and gives a different vibration. Ask before recording others.

The watch records using its own microphone, including when the iPhone is away. The session
has a two-hour limit and stops sooner if storage is low. Background audio mode is enabled.
Wrist-down, locking, phone calls and real watch storage pressure still need device testing.
An interruption stops capture and saves the audio available so far. Relaunching recovers
unfinished WAVs when possible. Retry saving before starting another clip if saving fails.

Find **Record or stop on watch** in Shortcuts, or ask Siri **Record or stop in Talkies**.
The action opens Talkies and requires authentication. Watch recording does not start on launch.

Choose **Send to iPhone** beside a saved recording to queue it with the paired Talkies app.
Delivery can wait for the devices to reconnect. An import confirmation appears after the
phone accepts it, and is remembered after the watch app closes. If the phone refuses the clip,
the watch shows its reason. Sending never deletes the watch original. Deletion is disabled while the
file is queued. Transcribe the saved clip after it arrives on iPhone.
There is no speech model or cloud connection in the watch app.

Turn on **Send to iPhone when saved** to queue each new recording as soon as it is saved.
This is off by default. Recordings recovered after a restart still need **Send to iPhone**.

The Xcode watch target uses `Talkies/Library.swift` from the phone project so WAV recovery
and file validation share the same implementation. It requires watchOS 10 or later.
The watch target and paired transfer need full Xcode and physical-device checks. Apple's
[transferFile documentation](https://developer.apple.com/documentation/watchconnectivity/wcsession/transferfile(_:metadata:))
requires paired devices to test file transfers.
