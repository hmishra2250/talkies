# Bring recordings from a phone

Choose a dedicated folder on your computer and use your existing file service, AirDrop or a USB
transfer to copy recordings into it. Talkies reads that folder only when you ask, or once you have
chosen it in Settings. It transcribes on this computer, puts successful imports into History as
private meetings unless you say that the folder holds your own thoughts, and leaves the original
recordings where they are.

## Let them come in by themselves

In Settings › Connections, **Bring in recordings from this folder** is off until you choose a
folder. **Look in it** lists what is there and opens no file. Talkies then asks once what those
recordings are:

- **Conversations (keep private)** arrive as private meetings, as with the command below.
- **My own thoughts (my assistants may read them)** arrive as voice notes that aren't private. An
  assistant you have connected can read them like any other voice note, and what it reads goes to
  the company that runs its model. Choose this only for a folder nobody else's voice ends up in.

Talkies looks in the folder when it starts and about once a minute. It waits while you dictate or
record, and while the speech model isn't there yet. A recording must have stopped changing for 30
seconds. Talkies reads a recording through once to recognize it, and after a restart doesn't read
those again that came in and haven't changed. Settings shows what came in since Talkies started,
what couldn't be brought in and why. A folder that isn't there, such as one on a disk you
unplugged, is looked for again each minute. A recording that failed is tried again when it
changes, when you press **Look now** and when Talkies starts again. So is one you cancelled in
History: take its file out of the folder to be rid of it.

Changing what a folder holds, or taking it out, changes nothing that has come in, and a
recording being transcribed at that moment keeps the earlier answer. Settings warns about Downloads, Desktop, Documents and a home folder, because every sound and video file that
lands there would come in. It doesn't offer to take only Talkies' own phone recordings from such a
folder; `--phone-only` below does. On a Mac, macOS may ask once whether Talkies may read the folder.

The folders are in config.toml. Anything but `"mine"` is private:

```toml
[recording_folders]
"~/Walks" = "mine"
"~/Site-visits" = "private"
```

## What a recording is called

The file's name is the title. A recording that has only the name a recorder gives by itself, such
as "New Recording 4", "PTT-20260305-WA0003" or the long name Talkies on a phone exports, is called
by its first words instead, at least four where it has them, taken from the transcript on this
computer. Recorder names are known in
English only, and Voice Memos' place names ("High Street 4") count as names. The date stays that of
the recording. A title you type is never replaced. When you ask for a write-up of a meeting that
isn't private, it may give a title made from first words a better one.

## Copy from a phone

On an iPhone, open a recording in Voice Memos, choose Share, then Save to Files in a folder your
computer can access. Alternatively, AirDrop the recording and move it into the dedicated folder.
On Android, use your recorder's Share or Export action to save the audio to the folder your file
service copies to this computer. Use your file service's offline or download option so the
recording is fully available locally before importing.

The supported extensions are M4A, MP3, WAV, MP4, MOV, AAC, FLAC, OGG, WEBM and CAF. Only files
directly in the selected folder are checked. Hidden files, symlinks and temporary names such as
`memo.m4a.part` are skipped. Keep a partly copied recording under a temporary name until the
transfer finishes, then rename it to its final filename.

## Preview and import

```
talkies inbox scan ~/Phone-recordings
```

The preview waits for the background scan and lists files ready to import. Its `arrive_as` says
whether they would be private meetings or, in a folder you marked as your own thoughts, voice
notes that your assistants may read. It does not create transcripts. Every sound or video file in
the folder counts as a recording. In a folder that also holds other files, such as Downloads,
where a Mac puts what arrives by AirDrop, add `--phone-only`: it takes only recordings exported by
Talkies on a phone, by the name they were given there. A recording must have stopped changing for
at least 30 seconds. A large or slow transfer can need longer. Choose `--settle 120` to wait two
minutes after its latest change.

```
talkies inbox scan ~/Phone-recordings --apply
```

Talkies copies one recording at a time into its existing file transcription queue, which gives
live dictation priority. The source must retain the same size, timestamps and content throughout
copying. A file that changes is left for a later scan. The same recording under another filename
is recognized by its contents and imported once. A failed file is tried again when you run the
command again. With `--apply`, the command names the files it didn't bring in, such as one that
failed or was copied less than 30 seconds ago, and ends with exit code 1, so a script knows not to
clear the folder. It also ends with 1 when it is stopped before every recording was looked at.
Talkies checks one folder at a time. A command given meanwhile says so, waits, and then checks its
own folder.

Imports are private by default, except from a folder you marked as your own thoughts in Settings,
and no summary or integration is sent automatically. Review an
import in History, change its title if you like and change its privacy there when you choose to share it.
Talkies prefers an embedded recording date with an explicit time zone, including M4A and
QuickTime creation dates. Missing, invalid, future or pre-2000 dates fall back to the file's
modification time. A phone export that removes its recording date and resets the file time
can therefore show its transfer date in History. Files added manually keep their usual import
date.
Talkies' normal meeting-audio retention preference applies to its copy, counted from that day. Your source remains in
the inbox regardless of that preference.

## Keep checking while you work

```
talkies inbox scan ~/Phone-recordings --apply --watch
```

This foreground command keeps checking until you press Ctrl-C, and prints a file only when
something about it has changed. A recording that failed, or that you cancelled, isn't tried again
until the file changes or you start the command again. An import already started can
finish in Talkies after the command stops. Quit Talkies to stop its remaining queued imports. The command then ends too,
and doesn't start Talkies again.
Use `talkies inbox status` to see the latest scan's progress and per-file outcomes.

## Limits

Your file service supplies phone transfer and access controls. This workflow does not provide a
mobile keyboard, call recording on the phone, a remote microphone or a Talkies network server.
A file's age is a useful readiness check, and the copy is checked for changes. A paused transfer
can still look stable, so finish the transfer or use a temporary extension before importing.
The decoder can reject incomplete or unsupported recordings, which remain available to retry.

Each scan takes at most 500 new recordings. Those imported already don't count. Run the command
again for the rest. Files are limited by Talkies' normal upload-size and free-space checks. Folders inside Talkies' own
configuration, state or recordings storage cannot be used as the inbox.

The local database keeps a SHA-256 receipt of successfully imported content. This prevents a
recording from being imported again after its History row is deleted. The receipt contains no
recorded speech or filename. Beside it is a second checksum, made from where the file is, its size
and when it changed, which says without reading the file that it came in already. Remove the
source from the inbox if you want it excluded from all future checks.
