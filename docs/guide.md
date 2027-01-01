# Talkies guide

The full reference behind the [README](../README.md). Each section stands on its own.

**To begin with:** [Setting up](#setting-up) · [Home](#home) ·
[What Talkies keeps](#what-talkies-keeps) · [Dictation](#dictation) ·
[Cancel, undo and corrections](#cancel-undo-and-corrections) ·
[Your dictionary](#your-dictionary) · [Meetings](#meetings) ·
[Coming from another app](#coming-from-another-app)

**To have it your way:** [Cleanup levels](#cleanup-levels) · [Modes](#modes) ·
[Who edits text](#who-edits-text) · [Command Mode](#command-mode) · [Transforms](#transforms) ·
[Folders](#folders) · [Two clients](#two-clients) · [Transcribe files](#transcribe-files) ·
[Send to other tools](#send-to-other-tools) · [Screen context](#screen-context) ·
[Hindi and Hinglish](#hindi-and-hinglish) · [Transcribe again](#transcribe-again)

**What is yours:** [What left this computer](#what-left-this-computer) ·
[Your things](#your-things) · [Updates](#updates) · [Uninstall](#uninstall)

**To look something up:** [macOS](#macos) · [Linux](#linux) · [Configuration](#configuration) ·
[Files and folders](#files-and-folders) · [CLI reference](#cli-reference) ·
[Another cleanup alongside](#another-cleanup-alongside) ·
[Compare models and benchmark your voice](#compare-models-and-benchmark-your-voice)

## Setting up

You can use local dictation and meetings without signing up or signing in. **Open at Login**
starts Talkies when you sign in to your Mac. Optional assistants such as Claude Code and
Codex have their own sign-in and usage terms.

A new Talkies opens on its setup, on Home. Do the steps in any order, skip them all, or close the
window and carry on later: it opens where you left off. **Go through setup again**, in Settings
under General, starts with a review of your speech model. You can use the downloaded files
and keep your existing settings and History. If a permission is missing, choose
**Fix access** at the top of the window. Talkies checks the features you use, including
after an update or reinstall. **Check again** refreshes the status without opening the
microphone or asking the system for permission.
(The settings page is called Preferences in the GNOME window, as in its other apps.)

- **Speech model.** Choose your language before downloading. For Hindi or Hinglish, choose
  **Hindi**. Leave the model on **Automatic** or choose one of the models that can handle
  your language. Check the model name and size, then choose **Download** or **Download and
  use**. You can set up permissions and your microphone while it downloads. Wait for the
  model to be ready before **Try it**. If an installed model already works, the upgrade
  is optional. If the files arrived but the model failed to load, **Try again** uses the
  files on this computer.
- **Permissions** (on a Mac), or **Keyboard and pasting** (on Wayland). On a Mac, choose
  **Request access** for a missing keyboard permission, then **Open Settings** if needed.
  Approve access in macOS and return to Talkies. The list updates automatically.
  See [Mac permission recovery](#macos) if a switch is already on or Talkies is missing.
  On Wayland, the hold key and pasting have separate checks. The toggle shortcut works
  without joining the `input` group. See [Wayland](#wayland) for details.
- **Microphone.** Choose one, and a line moves as you talk. The microphone is open only while this
  step is on screen, three minutes at most, and the sound is measured and dropped: nothing is
  recorded or saved.
- **Talk key.** Press it to light up the keycap. Choose **Play tones** or **Hear voice
  prompts** to preview the sounds without recording or changing a setting.
  - **Start and stop tones** gives you a rising tone when the mic is ready and a falling
    tone when capture ends. Tones are on for new installations. Existing settings are
    preserved, including older configurations that had no tone setting. Both spoken
    options start off.
  - **Spoken recording prompts** says “Starting recording” before opening the mic for a
    voice note or a dictation started hands-free. Wait for the recording indicator or the
    rising tone before speaking. “Recording stopped” replaces the falling tone. Check the
    result to see whether your words were pasted or saved. Held dictation and commands use
    short tones so you can speak right away. Locking an existing dictation hands-free or
    turning it into a note keeps the original cues.
  - **Spoken meeting prompts** controls the same phrases separately for meetings. People
    nearby may hear your speakers.
- **What to keep.** See [below](#what-talkies-keeps).
- **Connect your assistants.** Lists which of Claude Code, Claude Desktop, Codex and Cursor are on
  this computer, with what each would then read, and connects one with a press ([more](mcp.md)).
  With none here, setup passes it by. If you can't type `talkies` in a terminal yet, as after
  installing the Mac disk image, one press here puts the command in place. Both are in **Settings ›
  Connections** too.
- **Try it.** Read a line into the practice box. For English you can pick **Message**,
  **Code prompt** or **Follow-up** before you start. Talkies shows the words and what it
  tidied. It checks whether the words actually reached the practice box. A saved
  transcript alone cannot confirm a paste. For a real destination, open a blank document
  in another app and dictate there.
  Return to setup and confirm whether your words appeared. **No, help me** shows how to
  retry. **Copy saved words** puts the text on the clipboard. To check automatic pasting,
  dictate again and confirm the words appeared without copying. **Finish later** returns
  to Home and leaves the check incomplete. You can repeat it from Settings.
  If nothing arrives it says what failed: the key wasn't seen, the microphone was silent (with its
  name, and another to choose), no words were heard, the cursor had left the field, or the paste
  was blocked. **Try again** gives you the same line.
  These are ordinary dictations: they are in History, and deleted there like any other.

Coming from another dictation app? The link under the steps opens
[Move from another app](#coming-from-another-app), which brings its words and history over.

How far you got is in `~/.local/state/talkies/setup.json`.

### Reuse a downloaded speech model

In setup’s speech model step, or in Settings under Speech, **Already on this computer**
shows compatible models whose complete, supported files Talkies found in the shared model
cache. Choose **Use this model** to select one without downloading it again. The size shown
is the model files already here. Reusing a model keeps its speech loader offline, including
after restarting Talkies, and preserves your general download preference. Talkies leaves files in place, so another app can keep using
them. Only models that support your selected language appear.

Talkies checks the copy again when you choose it. If it has disappeared or is incomplete,
choose another model or download the recommended one. Loading can still fail if files are
corrupt; setup reports that failure and offers the existing local retry.

## Home

While Talkies records, Home shows the recording and its stop action. Otherwise it gives you
one place to resume work. The talk key stays nearby. If you have no history yet, Home shows
how to use it.

- **Review and copy** opens a recent dictation when Talkies saved words but could not
  confirm the paste. Check the destination before pasting to avoid duplicates. Copying
  the saved text, a later successful paste or **Hide reminder** puts the prompt away.
  The reminder covers the past seven days and leaves out private recordings. Hiding it
  leaves the recording in History.
- With calendar access, a meeting in the next hour offers **Join and record** or
  **Record it** (`J`). If a missed paste needs attention, the meeting is still visible below.
- Open tasks and recordings that need another try appear with their next action.
  **Try again** uses retained audio. When a paste fails and part of the recording is missing,
  you can still copy the words that were saved. Check the warning before using them.
- **Write notes** or **Review notes** helps finish a recent meeting. Opening the transcript
  leaves unfinished notes on Home. **Put away** dismisses the reminder, and the recording
  stays in Meetings.
- **Review the day** returns to the latest eligible day, even if you last looked at a different
  date. Choose what goes in the update. Private recordings stay out. With only private
  recordings, open History directly.

The last four eligible dictations have number keys. Private dictations and held results
stay out of this list. Click an item’s number or press the matching key to copy it. If a model can answer, a box to ask your meetings a question follows
(`/`). A local model answers at once; with a cloud one, the Meetings page first says what would be
sent, and waits for its button. When nothing on your computer can answer, the Meetings page says so,
and **Set it up** there lists what Talkies found (Ollama, LM Studio, Claude Code, Codex), how each is
now, and which of them send words out, and to whom. For notes there is a shorter way: open a meeting
and press **Write notes on this Mac** (**on this computer** on Linux). It says which model, how big it
is and how long it takes, gets it with [Ollama](https://ollama.com), and writes the notes when it is there.

**Still to do** is the open action items in your meetings' write-ups from the last 30 days; the
decisions are below the whole list, under **Decided lately**. Your own come first: those that begin with "You", as write-ups call
whoever records, or with your name, if your calendar said which of the people invited you are.
Choose one to open its meeting. Ticking an action item ticks it in that meeting's write-up, and in
its Markdown note; so does ticking it in the meeting's notes. Beside each is when it was said and by whom, "12:43 Priya": one press plays just
that and shows the words (see [Hear where a line was said](#hear-where-a-line-was-said)).

A to-do whose own words name a day says when it is **due**: "by Thursday", "before Friday's call",
"tomorrow", "by the 12th", "by the end of the month", counted from the day of its meeting. What is
due today or late comes first, here and in the whole list, and Home's big line says how many of
yours that is. Talkies doesn't guess: "next Friday" said on a Tuesday, "by three" or "before the
next call" name no day that is certain, so nothing is said. In the whole list the calendar beside a
to-do (<kbd>D</kbd>) sets another day, or none; it is kept with the meeting, and the write-up stays
as it is. Days are read in English, and in German in their plain forms ("bis Donnerstag").

**Show all** opens the whole list, newest first, open or done: **You said you would**, **You're
waiting for** (it begins with somebody else's name) and **Everybody's** (it doesn't say whose it
is). Open ones from more than a week ago are folded under **Older, still open**. **Copy list**
(<kbd>C</kbd>) puts the list on the clipboard. <kbd>↑</kbd> and <kbd>↓</kbd> go from one to the
next, <kbd>Space</kbd> ticks it, <kbd>P</kbd> plays where it was said and <kbd>D</kbd> sets its day. The write-ups of meetings
you marked private are never on Home or in the list, nor are those of discarded ones.

**Add a to-do** (<kbd>N</kbd>) is for what no write-up has. Begin it with somebody's name to have it
under **You're waiting for**. In a meeting's transcript, the **…** beside a line, a right-click on it
or <kbd>T</kbd> makes the line a to-do and keeps the moment, so that you can hear it again. One you
added stays until you tick it or remove it (<kbd>⌫</kbd>). One made in a private meeting is shown
here and on Home, and isn't copied or given to an assistant.

At the foot of Home are the week's words, with the rest in **Insights**, and whether anything of
yours has left this computer, with a link to the record.

### Pinned recordings

In **History** or **Voice notes**, open a saved item and choose the pin beside its date.
On a meeting’s page choose **More › Pin to Home**. You can also find **Pin to Home** with
⌘K on Mac or Ctrl+K on Linux. The title or first words become visible on Home. Keep that
in mind when you share your screen.

Home links to the original. Correct it once and the pin follows. Select the preview to
open it, or **Copy** for the full saved text. For a meeting this copies the transcript.
On Mac, ⌃⌘K and **Copy a pinned item** let you copy from another app. Press Return in that
picker to copy. You choose where to paste. In the main window, **Open a pinned item**
opens the source.

Keep up to eight. Choose **Show all** after the fourth. At eight, unpin one to make room.
Unpinning only removes the link. A private, held or discarded item cannot be pinned.
Making an item private, removing sensitive words, discarding or deleting it also removes
the pin. Restoring the recording leaves the pin off until you choose it again.

### Find a recording by date or app

Try **Yesterday** and **App or folder** in History. Type part of the app name, for example
“Slack”, or part of a folder name. Combine these with a word from the recording. The filters
search the saved library including older pages. **7 days** includes today and the six
previous local calendar days. **Clear filters** keeps the words in the search box.
Voice notes keeps its own filters. Opening a particular recording from Home clears filters
that could hide it.

### Resume listening

Pause a saved voice note or meeting at least two minutes long, then return to it in the same
window. Choose **Resume at** to listen from that time. Nothing plays when you open the item.
The position becomes available after ten seconds and clears in the final fifteen seconds.
Playing a short cited passage leaves the position alone.

Up to twenty positions live in window memory. Closing the window clears them. Private
recordings, held results and recordings without retained audio have no resume position.
A changed recording may need to be opened again.

### Your day, and an update made of it

**Your day** shows yesterday as you said it: each meeting with what it decided, each voice note, and
your dictations by app, those close together folded into one line. The arrows go to the day before
or after that has something on it (← and → too), and **7 days** shows a week.

Beside it is an update to paste into a stand-up: the decisions of that day's meetings, the to-dos
you ticked that day, and what is still yours to do, each with the meeting it comes from. Clear a
box to leave a line out; the plus beside a dictation adds it. **Copy as an update** (C) copies it
as plain lines:

```text
Yesterday
- Launch stays on January 20 (Weekly planning)
- Fix the export (Weekly planning)

Still to do
- Send Leo the release list (Weekly planning)
```

No model writes any of this, so nothing in it was made up. Decisions and to-dos come from write-ups,
so a meeting without one is only named. Private items are left out, and the page says how many. A
to-do ticked before this version counts as done, but not as done on a certain day.

### Your year, as a picture

**Your year** draws every day since your first as a bar of a sound wave, as tall as what you said
that day, with the words above it. Tick what else goes on the picture: days, pace, time saved,
meetings, the hour you talk most. Your fullest day, your longest dictation and the app most of it
went into are off until you tick them, as they say more about you. **Save picture** asks where to
put a PNG. It is counted and drawn on this computer and sent nowhere. Until January 10 the page
shows the year that has just ended. With fewer than 30 days of talking it is **Your first weeks**.

### Hear where a line was said

A write-up is written by a model, which can be wrong. Point at one of its lines in History and it
shows when that was said, "▸ 14:22": press it to hear just that passage and to read the words under
the line, with **Open in transcript** (<kbd>O</kbd>) below them. By keyboard, <kbd>Tab</kbd> goes to
the write-up, <kbd>↑</kbd> and <kbd>↓</kbd> from line to line, <kbd>Space</kbd> plays and
<kbd>Esc</kbd> closes. On a touch screen, tap the line. Without its recording you get the words
alone, and without times when the transcript was [written anew by hand](#cancel-undo-and-corrections).

Talkies checks the wording against the transcript. **Related passage** means the words overlap
but the passage may say something different. **Source for original wording** points to the source
of an earlier version of a line you edited. **No source found** means there was no close match.
Even with a timestamp, listen for who agreed to do what, any conditions and the deadline.

### Put the notes right

A line that is wrong can be corrected where it stands. On a meeting's page, double-click it, or press
<kbd>E</kbd>: it becomes a field. <kbd>Return</kbd> saves, ⌘<kbd>Return</kbd> (Ctrl on Linux) saves
and opens a new line below, <kbd>Esc</kbd> leaves it as it was, <kbd>↑</kbd> and <kbd>↓</kbd> go on
to the next line, and an emptied line is taken out. Home, To-dos, Share, the Markdown note and what
an assistant reads say the new words too. A tick and a day you set go along with the line, and it
still plays the moment it rests on. If you change a number, a day or a name, Talkies looks for the
passage again. ⌘Z takes a correction back.

**Write up again** replaces corrected notes, so it asks first, and ⌘Z brings yours back.

**My notes** (<kbd>3</kbd>) is on every meeting's page, also when you typed none during the call.
Press <kbd>E</kbd> or click to type; it is saved as you type.

### Find what you said, from any app

On a Mac, ⌃⌘K opens a small panel over the app you are in: what is being recorded, with Stop (⌘.),
your next meeting of the hour, with **Join and record** (⌘J), and your last nine dictations. Type to
find anything you have said, to start a voice note or a meeting, to copy your last day as an update,
or, with a model that writes your notes, to ask your meetings.

- Return pastes the one chosen where your cursor was, and ⌘1 to ⌘9 paste one of the nine. ⌥Return
  pastes it as it was heard. ⌘Return copies. A meeting is opened instead, not pasted.
- Space shows the whole of it. ⌘O opens it in the window.
- A field that hides what is typed, as a password's does, gets nothing. There, and where nothing
  can be pasted, it is copied, and the panel or the pill says so.
- A private item is only named until you show it. What you discarded isn't listed.

Esc, the same keys or a click elsewhere close it. **Settings, Keys** has another letter for it, or
none. While it has one, the panel is kept ready, which takes about 40 MB of memory.

### Help, when nothing appears

**Help** (⌘K and "help", "not working" or "nothing appears"; also in Settings, General and, on a
Mac, in the Help menu) looks for what is wrong instead of listing what might be. It goes through
what a dictation needs, in order: the speech model, what macOS or your desktop allows, the talk
key, pasting, the microphone, and what became of your last dictation. The first thing that is
missing is its headline, with the one button that mends it. If nothing is missing it says so.

Below are the questions people ask first, each with a short answer and the button that takes you
there: how to dictate, stop, put a word right, teach it a name, why it can be slow, find words that
went astray, what leaves this computer. ⌘K finds them in your own words, such as "mistake" or
"too slow".

### By keyboard, and with bigger text

⌘K (Ctrl+K on Ubuntu) opens one field over any page. Type what you want to do, a setting's name, or
words you said: ↑ and ↓ choose, Return does it, Esc closes it and puts the cursor back. On a
dictation or voice note it found, Return opens it and ⌘C copies it. Type `heard -> meant` and Return
teaches that word. With a model that writes your notes, its last row asks your meetings.
In Talkies' own window ⌘1 to ⌘8 open the pages, ⌘, the settings, ⌘F searches the page and ⌘[ goes back; a browser keeps those keys for
itself. `?` shows them all.

A page can be drawn again while you use it, as a dictation arrives or a recording begins. The field
you are typing or dictating in stays as it is until you leave it, and elsewhere the keyboard stays
where it was.

- **History's list** is one stop for Tab. The arrow keys (or J and K), Home and End move among its
  rows, each shown as you come to it, and Tab goes on to the item shown. The bar under it has what
  can be done and its keys: Return copies, F fixes a word, space plays, ⌫ discards (Delete on
  Linux), R restores what was discarded, and M opens **More**. They do nothing while you type.
- **A right-click on a row**, or Shift+F10, has the same in a menu, and Esc closes it. A row can be
  dragged into another app as plain text.
- **A recording's bars** are a slider: the arrow keys move 5 seconds, Page Up and Page Down 30,
  Home and End to either end. A screen reader says the time.
- **While a meeting is transcribed live**, the live panel's page gives a screen reader each new line
  once.
- **An error** stays until you dismiss it (⌘. on a Mac) or another message takes its place, and is
  read out.
- **Bigger text:** ⌘ and + or − on a Mac (Ctrl on Linux), up to 200%, and with 0 back to normal.
  Both windows keep the size. On a Mac the toolbar's title and search stay as they are.

## Insights

If Talkies keeps getting a name wrong and has a spelling to suggest, you can review that
change first. **Put right** shows how often it has gone wrong since.

Choose a week, month or all time. The count of days with saved words includes dictations and
voice notes in the selected period. Imports and private recordings can contribute. Meetings
are separate. **Review your latest day** opens the most recent eligible date in that range.
Private items stay out of shared updates.

**Recording outcomes** separates problems such as a failed paste with saved text from a
successful recording. A later copy is counted separately. Talkies cannot see whether you
actually pasted that copy in the destination. The typing estimate uses the speed you set and
dictations with a measured duration. It excludes waiting and editing.

## What Talkies keeps

Choose how long to keep audio during setup, before your first meeting or under
**Settings → Privacy → Recordings**. Voice recognition is a separate choice.

| Choice | What happens to new audio |
| --- | --- |
| **Everything** | It stays until you delete it. |
| **All text, and audio for** 1 week to 1 year | Talkies deletes it once it reaches that age. |
| **Only the text** | Talkies removes it after successful transcription. |

The audio choice leaves your dictation text timer unchanged. With a timer, the first two
choices read **Keep audio** and **Keep audio for**. **Keeps dictations for** (below the choice)
deletes older dictations for good, words and audio together, after a day, a week, a month, 3
months or a year. Voice notes, meetings and any dictation you put in a folder stay. It says how many
it would delete at once and waits for you; after that it looks every hour, by this computer's clock.
If that clock has moved on by more than a week since Talkies last looked, nothing old is deleted for
another day, in case it is wrong.
One you take out of its folder, or whose folder you delete, is kept for that long once more. Insights and Your year
count only what is there.

Change the recording switches and days individually for **Your own choice**. Until you
choose, dictation audio is kept for 14 days, and note and meeting audio until you delete it.
All three choices leave **Remember voices across meetings** as you set it. If you want only
text and no new voice profiles, choose **Only the text** and leave voice memory off.

- A choice that would delete audio you already have says how many recordings first, and waits for
  you.
- **Only the text** applies from the next recording. Older audio is still deleted at the age set
  for it, and voices already remembered stay until you forget them.
- A transcription failure or a recording without words keeps its audio for another try.
  When only the paste failed and the transcript is complete, your normal audio rule applies.
  A partial capture with a failed paste keeps its recovery audio.
- What you delete or empty in History is also written over in its database, so the words don't stay
  behind in that file; copies in backups (Time Machine), in snapshots of the file system and in what
  a disk keeps by itself are beyond Talkies.
- It covers this computer. It can't reach copies that have left Talkies: text pasted into an app, a
  meeting sent to a [destination](#send-to-other-tools) or an assistant, or a file you copied.

## Dictation

Hold the talk key, speak, and let go: the text is pasted where the cursor is. Dictation is
transcribed in pause-aligned chunks while you speak, so a long dictation is ready about a second
after you stop (measured with recorded audio played in, not end to end from a real key release to
the paste). With Parakeet, a recording transcribed whole (a file, or **Transcribe again**) is
transcribed in full, quiet and whispered speech too: audio over 25 s goes in pieces cut where you
pause. Whisper still skips what its voice detector doesn't hear as speech, which can be quiet or
whispered speech (see `transcription.vad_filter`). With `behavior.live_words` (Settings, "Shows
words as you speak"; off by default) the pill shows the last few words heard, about once a
second. On Apple silicon, you can try [streaming live words](streaming-preview.md) with
Parakeet. Drafts may miss words. The normal final pass supplies the text you paste.

The pill says "Listening", and the start sound plays, when the microphone's first sound arrives.
Until then it says "Opening the microphone": a Bluetooth headset can take a second or more, and
what you say meanwhile isn't recorded by anything. If it takes longer than 0.3 seconds, the pill
names the microphone and offers **Built-in**, which records this one with the computer's own
(not in a meeting, whose other side is already being recorded). Settings stay as they are.
If the microphone turns out not to be connected, the system's default one records instead. If it is
connected and can't be opened, the pill says "Microphone didn't open".
If a recording you ask for can't start at all, the pill says "Can't record" and what to look at
("Allow microphone", "Install ffmpeg"), and a notification says it in full. The microphone is off
then, and what was recorded by that time is kept in History if it is half a second or longer.

If you let go of the key in the middle of a word, the recording goes on until the word is over, for
at most 0.35 seconds. If you had stopped speaking, it ends at once.

A recording of under 1.5 seconds in which no sound lasts as long as a word, and the voice detector
hears no speech either (the talk key touched and let go), is not transcribed: nothing is pasted,
and the pill says **Didn’t hear anything**. It stays in History, where **Try again**
takes it to the speech model all the same.

Now and then Parakeet returns no words at all for ordinary speech. Where the voice detector hears
speech in a dictation, Talkies then gives it the audio again a little differently, for up to about
five seconds in all. If no words come back either way, the pill says so and the recording is kept
in History.

When one part of a dictation has a second of speech or more and gave no words, the rest is pasted
and the pill says **Words may be missing**. History says how much speech it was. If the
recording was kept (Settings, "Keeps dictation audio"), [**Transcribe again**](#transcribe-again)
there goes over all of it, and the text changes only when more words come back. If you ended it with
"press enter", the text is pasted but Return is not pressed, and the pill says **Not sent: press
Return**.

If the microphone delivers silence (muted, or the wrong input device) for 2.5 seconds, the pill
says "Microphone is silent" and a notification says where to look; it clears as soon as sound
arrives. If the microphone goes while you speak (a headset that drops), the pill says "Mic stopped".
What was heard until then is pasted or saved, and the pill says **Words may be missing**, unless you
had finished by then (it went less than half a second before the end). The same goes for a microphone
that stays connected and sends nothing more, or only digital silence for the last second or longer. A
microphone muted by its own switch looks just like that, so if you mute it and go on recording, the
pill says it too. One that suppresses noise sends digital silence whenever you pause; Talkies hears
that from the pauses between your words, and says nothing.

If the disk fills up while you speak, the pill says "Disk full" and nothing more is recorded. What
you had dictated until then is pasted, and the pill says **Words may be missing**. Of a voice note
or a meeting it says at the end how much of the sound was kept, which is in History to transcribe
once there is room. If History had no room for it either, it is there when Talkies next starts. If
you pause a note or a meeting, make room and resume, it records on and is saved as ever, without what
was said while the disk was full.

### Dictating again at once

You don't have to wait for the text: press the key again while the last words are still being
transcribed, and Talkies records. The texts are finished one after another, in the order you spoke
them, and each is pasted [where you chose](#where-your-words-go), though never into a second app in
which you have begun another dictation. While you speak the pill shows your recording; if an earlier
one fails (its audio is in History), or words of it may be missing, it says so for a moment.

Everything else (Command Mode, transforms, Undo, a change in Settings) has to wait until the last
one is done: until then Talkies says it is busy. **Transcribe again** and a file you added wait by
themselves: they let your dictations go first, and go on when the last one is pasted. A change that
only keeps more on your computer never waits: **Never send anything** on, or editing and meeting
notes no longer by Claude Code or Codex. It counts for the words being finished too, if they
haven't left yet; what is being sent is stopped.

On Linux, a text that is ready while you hold the talk key is pasted when you let go, if that key
is a modifier such as Right Ctrl: pasting presses Ctrl+V, which the held key would change.

### Copy while you talk

"Why does *this* return null when *this* is set?" Whoever reads that can't see either. With
**Settings › Speech › Adds what you copy while you talk** (`behavior.copy_while_talking`; on a Mac,
off by default), select something and press ⌘C as you say "this", "these", "that", "those" or
"here" (यह, ये, इस, यहाँ). Each copy becomes a number there, and what you copied follows:

```
Why does [1] return null when [2] is set?

[1] client.py, Visual Studio Code: return self._cache.get(key)

[2] Safari: Use cached results
```

- **Which word.** The one you said within a second and a half before the copy or two seconds after
  it. If two are about as near, or none is, the sentence stays as you said it, and the copy is only
  listed under it. Parakeet says when each word was spoken; with the other models that is worked
  out from the sound, for up to 30 seconds of speech. Two copies at one word are both kept. "This
  function" stays, with the number after it. Exact mode never changes your words: the copies are
  listed.
- **On the pill.** A chip appears above the pill for each copy, with the file or the app it is
  from. Click it to leave that copy out. Up to nine copies, and the first 40 lines of each: a copy
  that was cut says so on its chip and in the text.
- **What is taken.** Text, and the paths of files copied in Finder. Not pictures, not what a
  password manager copies or marks as secret, nothing from your other devices, nothing copied in
  Talkies' own window or while a dictation is paused. The clipboard is looked at only while a
  dictation is being recorded, and read only when something new is on it. Afterwards it holds what
  you copied last, as ever.
- **What is sent.** If a rewrite is on (Polished, a mode's instruction, a transform), the model gets
  your sentence with its numbers, not what you copied. If it loses a number, your own words are
  pasted. History keeps the text as it was pasted, copies too, and whatever you let read your
  dictations there reads those as well. **Transcribe again** puts the numbers back.
- It is off until you turn it on, as you may copy something for another reason while you talk, and
  the text may be for somebody who shouldn't see that.

### Check details

Open a saved dictation, voice note or meeting transcript. Under **More**, choose **Check
details**. You can also search for the command with ⌘K on Mac or Ctrl+K on Linux.

- Read the highlighted number, address, date, code or identifier in context. The list is a
  prompt to check your work. It can miss important words, including names and negations.
  It shows up to 100 matches and scans up to 500,000 UTF-16 code units.
- Check times such as “9:30 am” and commands in backticks together. Expand **Recognition before
  formatting** when available to compare up to 12,000 characters of what the recognizer heard.
- Choose **Hear** for a matching timed passage, or **Play recording** to listen from the start
  if you kept the audio. **Fix** opens
  the existing editor with the detail selected. **Copy** copies just that detail.
- For a dictation or original voice note up to 12,000 characters without attached clipboard
  text, **Code and numbers** previews local formatting. For example, “port eight zero eight
  zero” can become “port 8080”. Compare the original before choosing **Copy text**.
  This leaves the stored transcript unchanged.

Close with **Done** or Escape. If the recording changes while the sheet is open, reopen it
to work from the current words.

### Look it over

Two minutes of thinking out loud come out as one long paragraph, with the asides and the changes of
mind in it. After a hands-free dictation of a minute or more the pill offers **Look it over** beside
Undo, for ten seconds. A card comes up over the app, which keeps its place, with what you said in
blocks: one for each thing, its first words as its title.

| Key | |
| --- | --- |
| ↑ ↓ | The block above or below |
| X | Leaves it out, or puts it back |
| D | Leaves out what you took back later |
| K | Keeps both, where you changed your mind |
| ← → | One sentence of the block: X then leaves out that sentence alone |
| S | Begins a new block with that sentence |
| J | Joins the block to the one above |
| ⌥↑ ⌥↓ | Moves it |
| Space | Plays it |
| ⌘Z | Undoes the last of these |
| Return | Puts what is left in place of what was pasted |
| Esc | Leaves it as it is |

- **Your words.** No model takes part: nothing is rewritten, added or summed up. History keeps the
  whole dictation, and the shorter version you used beside it.
- **When you changed your mind**, the card shows both sentences as you said them: “let's use Redis
  for that”, then “So no, not Redis, use Postgres.” D leaves out the first, wherever it stands, and
  nothing else of its block; K keeps both. While something you took back is still in, Return stops
  once and says so; Return again uses it as it is. Where Talkies isn't certain, it asks.
- **It doesn't find every one.** On 17 made-up dictations it had not been tried on, it found 7 of 12
  changes of mind and saw none where there was none; elsewhere it now and then asks about one that
  wasn't (K). It goes by words such as “not Redis”, “make that five” and “scratch that”, and by what
  you come back to; “my brother had one, and it never worked” passes it by. Read what matters
  before you send it.
- **Where a block begins.** Where you paused for long, said "next thing" or "another thing", or went
  on to something else. It isn't always right. On made-up rambles, with made-up pauses, it found
  two of three changes of subject, and one block in six began where none was: J joins those, and S
  splits what belongs apart.
- **Esc loses nothing.** Opened again, the card is as you left it, for as long as Talkies runs.
- **Where it was pasted already**, Talkies changes the text only where it can check that it is still
  there, just before the cursor. Otherwise, and always in a terminal, the new text is copied, and
  the first is still there. The card says which it will be, beside its button.
- **Before anything is pasted.** For an agent in a terminal, have it wait: **Settings › Speech › Look
  over a long dictation › Always, before it's pasted** (`behavior.look_over = "always"`), or switch
  on **Look it over before it's pasted** in a mode of your own. Return then pastes into the app you
  spoke to, without pressing Return there; Esc keeps the words in History only.
- **What you copied while you talked** goes along, whichever blocks you leave out.
- **In the window**, any dictation or voice note of 110 words or more has **Look it over** in History
  (L). There Return copies. On Linux the pill opens it there too.

### The pill

The pill shows what Talkies is doing: listening, working, and where the words went. On a Mac it
sits just above the Dock. On Linux it sits at the top of the screen with the pointer, just under
GNOME's top bar, where it never covers a call's controls or a chat's text box. On Linux it is
drawn with GTK 3 under the system Python (`python3-gi`, `gir1.2-gtk-3.0` and `python3-gi-cairo`,
all on a standard Ubuntu desktop); without them Talkies uses a plainer Tk pill, and
`TALKIES_PILL=tk` in the service's environment chooses that one. Drag it anywhere
to move it (a click on its Stop or Undo still clicks): later pills on that screen come back to the
same spot, after a restart or a change of resolution too. Double-click the pill, or use
Settings › Speech › Where the pill sits › Reset, to put it back in its own place.

While you dictate, the pill shows the icon of the app your words will go to, and changes it when you
change apps. If you chose to go back to where you started, it stays the same. If you chose to be asked, it
turns faint once you are in another app, and the pill says **Will ask**. When the keyboard is in a
list or on a button of an ordinary Mac window, it says **No text field**. Talkies says that only
when it is certain: not of web pages and chat apps, which may take what you type wherever you are in
them, nor of an app that doesn't say. An app without an icon shows none. On Linux the icon can be
up to two seconds behind, and "No text field" is never said.

### Where your words go

A dictation is pasted where the keyboard is when it is ready, even if you moved while it was
being transcribed. **Settings › Speech › If you move while it's transcribing**
changes that (`behavior.paste_where`):

- **Paste where I am now** (`"follow"`, the default).
- **Ask me where** (`"ask"`): Talkies pastes only while the keyboard is still in the field you
  started in. Otherwise nothing is pasted or put on the clipboard, and the pill shows the first
  words with **Paste here** and **Go back and paste**. Leave it, or press Esc on macOS, and the
  words are in History. The app you are in gets that Esc too. The pill goes after a minute, or
  when you start another recording.
- **Go back and paste** (`"return"`): Talkies brings the app and field you started in back to
  the front, checks that it is there, and pastes. When it can't check, it asks as above. Whatever
  you type as it goes back lands in that field too.

Talkies compares the app, its window, the field and what the field is called, as the desktop's
accessibility shows them, and in a terminal also the tmux pane. Two tabs of one app count as moved
when they can be told apart. When they can't, the pill says "Couldn't check the field" and asks:
it never takes that for a match, so an app that shows no fields to accessibility asks every time.
Moving the cursor inside the field isn't leaving it. "Press enter" follows the same check: with
either of the last two, Return is pressed only in the field you started in, and a dictation you
place from the pill is never sent. On Wayland an app can't be brought to the front, so only
**Paste here** is offered there. The plain pill used where GTK is missing has room for **Paste
here** alone.

If you begin another dictation while the first is still being transcribed, the first one's words
still go where you chose, with three exceptions. They are then left on the clipboard and in History,
and the pill says "Copied, not pasted":

- When the app in front is a second one, in which you have begun the other dictation. The first
  one's words never go in there, whichever of the three you chose.
- When Talkies would have asked. The pill is showing the new dictation, so it can't. Nor does
  **Go back and paste** go back to the first app while you dictate in another.
- When it named another app ("Type in Slack, ..."): that app isn't brought to the front
  under the dictation you are speaking.

When the words can't be pasted, Talkies says so instead of calling them pasted, and they are in
History:

- On a Mac without the Accessibility permission they are left on the clipboard as well.
- While a Mac's screen is locked, nothing is pasted and the clipboard stays as it was.
- On Linux with X11, when no app asks for the text after the paste key, the pill says "Couldn't
  paste" and the words stay on the clipboard, unless you copied something else just then, which
  stays instead. Plain xterm does this: it has no Ctrl+Shift+V unless you give it one, and may
  show a stray character where the words should be. Talkies can only tell when it puts your
  clipboard back afterwards.

One gap remains: Talkies looks which window is in front right before it presses the paste key, but
on X11 the key arrives about 0.02 seconds later. If another window comes to the front in that
moment, the words can land there. Talkies looks again afterwards, and then says "Check it was
pasted" and leaves them on the clipboard as well.

If a dictation can't be saved in History (the disk is full, say, or another program holds the
database for more than a few seconds), it is pasted all the same, and saved after that if it can
be by then. If not, Talkies says "Pasted, but not in History" and why, and keeps the sound,
whatever you chose under [What Talkies keeps](#what-talkies-keeps): at its next start that shows
in History as a recording to transcribe again. Words that couldn't be pasted either are left on
the clipboard, unless you copied something else just then. Such a dictation can't be changed by a
spoken edit, and Talkies learns nothing from your corrections to it.

These are off until you turn them on:

- **Fits your words around the cursor** (`behavior.fit_cursor`): in the middle of a sentence, a
  dictation loses its capital and gains a space before it, and its full stop goes when the
  sentence carries on after it. Only common words lose the capital: names and identifiers keep
  theirs. The text either side of the cursor is read as it is pasted and isn't stored; where it
  can't be read, in terminals and in Exact mode, nothing changes. History keeps the dictation as
  it was.
- **Keeps long dictations readable in coding agents** (`behavior.readable_terminals`): Claude Code
  and Codex show a long paste as "[Pasted text]", which you can't check before sending. In a
  terminal, a long dictation goes in as pieces of up to 700 characters, about a third of a second
  apart. If the keyboard moves or something is copied between two pieces, the rest isn't pasted.
- **Types in the app you name** (`behavior.voice_routing`): begin with "Type in Slack, ..." and
  the rest goes to Slack, if it is open. Give your own names for apps in
  `behavior.app_aliases`, for example `editor = Visual Studio Code, chat = Slack`. A name that no
  open app has, or that two have, is typed as you said it. "Press enter" at the end doesn't press
  Return in the app you named unless **Sends to the app you name too**
  (`behavior.voice_routing_return`) is on, and never when the app wasn't found. Not on Wayland.

In a terminal, line breaks go in as spaces unless Claude Code or Codex is what runs there: a shell
takes a line break for Return.

### Pausing a dictation

Recording hands-free, you can stop to think. The pause button on the pill, **⌃⌘P** on a Mac,
**Pause Recording** in the menu or `talkies pause` closes the microphone: the system's own
microphone light goes out. The pill says Paused, with the time recorded, **Go on** and **Finish**.
Go on with the same key or button and speak once the pill shows the bars again; Finish, or the talk
key, pastes all of it as one text. A sentence you stopped in the middle of goes on without a full
stop or a capital where you paused. While it is paused, Esc belongs to the app you are in.

Nothing said is thrown away. After five minutes the pill says "Still paused. Your words are safe.",
and it stays so for as long as you like; if Talkies quits meanwhile, the recording is in History
when it starts again. The time limit for dictations counts only the time recorded. Dictating with
the key held there is no pause: letting go ends it. Another letter for the key, or none, is chosen
in Settings, Keys (`behavior.pause_key`). The same key pauses a voice note or a meeting. If a call
begins meanwhile, Talkies can't record it until you finish the dictation, and a notification says so.

### It stops when you do

With Settings, "Finishes when you stop talking" (`behavior.finish_when_quiet`; off by default), a
hands-free dictation ends by itself. The pill's microphone has a thin ring round it. After a silence
the ring starts to empty; any speech fills it at once; when it is empty, the text is pasted. Return
is pressed only if you said "press enter". There are three lengths:

| | The ring starts to empty after | The dictation ends after |
|---|---|---|
| Short | 1 second | 2.5 seconds |
| Normal | 1.5 seconds | 3.5 seconds |
| Long | 2.5 seconds | 6 seconds |

If you say nothing for the first 6 seconds, the microphone closes, the pill says **Didn’t hear
anything**, and nothing is transcribed. The recording is in History all the same, where **Try
again** takes it to the speech model. After a pause, or once you lock a held key, you also
have 6 seconds to begin.

It is only for dictations without a key held. A voice note is for thinking aloud, a meeting has
others in it, and an answer to a coding agent is sent the moment it ends, so those go on until you
end them. While a dictation is paused nothing is counted.

What counts as silence is decided by the voice detector that comes with the speech model, not by
loudness. It was tried on five synthetic voices, at three levels, that stopped to think for 1, 2 and
3 seconds in a quiet room, beside a fan, beside a loud fan and beside somebody typing:

| | Ordinary and quiet voices | A very quiet voice |
|---|---|---|
| Longest silence counted while somebody spoke | 0.1 seconds | 0 in the room and by the fan, 2.4 by the keyboard, 3.3 by the loud fan |
| The end of the speech was found | 0.1 seconds late, 0.3 at most | 0.1 to 0.2 seconds late, 0.3 at most |

None of the four rooms was taken for speech in 30 seconds without a voice. So if you speak very
quietly beside something loud, choose Long. These are computer voices and made-up noise, not a test
with people. Listening takes 2 to 3% of one processor core while you dictate. If the voice detector
can't run, nothing ends by itself and the ring goes away.

### Return finishes and sends

On a Mac, with Settings, "Return finishes and sends" (`behavior.return_finishes`; off by default),
**Return** ends a hands-free dictation, pastes it and presses Return in the app. **Shift+Return** ends
it and only pastes, even if you said "press enter". Return on the number pad does the same.

Every check that a spoken "press enter" has holds here too. With words missing, or after a rewrite
you haven't read, the text is pasted and the pill says **Not sent: press Return**. If you said
nothing, Return isn't pressed.

While you dictate this way Return doesn't reach the app you are in, so Talkies takes it only when
it can't mean anything else: without a key held, not while the dictation is paused, not in a voice
note, a meeting or an answer to an agent, and not within 2 seconds of another key you typed there.

The pill mentions it once, after your fifth hands-free dictation into a chat app, with a button that
turns it on. On Linux Talkies can hear the keys but not keep one from the app, so there is no such
key there: say "press enter".

### Cue words

For something with parts, such as a brief for a coding agent, a mode can have a short list to speak
through. No mode has one to begin with. On the **Modes** page, copy a mode (or change one of yours)
and choose a list under **Cue words**, or type your own between commas: up to six, each of up to 24
characters.

| List | Cue words |
| --- | --- |
| For an agent | Goal, What I see, Leave alone, Done when |
| A bug | What I did, What happened, What I expected |
| An update | Done, Next, Stuck |

Dictate hands-free in that mode, and the pill shows the first cue and, dimmer, the next. Talk about
the first, then go on: **Tab** on a Mac, or say "next" by itself, with a pause before and after it.
**Shift+Tab** goes back one; what you say then is added to what is there. Press Tab twice to skip
one. What you said is pasted with each cue as a heading over its own words, in the list's order.
Cues you said nothing for are left out, and if you used only one there are no headings.

```
## Goal
Fix the login page so that it keeps people signed in.

## Leave alone
The tests and the menu.
```

Headings are Markdown in terminals, code editors and assistants, and a plain line (`Goal:`) in chat,
mail and other apps. A terminal program that isn't known to hold line breaks gets it all on one line.

Your words are parted by when you pressed the key, at the pause you pressed it in or next to, and
never by a model. If you go on without a pause, press between two words. Cleanup, your dictionary
and the mode's rewrite work on each part by itself. A Whisper model doesn't say when each word was
said, so the recording is cut in that pause and each piece is transcribed again, which takes longer
at the end; should words be missing afterwards, the whole is pasted without headings.

While cues are shown Tab doesn't reach the app you are in. As with Return above, Talkies takes it
only hands-free, not while the dictation is paused, and not within 2 seconds of another key you
typed there. On Linux Talkies can't keep a key from the app: say "next", or give `talkies cue` and
`talkies cue back` shortcuts in your desktop's keyboard settings.

### When coding agents wait for you

Claude Code, Codex and Cursor can tell Talkies when they stop and need you, through a hook you add
once ([Hear that it waits](agent-loop.md#hear-that-it-waits-then-dictate)). The menu bar icon then
has the number that wait beside it, and the menu a line for each: "webshop, Claude Code, has a
question, 4 min". **⌃⌘J** on a Mac brings the terminal of the one that has waited longest to the
front, in tmux, Terminal and iTerm2 the very pane or tab. Say your answer, end with "press enter",
and you are taken back to where you were. The key again goes to the next one. Another letter for it,
or none, is chosen in Settings, Keys (`behavior.agent_key`); while no agent waits it does nothing
here and reaches the app you're in. [More about it](agent-loop.md#go-there-and-back).

### Which microphone

Settings › Speech › Microphone lists the microphones connected, best for dictation first, and offers
**Automatic** (the default for new installs), **System default**, or one by name:

1. a headset (USB, or a wired one in the headset jack), whose microphone is nearest your mouth;
2. another external microphone (USB, Thunderbolt);
3. a camera's or a display's microphone;
4. the computer's own microphone;
5. a Bluetooth headset, after the built-in one: while its microphone is open it drops to the
   hands-free profile, and whatever it plays (music, the call) sounds like a phone line;
6. virtual devices (BlackHole, Loopback, aggregate devices, a call app's own device, PipeWire
   filters), an iPhone's microphone (Continuity), and a headset jack with nothing in it. These
   are only used when you choose them by name. When they are all that's connected, Automatic
   doesn't record (the system default may well be one of them) and says to choose one.

Automatic records with the first of 1–5 that is connected, and looks again every 20 seconds
between recordings, so a headset plugged in is used from the next dictation. Settings shows which
one it picked and why ("Using Jabra Evolve: a headset: its microphone is nearest your mouth").
How each device is connected comes from `system_profiler` on a Mac and from PulseAudio or
PipeWire on Linux; names fill in when they don't say. A microphone chosen by name stays chosen:
while it is unplugged, recordings use the system default, and it is used again once it is back.
An install made before Automatic keeps `microphone = "default"` (System default) until you
choose Automatic.

On a Mac a microphone that changes while it records (a headset switching its sample rate, the
system default replaced by another, the computer waking up) is opened again by itself, with
silence in place of the moment between. A microphone chosen by name that is unplugged for more
than two seconds ends its recording, as before.

At every stop Talkies compares the length of the audio with the time it recorded. If more than 2%
and half a second are missing, the log and the recording in History say how much, and a
notification says so the first time. Time paused, the moment a microphone takes to open and a
microphone that was unplugged don't count.

### Other sound

**Settings → Speech → Other sound while you dictate** says what happens to music, videos
and calls while you dictate or record a voice note. While a voice note is paused, other sound is
back as it was. It never applies to a meeting recording.

- **Leave it** (the default).
- **Turn it down**, to a quarter of its volume.
- **Mute it**.
- **Pause music, mute the rest.** On a Mac this pauses Music, TV and Spotify; macOS asks once
  whether Talkies may control each. On Linux it pauses every player the desktop knows, browsers
  included. A video in a Mac browser can't be paused reliably, so it is muted instead.

Afterwards everything is as it was: the same volume on the same output, unmuted only if Talkies
muted it, and only the players Talkies paused play again. If you change the volume yourself
meanwhile, yours stays. After a crash the volume and the mute are put back when Talkies next
starts, and the music too if that is within 5 minutes.

### Spoken commands

- Say "new line" or "new paragraph" to control layout, and punctuation by name where you want it:
  "comma", "period" (or "full stop"), "question mark", "exclamation point", "colon", "semicolon",
  "open quote" / "close quote", "open paren" / "close paren", "dot dot dot".
- Talk about a mark and it stays a word: "explain the word comma", "split on comma", "replace
  comma with semicolon", "comma separated", "the trailing comma", "the trial period", "a big
  question mark", "put a new line under each name". A period with "the" or "a" before it and the
  sentence running straight on is a noun too: "the sprint period ends in March". "After that comma
  we left" still gets its comma. When Talkies reads you wrong, say "literal" first: "literal comma"
  is always the word.
- End a dictation with "press enter" (or "hit return") to paste it and press Return, for example
  to send a chat message. "It closes when I press enter" and "the words press enter" are
  sentences about the key: they are written, and nothing is sent. Where Talkies can read the
  field, Return waits until your words are in it (up to a second and a half) and isn't pressed if
  they don't appear. Where it can't, Return follows a short pause; under Xorg, only once an app
  has asked for the text.
- Now and then the speech model gives no words for what you said and hears only the "press enter",
  "never mind" or "delete that" after it. Then nothing is pressed, taken back or edited: the
  recording is kept in History, under **Needs a look**, even with "Keeps dictation audio" off.
- Say "scratch that" (or "never mind" by itself) to take back the sentence you just said, or
  correct yourself as you go: "meet Tuesday, no, Wednesday" is written "meet Wednesday", and "at
  2, actually 3" keeps only the correction. Not in meetings, where someone else may say it.
  Only where it is certain: "never mind the styling", "there's a stale file, delete that" and
  "use tabs, no, I mean spaces" are written as said.
- Set `behavior.paste = false` for clipboard-only operation.

### Dictating to coding agents

**I dictate to coding agents** (Settings › Cleanup, and setup's **Connect your assistants** step
when Claude Code or Codex is on the computer) turns on three things in one go, which are off to begin
with: [code said aloud](#spoken-code) is written as code, files become
[@ mentions](#names-from-your-projects), and a long dictation is pasted into a terminal in
[pieces you can read](#where-your-words-go). The first two go into a new mode, **Coding agents**, for
terminals, code editors and coding agents. It is otherwise as the mode those apps had, so mail and
chat don't change, and neither does an app you gave a mode by name. The row lists what it would change
before you press **Turn on** and what it changed after, and **Undo** puts that back, also after a
restart. If you have edited or renamed the new mode by then, Undo keeps it and only stops it applying
by itself. If you have removed it, the mode those apps had before still gets them back.
It isn't needed for an agent to read your meetings, which is
[connecting it](mcp.md). @ mentions still need a folder you allowed, and a
misheard flag is still misheard: read a command before you run it.

### Spoken code

Code said aloud is written as code in the Exact cleanup, and in your own cleanup when you turn on
"Writes code you say as code" (`behavior.spoken_code`; off by default):

| Say | Get |
| --- | --- |
| "camel case user id", "snake case user id" | `userId`, `user_id` (also kebab, pascal and constant case) |
| "all caps server underscore key" | `SERVER_KEY` |
| "lib slash v3 underscore one underscore zero dot json" | `lib/v3_1_0.json` |
| "run with double dash log dash level equals info" | `run with --log-level=info` |
| "npm test dash dash dry run", "python dash m pytest" | `npm test --dry-run`, `python -m pytest` |
| "slash src slash index dot ts", "dot env" | `/src/index.ts`, `.env` |
| "https colon slash slash api dot example dot com" | `https://api.example.com` |
| "git diff main dot dot dot head" | `git diff main...head` |
| "run slash code review" | `run /code-review` |
| "Run npm test double dash double dash grep auth" | `Run npm test -- --grep auth` |
| "Email jane at example dot org" | `Email jane@example.org` |
| "backtick git status backtick" | `` `git status` `` |
| "open brace", "a double equals b" | `{`, `a == b` |

Check case-sensitive command flags before running a command. Talkies keeps the case it
received from recognition. It leaves punctuation words inside existing flags, paths and
addresses alone, including `--period`, `src/comma/file.py` and `a.period@example.org`.

Numbers that the speech model left in words become digits where a developer reads them so, in
every dictation (`behavior.spoken_numbers`; on by default): "port eighty eighty" is port 8080,
"Python three point twelve" is Python 3.12, "two hundred milliseconds" is 200 milliseconds, "a
four oh four" is a 404. "Twenty people", "a hundred times" and "half past four" stay words, and so
do most prices, scores and heights said as two numbers ("sixty two fifty", "five ten"). Two numbers
that could be a year ("nineteen fifty") are written as one, 1950, unless a word such as "paid",
"cost", "total" or "won" comes before them. "Localhost colon three thousand" is `localhost:3000`
wherever punctuation is taken by name.

A cased name ends at a pause, at a small word ("to", "in"), at a verb, or where you say "end
case". Talked about, these words stay words ("we argued about camel case", "a slash in the
budget"), and "literal" before one keeps it: "literal dash".

### Names from your projects

In a terminal or editor that works in a git repository, Talkies can spell names as that project
does: say "open auth provider dot tsx" and it writes `open AuthProvider.tsx`, if that file exists.
It asks before it reads any names, and they stay on this computer.

What it reads in a folder you allow is the names git tracks (files, folders and branches) and the
packages the project lists. It opens the source files too, for the names inside them, only if you
choose that for the folder.

<details>
<summary>Which folders it asks about, and what it reads</summary>

The first time you dictate in a project, a notification says that the Dictionary page has a
question: whether to use names from the folder the project is in ("Use names from ~/Dev?"). You can
allow the folder, that project only, or neither. Until then Talkies only looks whether there is a
repository. Projects in Documents, Desktop or Downloads are never asked about; add such a folder by
hand on the same page.

The packages are those in `package.json`, `pyproject.toml`, `Cargo.toml` or `requirements.txt`.
**Those, and names inside the code**, chosen for a folder on the same page, is the second step:
Talkies then opens the source files, for the names of functions, classes and variables. Ignored
files, links, `.env` and files that look as if they hold a secret are never opened.

The names are in one private file for each project, until you press **Delete them** or take the
folder back.

</details>

<details>
<summary>When words become a name, and how to stop one</summary>

A phrase becomes a name only when it was clearly said as one (its ending, or a word such as "file",
"component" or "function" beside it, or letters that make no English) and the project spells it one
way only. "The user profile component" is written `UserProfile`, and "the fix checkout redirect
branch" `fix/checkout-redirect`. "Update the user profile" stays English.

History lists each name written under the dictation, with **Don't do this**: those words are then
left as you say them, everywhere, until you remove that line on the Dictionary page. The same page
counts, from History on this computer, how many of the dictations made there had a name spelled for
you.

Dictations already made keep their names when you delete a project's names or take its folder back.
[**Transcribe again**](#transcribe-again) writes the same names for the same words, from what
History noted, without looking at the project.

</details>

<details>
<summary>How it finds the project, and files as @ mentions</summary>

Talkies finds the folder from the program running in the terminal's front tab (or tmux's active
pane), or from the title of the editor's window. Over ssh or in a container there are no names. On
a Mac, a folder in Documents, Desktop, Downloads or on another disk makes macOS ask too, once,
when you add it.

**Writes files as @ mentions** (`behavior.file_mentions`; off by default) turns "look at file auth
provider" into `look at @src/AuthProvider.tsx`, which coding agents open.

</details>

<details>
<summary>In config.toml</summary>

The folders are in `[project_folders]` and the words left alone in `[project_words_off]`:

```toml
[project_folders]
"~/Dev" = "names"          # or "code": names inside the source files too
"~/Dev/client" = "never"   # the deepest folder decides

[project_words_off]
"user profile" = "UserProfile"
```

</details>

### Correct the last dictation

One word came out wrong. Hold **Shift** with the talk key and say it again: what you say then is
never new text, always about the last dictation. While you hold the keys the pill shows a pencil
and the end of that dictation.

| Say | What happens |
| --- | --- |
| "Priya" | The word that sounds most like it is changed: "Ask Kriya about it" to "Ask Priya about it" |
| "at four on Wednesday" | The part between the words that match: "at three on Wednesday" gets its four |
| "spell that K R I Y A", "change catch to C A C H E" | The word as you spell it |
| "change X to Y", "delete that", "make that a list" and the other [spoken edits](#spoken-edits) | As there, whether or not those are turned on |

New words are written as your dictionary, and the project in front, write them. When two places fit,
the pill shows both: press **1** or **2** (macOS), click one, or hold the keys again and say "the
second one". When none does, it says "Nothing sounds like “Priya”" and nothing changes. What you said
is kept all the same, in case it was meant as a dictation: more than six words in History, fewer
under its Discarded filter. Shift counts only when you hold it for this: still down from a capital
letter you just typed, it is let be.

After a change the pill offers **Undo**, and **Remember**, which adds the word to your dictionary, or
to [a client's](scoped-words.md) when the dictation was made in a mode that uses one. Where the mode
uses both, it asks which.
History keeps both versions. The change is made where the dictation was pasted, with the checks
[spoken edits](#spoken-edits) have, up to 10 minutes after. Where Talkies can't check (a terminal,
a Wayland app, text typed over since), the corrected text is on the clipboard and the pill says so.

**Settings → Keys → Correct the last dictation** changes Shift to another key, or turns this off
(`behavior.correct_key`).

### Spoken edits

Turn on "Edits your last dictation when you say so" in Settings › Cleanup (`behavior.spoken_edits`; off by default, see
below). Then a dictation that is only one of these phrases edits the dictation Talkies pasted
just before, instead of being pasted itself. The Shortcuts page lists them too.

| Say | What happens |
| --- | --- |
| "change Tuesday to Wednesday", "replace the meeting with a call" | Those words become the new ones wherever they are in it (whole words, any case; a capital at a sentence start stays). Up to 5 words to find and 6 to write. Both are spelled as your dictionary writes them; the words to find are looked for as you said them first. If they aren't in it, what you said is pasted as a dictation |
| "delete that", "scratch that" | Deletes it |
| "undo that", "undo" | Takes back the last spoken edit; with none, the paste |
| "delete the last word", "delete the last sentence" | Deletes the end of it |
| "capitalize that", "all caps that", "lowercase that" | Capitals on every word, all capitals, or none |
| "make that a list", "make that a numbered list" | An item for each sentence, or else each part between commas ("milk, eggs and bread") |

"That" or "this" alike. The phrase has to be the whole dictation, in English: "please delete
that", "change it to blue", "delete that file" and "can you change Tuesday to Wednesday?" are
dictations. The pill says what was done ("Changed “Tuesday” to “Wednesday”").

**When it acts.** Only on the last dictation, pasted into the same app (on Linux, the same
window) less than 2 minutes before: long enough to read back a few sentences and say what to
fix, short enough that it is still what you are looking at. After that, or after the dictation
was sent with "press enter", taken back with the pill's Undo, or followed by another paste from
Talkies, the phrase is a dictation again. Before changing anything, Talkies checks that the text
it pasted is still just before the cursor, with nothing selected:

- **macOS:** through Accessibility, reading the focused field's text; it must be the field the
  dictation was pasted into. Talkies selects the text by its range, checks that exactly that
  text is selected in that field, then pastes the new text over it (or presses Delete).
- **Apps that show no text through Accessibility, and Linux (Xorg):** Talkies selects back over the text
  with Shift+Left, one press per character, copies the selection and compares it with what it
  pasted. If they differ, Right puts the cursor back where it was and nothing else changes. The
  check is the same as on the Mac (the selection must be exactly what was pasted), so this is a
  guarded fallback rather than a refusal; what it costs is a moment of visible selection, and
  text on several lines (a list) is not checked this way, so it is not edited.
  Before that, Talkies makes sure nothing is selected (Shift+Left would only shrink a selection).
- **Not in Wayland apps yet.** The keys that select the text don't reach them. Talkies says "Not
  edited", types nothing and keeps your words in History. Log in with **Ubuntu on Xorg** to use
  spoken edits.
- Never in a terminal (its text is the shell's, not a field). Password fields are never read; they
  don't let text be copied, so the keyboard check fails there too.

If the text has changed while the cursor is a plain cursor in the same app (you typed after it,
sent it, or clicked elsewhere), your words are pasted as a dictation and the pill says "Not
edited" and why. ("Delete that" on its own was always taken back as a correction, so then
nothing is pasted.) If pasting could replace something (text is selected, or the cursor is in
another field or app), nothing is pasted: the pill says "Not edited" and the words are kept in
History. The 2 minutes count from the dictation, not from the last edit.

**History.** The dictation's row takes the edited text, lists the edits said, and keeps the text
as first pasted: "Use what you said" puts that back in History (the app keeps the edited text).
A deleted dictation stays as cancelled; `talkies undo` pastes it again. The edit command itself
is not saved, and its audio is deleted.

**Why it is off by default.** The bar set before building it was at most 1 ordinary dictation in
2,000 taken for a command. The dictation history it was checked on held only 52 dictations: none
matched, which meets the bar as written but cannot show a rate that low.

### Spoken lists

Say a list and it is written as one: "I need three things. First, milk. Second, eggs. Third,
bread." becomes a heading and a numbered list, and "Agenda, bullet point budget, bullet point
hiring" a bulleted one. The list starts at "first" (or "number one", or "one,") and the markers
must come in order; without punctuation around them it takes three items, so "I came first and
she came second" stays a sentence, as do "first of all" and "at first". Said far apart, "first",
"second" and "finally" are a way of telling something: they make a list only when you announced one
("there are two reasons", "here are the steps") or counted on to "third". "The second bullet point
is wrong" and "add a bullet point about pricing" are sentences about one.

### Snippets

Open a nonprivate dictation or voice note, then choose **More › Save as snippet**.
If you are viewing a different version of a note, the draft uses the displayed wording.
Review the text and choose a phrase of 2 to 60 characters. Save up to 4,000 characters of
text. Cancel leaves your Dictionary alone. A saved snippet is independent of its source.
Deleting the recording leaves the snippet in Dictionary until you delete it there.

Say the phrase in a mode that uses snippets. To reuse it silently, choose **Copy** beside
the phrase in Dictionary, or press ⌘K on Mac or Ctrl+K on Linux and choose **Copy a snippet**.
On Mac you can also open the panel over another app with ⌃⌘K, search for “snippet”, press
Return and select a phrase. Only the phrase names appear there. Copying leaves the next
paste to you.

To personalize a single reply, choose **Adapt a copy** beside the snippet, or find
**Adapt a snippet** in the main window’s command palette. Edit the text directly. For
repeated fields, try a saved phrase like `Hi {{name}}, can we meet on {{day}}?`.
Type each value and choose **Fill fields**. The same name fills every matching field.
Edit the result in **Your copy**, then choose **Copy this version**. Resolve all fields
first. Speaking the phrase or using ordinary **Copy** always uses the original, including
any literal braces.

The draft stays in this window until you copy it or choose **Close copy**. Switching
pages keeps it. A changed or deleted source blocks copying the stale draft. The clipboard
is separate from Talkies and may be visible to other apps.

Snippets write saved text when you say a phrase: "my calendar link" becomes the link, "sign off"
your signature, line breaks included. Add them on the Dictionary page or in `[snippets]`:

```toml
[snippets]
"my calendar link" = "https://cal.com/you"
"sign off" = "Best,\nSam"
```

Case and punctuation in what you say don't matter, the longest phrase wins, and a dictation that
is only the phrase becomes only the text. Snippets apply to dictations and notes, not meetings.

### Style by app

Dictations take a style from the app they go into (Settings › Rewriting › Style by app, or `[styles]`):
messages (Slack, WhatsApp, Messages, Discord, Teams) are casual by default, without a final full
stop, as people write in chat; email, code (terminals and editors) and everything else are
written as said. The styles are "as-said", "formal" (capitalised, ending in a full stop),
"casual" and "lowercase". An app can have its own, whatever its kind has: add it below the kinds,
or write `"Slack" = "lowercase"` under `[styles]`. Styles brought over from another app are listed
there too.
Browsers count as "everything else", whatever the page. Snippets keep their own case.

### Rewrite by app

Save an instruction for an app (Settings › Rewriting › Rewrite by app, or `[transforms]`), such as
`"Slack" = "Turn this into a short, friendly Slack message"`, and the model under
[Edit text with](#who-edits-text) rewrites each cleaned dictation into that app before it is
pasted. No app has one until you add it. With a local model (Ollama, LM Studio or llama-server)
nothing leaves the computer; with Claude Code or Codex, the dictations into those apps are sent
to Anthropic or OpenAI. The pill shows the rewrite working, with a Cancel button. If the model
doesn't answer within `behavior.transform_timeout_seconds` (4 s, local) or
`behavior.cloud_edit_timeout_seconds` (30 s, Claude Code or Codex), the answer is empty, the
dictation is longer than 6,000 characters, or you press Cancel, the dictation is pasted as
spoken and the pill says why; so it is when the rewrite [doesn't hold
up](#kept-your-words) against what you said. History shows what you said, with **Use what you
said** and **Rewrite again**. One you marked private is
rewritten again only by a model on this computer.

### The talk key on Linux

The main dictation flow is press-and-hold with a configurable key:

1. Open the window's **Shortcuts** page. Under **Talk key**, choose a key, type its name, or select
   **Detect key…** and press the one you want. Then select **Save**.
2. Hold the selected key and speak; release it to transcribe and paste.
3. Double-tap the selected key to lock recording hands-free, then tap it again to stop.

Right Ctrl is the default, but some laptops have no physical Right Ctrl. The X11 key map alone
cannot tell which keys are actually present. Detection observes a real key press and can capture
a Copilot key even when it sends a key combination.

The installed GNOME shortcut, **Ctrl+Super+Space**, remains as a fallback toggle: press once to
start, speak, then press again to stop and paste. GNOME custom shortcuts do not expose key-up
events, so they work as toggles, not as hold shortcuts.

## Command Mode

Select some text, press the Command Mode key, say what to do with it ("make this more formal",
"turn this into bullet points", "translate to Spanish") and press the key again: the selection is
replaced by the result. With nothing selected, the answer is typed where the cursor is ("write a
polite no to this invitation"). On a Mac, **Esc** cancels while it listens; on Linux, **Cancel** on
the pill does.

It has no key until you choose one: **Settings → Keys → Command Mode key → Choose a key…**, then
press the keys you want. Control+Command+E (Control+Super+E on Linux) is free on both systems; in
Xcode it is Edit All in Scope, so choose another if you use that. A shortcut that something else in
Talkies has is refused, and the message names what has it. **Command Mode** in the Mac menu bar or
the Linux top-bar menu and `talkies command` start it too. On Wayland, Talkies hears the key only
once you are in the `input` group ([Wayland](#wayland)); until then, give the command
`talkies command` a custom shortcut in GNOME's keyboard settings.

The model under [Edit text with](#who-edits-text) does the edit: by default a local model server,
[Ollama](https://ollama.com) or LM Studio with any chat model (set `behavior.notes_model` to pick
one), so the text never leaves the computer; or Claude Code or Codex. While it works the pill says so, counting the seconds, with a Cancel
button (Esc does not cancel it: the key goes to the app). With no local model running, the pill
says to start Ollama or LM Studio, and nothing is changed. The recording is not kept; History
keeps the instruction, the result, and who edited it. As with transforms, the result goes in
only [where you selected the text](#only-where-you-selected-it).

## Cleanup levels

Settings › Cleanup sets how much Talkies tidies a dictation, in one choice:

| Level | What it does |
| --- | --- |
| **None** | The words as transcribed. Spoken punctuation, "new line", snippets, your dictionary and style by app still apply |
| **Light** | Leaves out "um" and "uh", spells your dictionary words your way, and spells names as they appear on screen |
| **Standard** (default) | Light, and also leaves out verbal tics, keeps the words you correct to ("scratch that"), and writes spoken lists as lists |
| **Polished** | Standard, then the model under [Edit text with](#who-edits-text) smooths each dictation: grammar, punctuation, false starts. An edit that is seen to [answer you or change a fact](#kept-your-words) isn't pasted; read what matters before you send it, as not every change is seen. If it fails, takes too long or you press Cancel, the Standard text is pasted |
| **Custom** | Shows the six switches behind the levels, to set each yourself |

None, Light and Standard set those switches (`behavior.remove_fillers`, `remove_verbal_tics`,
`backtrack`, `spoken_lists`, `spell_vocabulary`, `context_awareness`); they use no model, and a
dictation at Standard comes out exactly as with those switches on, as before levels existed.
Changing one switch from the window makes the level Custom. In `config.toml`,
`behavior.cleanup_level` other than `"custom"` sets the six switches, whatever the file says for
each; empty follows the switches. None, Light and Standard never send a dictation anywhere by
themselves; Polished sends each one when Edit text with is Claude Code or Codex. (A rewrite set
for the app, or a held transform, sends that dictation at any level, and takes the place of
Polished for it.)

## Modes

A mode is a way to dictate, with a name. Three come ready, and there is nothing to set up:

| Mode | What it does |
| --- | --- |
| **Everyday** (default) | The cleanup, styles and rewrites chosen in Settings |
| **Exact** | For when every word counts. Only "um" and "uh" are left out: "like", repeats and corrections stay, with no lists, styles, snippets, rewrites or model, and Talkies doesn't read the window. [Code said aloud](#spoken-code) is written as code, and [names from a project](#names-from-your-projects) you allowed are spelled its way. Spoken punctuation, numbers as digits, your dictionary, @ mentions and a closing "press enter" work as Settings has them |
| **Polished** | The Polished [cleanup level](#cleanup-levels), whatever level Settings has. It needs a model under [Edit text with](#who-edits-text), and sends the dictation away if that is Claude Code or Codex |

Talkies uses the mode whose shortcut you hold, then the one you picked for the next dictation,
then a matching [website on a Mac](site-modes.md), then the app in front, then your default.
It is settled as you press the key, so
changing apps while you speak doesn't change it. The pill shows the mode's name when it isn't
your default.

- **By client or project** — Attach [client and project dictionaries](scoped-words.md) and choose whether
  to include the personal list. Lists affect the dictated words, not access to History.
- **By website** — Adding exact hostnames on the **Modes** page allows Talkies to read the
  foreground browser's document address on a Mac to choose a mode. Review imported site rules.
- **By model** — Custom modes can select the speech engine set for dictation or meetings.
  If the meeting engine is unavailable, the dictation engine takes over. Enter a local writing
  model name to override the model for local rewrites. The mode's card says when this computer has
  no such model. This keeps the existing provider and server settings. See [workflows and limitations](workflows.md).
- **By app:** on the **Modes** page, choose apps, or a kind of app: messages, email, or
  terminals, code editors and coding agents. An app has one mode, and its own comes before its
  kind's. No app has one to begin with: Everyday is used everywhere, terminals included, since what
  it leaves out there (a "like" or "you know" that is plainly a filler, a word stumbled over) is
  clutter. If you would rather a coding agent got every word, **Use in terminals and code editors**
  on Exact's card does that. With Everyday as the default and no mode assigned to that group,
  **Use Exact for code** offers the same shortcut. App-specific choices keep priority.
  **Undo** removes that assignment. **Don’t suggest again** hides the suggestion.
- **By shortcut:** give a mode one, and hold it to dictate in that mode, or tap it to pick the
  mode for your next dictation (tap it again to take that back).
- **By hand:** **Use next** on the Modes page, or `talkies mode Exact`, picks a mode for one
  dictation; `talkies mode` lists them. A dictation you cancel doesn't use up the pick, and a
  restart forgets it.

Each mode's card shows one sentence before and after, cleaned by the same code as your dictations.
Type up to 1,000 characters in **Try your words** and choose **Try sample** to compare your
saved modes. **Reset sample** brings back the example. This local preview skips recognition,
app and website styles, project context and model rewrites. It leaves your clipboard and History
alone. Leaving Modes clears your sample.

To make a mode of your own, copy one and change its name, apps,
shortcut, cleanup level, any one switch, its [cue words](#cue-words), or its rewrite: an instruction for the model under [Edit
text with](#who-edits-text), of up to 4,000 characters, with its line breaks kept. Keep it short
all the same: a model on your computer may miss rules in a long one, and has 4 seconds before your
words are pasted as the mode cleaned them (`transform_timeout_seconds`). Claude Code and Codex
have 30, and send the dictation away. For a long prompt, with headings, a list or an example, use
a model larger than 2 to 3 billion parameters, or Claude Code or Codex. One of 2 billion, given 12
dictations with such a prompt in December 2026, returned the dictation or the prompt itself 11
times; one of 3 billion answered 10, not always rightly. What a model makes of it is
[checked](#kept-your-words) by one reading of the whole instruction: a single line that asks for a
name or number to be changed loosens the check for every dictation in that mode. Leave out
examples with real names or numbers, which can end up in your text.

**What the model does** says how an answer is checked. **Edits what I say** compares it with your
words, and pastes yours if it seems to lose or change something. **Writes something new** is for
answers and replies, where there is nothing to compare: only a refusal or your instruction given
back is caught, so read it before you send it. Talkies guesses which from the instruction, and
says it is a guess. Choose the other if it is wrong: your choice stays when you change the
instruction, until you press **Guess again**. When a dictation went in unchecked by a guess,
History says so, with a link to the mode. It says the same of Rewrite by app and transforms, which
always go by the guess.

With a Whisper that knows many languages, a mode can also have its own language; Parakeet and
Qwen3-ASR hear the language for themselves.

One rewrite at most is applied to a dictation. The shortcut of a [transform](#transforms) held
while you speak works in every mode: the mode cleans your words, then the transform rewrites them
in place of the mode's own rewrite. A mode's own rewrite takes the place of
[Rewrite by app](#rewrite-by-app), and Exact uses neither.

History says which mode a dictation was made in when it wasn't Everyday, and
[**Transcribe again**](#transcribe-again) starts on that mode, even if you have removed it since.
Voice notes and meetings have no mode.

Your own modes, and where the built-in ones apply, are in `config.toml`, one line each:

```toml
[modes]
"Exact" = { kinds = ["code"] }
"Client email" = { level = "polished", apps = ["Mail"], key = "Control+Alt+e", instruction = "Write this as a short email" }
"Agent brief" = { cues = ["Goal", "What I see", "Leave alone", "Done when"] }
```

An instruction over 4,000 characters there is never cut, since half of one can ask for something
else. It isn't used, and the Modes page, `talkies mode`, the pill and the log say so.

`level` is `"settings"` (the cleanup Settings has), `"exact"` or a cleanup level. A switch named
as under `[behavior]`, such as `spoken_code` or `file_mentions`, or `snippets`, `styles` or
`project_names`, changes that part only. `writes` is what the model does with the instruction,
`"edit"` or `"new"`; without it Talkies guesses.

## Transforms

A transform is a named instruction (Settings › Rewriting › Transforms, or `[named_transforms]`), such as
`"Make it formal" = "Rewrite this in a clear, formal tone."`, with an optional shortcut
(`[transform_keys]`, such as `"Make it formal" = "Control+Alt+f"`). Three come ready: Fix grammar,
Make it formal and Make it shorter; none has a shortcut until you give it one.

- **Tap the shortcut with text selected:** the selection is replaced by the rewrite. With nothing
  selected, the pill says to select some text.
- **Hold the shortcut and speak:** Talkies listens while you hold it (just as with the talk key),
  then pastes the dictation rewritten by the transform. If the model fails, what you said is
  pasted as spoken.
- **Menu:** Transform Selection in the Mac menu bar or the Linux top-bar menu.
- **Terminal:** `talkies transform "Make it formal"`; `talkies transform` lists them.

### Only where you selected it

The model takes seconds, and you may move on meanwhile. Talkies notes where the selection is
when a transform or Command Mode starts: the app and window, the field, and the place in the
field. When the result is ready it replaces the selection only if all of them are the same and
the same words are still selected. If you went to another document, another field, or another
part of the text (even one with the same words selected), nothing is replaced: the result is on
the clipboard and in History, and a notification says so. If the keyboard moves to another
window or field while Command Mode is reading the selection, the command stops there: the words
it copied may be another field's, so they aren't sent to the model. It stops too when the app
shows text selected but copying it gives nothing.

Where the app shows that only the cursor is placed, with nothing selected, a transform says
"Select text first", and Command Mode types its answer at the cursor. Some apps (VS Code) copy
the whole line when nothing is selected; that line is never treated as the selection.

On a Mac this is read through Accessibility; on Linux through AT-SPI, which most GTK and Qt apps,
Firefox and LibreOffice provide (Chromium and Electron apps once their accessibility is on). An
app that shows neither is checked as before, by app (and window, on Xorg) and by the selected
words, and the log says the field was not verified. The selected words are compared last,
right before the paste. One gap remains: the same words selected at the same place in another
field that the app can't tell apart are replaced.

While Talkies reads the selection, your clipboard is kept. If it changes more than once (a
clipboard manager writing too), what is there isn't treated as the selection and isn't replaced.
When pasting, if something else is copied as Talkies puts its text on the clipboard, nothing is
pasted (a paste could insert that copy instead). If the clipboard can't be read at all, nothing
is pasted and the clipboard is left as it was (on Linux, also when the app holding it doesn't
answer within 3 seconds). In both cases the text is in History. One gap remains: something you
copy at the very moment Talkies takes the clipboard can be replaced by what was there before it.
That happened in 2 of 340 trials on X11 that moved the keyboard and copied things at random.

Talkies puts your clipboard back only when it can tell that what is there is still its own: the
text it placed, or the text the copy keystroke left, with the same formats. Anything else stays,
even something it can't tell apart from its own. So if the copy keystroke puts an image on the
clipboard (an image selected), the image stays there. If the keyboard moves as the result is
pasted, Talkies says the result may have gone elsewhere, and leaves it on the clipboard.

A shortcut is one key with at least one modifier (Control, Alt/Option, Shift, Super/Command), or a
function key alone (F1–F24). Settings' **Detect keys…** records one; you can also type it. The
talk key, and on the Mac ⌃⌘V, ⌃⌘C, ⌃⌘M and ⌃⌘P, can't be used, nor can one transform's shortcut be
another's. On the Mac, Talkies keeps a transform's keys from the app in front. On Linux (Xorg,
or Wayland through the keyboards' device files, as for the talk key), Talkies listens to the
keyboard alongside the app in front, which also sees the keys: choose a combination it doesn't
use, such as Ctrl+Alt and a letter. On Wayland, only the keys of the talk key and of transforms'
shortcuts are named; others are seen only as "a key". Wayland shortcuts are unit-tested, not yet
tried on a Wayland session.

The rewrite is done by the model under [Edit text with](#who-edits-text), with the pill showing
it working and a Cancel button. History saves each one: the instruction, how long the selection
was, the result, and who edited it.

## Who edits text

Settings › Rewriting › **Edit text with** chooses the model for Command Mode, transforms, a
mode's rewrite, Rewrite by app and the Polished cleanup level (`behavior.edit_provider`):

- **A model on this computer** (`"local"`, the default): Ollama, LM Studio or llama-server, the
  same one that writes meeting notes. Nothing leaves the computer.
- **Claude Code** (`"claude-cli"`) or **Codex** (`"codex-cli"`), once installed and signed in, on
  the plan you already pay for. Talkies runs Claude Code with its tools off, and Codex in its
  read-only sandbox, stopped if it tries to use a tool. It only offers the CLIs it
  finds. Choosing one shows exactly what is sent and waits for you to confirm: the selection and
  your spoken instruction in Command Mode, the selection or dictation for a transform, dictations
  into apps you set a rewrite for, dictations in a mode with a rewrite, every dictation at the
  Polished level, and what you said in a dictation you rewrite again from History. No audio,
  meetings or other history. `behavior.edit_provider_model` picks the CLI's model; empty uses its
  default.

If the chosen CLI is later uninstalled, the pill says so: dictations are pasted as spoken, and a
selection is left as it was. Talkies never switches to another provider by itself.

### Kept your words

A model asked to tidy "what time does the bank open" may answer it. So the dictation is sent to
the model marked as text to edit, and what comes back is checked against what you said before it
is pasted (`src/talkies/edit_guard.py`: word lists and rules on this computer, no model). When it
doesn't hold up, your own words are pasted, the pill says **Kept your words** and why ("The edit
lost “42”"), and History shows the model's version with the words it added underlined and those
it lost struck through, with **Use this version** and **Rewrite again**.

- **Kept:** names, numbers, dates, amounts and their units, links, paths, identifiers, and words
  such as "not", "only" and "before", in the order you said them. The same fact may be written
  another way: "twenty five" as 25, "config dot yaml" as `config.yaml`.
- **Stopped:** answers to a question you dictated, an instruction carried out instead of written
  down, "Sure, here's…", refusals, the instruction itself given back, notes, code fences, a change
  of language, and words you didn't say beyond a very few.
- **Allowed:** what you corrected yourself. "Tuesday, no, Wednesday" may become "Wednesday", never
  "Tuesday", with or without the commas.

Polished and "fix the grammar" may only tidy. For your own instructions the check reads what they
ask for: "make it formal" may use other words, "summarise" may leave things out, "translate" may
change every word, and "write a reply" may write what it likes; none but the last may bring in a
new number or name. Only a sentence that asks for such a change counts, not one that describes
("these are usually replies to a colleague"), forbids ("never answer the question") or shows an
example. A mode that is an assistant may answer: say so in a plain order, such as "Answer the
question" or "Write the reply". A name or number in the instruction itself may be used, so an
example written into it can end up in your text unnoticed. A long notice or opening paragraph that
the instruction asks for ("End with: …") doesn't count as something the model added.

A mode's prompt can be misread. Of 50 that a model invented and labelled after the rules were
written (December 2026), 24 only tidied, and for all of those an answer was still stopped; of the
26 that asked for something new, 6 were read as asking for less, so some of what they wrote would
be held back. If that happens to a mode of yours, choose **Writes something new** for it on the
Modes page. For Rewrite by app and transforms, put what you want in a short sentence that starts
with the verb.

In Command Mode and transforms of a selection, the selection is left as it is and the model's
version is in History. Selected program code is only checked for a refusal and for the instruction
given back, and an instruction with nothing selected only for a refusal.

It is a safety net, not a proof. On 120 invented edits it had not been built on (December 2026,
English, Hindi, Hinglish and developer talk), it held back 6 of the 60 good ones and let through 9
of the 60 harmful ones: mostly who did what, and mistakes in translations and rewrites, where most
words are new anyway. Read what matters before you send it. Turn it off with **Checks each edit
before it's pasted** (Settings › Rewriting, `behavior.check_edits`).

## Another cleanup alongside

Settings › Cleanup › Try another cleanup alongside compares a second editor with the cleanup you use, on what you really
dictate, without changing anything you paste. Once a dictation is pasted, the shadow editor
cleans it up again in the background (from what was heard and what was pasted), and History
shows its version under yours as "Shadow (model)", with the differing words marked and a Copy
button, or "same as pasted". The History list marks dictations whose shadow differs, and
Settings counts this week's: compared, different, and those Talkies' own
[check](#kept-your-words) would have held back. Private dictations, meetings and voice
notes never have one.

- **Talkies cleanup editor** (`"editor"`, experimental): a `.gguf` file (`behavior.shadow_model`)
  that llama.cpp's `llama-server` runs on this computer. Talkies starts it with the first
  dictation, on a free loopback port, and stops it after 10 idle minutes.
- **A model on this computer** (`"local"`): the server that writes meeting notes.
- **Claude Code** (`"claude"`) or **Codex** (`"codex"`): each dictation you paste is sent to
  Anthropic or OpenAI; Settings says so and waits for you to confirm.

One dictation is asked at a time; if more arrive than it keeps up with, at most two wait and the
oldest beyond that is skipped. An answer cut off at its length limit, or more than three times
the draft's length, is kept as "truncated", never as a version. `talkies shadow export [--since
7d] [--out FILE]` writes each shadowed dictation (never a private one) as a JSON line, readable
by you alone: `id`, `created_at`, `app`, `raw_text`, `pasted`, `shadow`, `provider`, `model`, `guard`
(why the check would have held it back, or empty).

Claude Code and Codex take some seconds. A local model's speed depends on the model and the
computer. Cancel stops the CLI at once (its process is ended).

## Transcribe files

### In the window

Drop audio or video on the window, or choose **Transcribe a file…** at the top of History: MP3,
M4A, WAV, MP4, MOV, MKV, WebM and most others. History shows how far each file has got, with a
time left once a few seconds of it have been measured, and **Cancel**. Several files take turns.
When one is done it is in History under its file name, with its words, its sound, a Markdown note
and the people speaking told apart, so it can be named, searched, written up and asked about like
a meeting. It counts as one: assistants you connected can read it unless you make it Private, and
its sound is kept or not as **Settings → Meetings** says for meetings.

- **Dictation comes first.** The speech model works on one stretch of sound at a time. A file
  asks for at most 25 seconds of sound at once (12 where the model is slow), and for none from
  the moment you start to dictate until your words are pasted. While a meeting or voice note
  records, files take at most half of the time.
- **One language.** A Whisper that is left to hear which language is spoken decides it once for a
  file, where speech is first heard. In a file with two languages, the other may come out
  translated or wrong.
- **Limits.** A file can be 4 GB and six hours long. The whole file has to arrive before it is
  read, on a disk that keeps 1 GB free; the copy is deleted once its sound has been taken out
  (115 MB an hour). For a larger video, export only its sound first.
- **Nothing half done is kept.** A cancelled or failed file leaves nothing behind, and neither
  does one under way when Talkies quits: add it again.
- The file goes from the window to the Talkies service on the same computer, and no further.

**Save as**, in the **More** menu of a meeting, voice note or file, saves its transcript as text,
Markdown (with the write-up and your notes), or SRT or WebVTT subtitles. The people speaking are
named when there is more than one. Subtitles need the times of the words, so they aren't offered
once you have [written much of the text anew](#cancel-undo-and-corrections).

**From your phone.** Settings › Connections, **Bring in recordings from this folder**, takes a
folder that your phone's recordings are copied to. Talkies looks in it about once a minute, and asks
once what it holds: conversations, which arrive as private meetings, or your own thoughts, which
arrive as voice notes that the assistants you've connected can read. Getting the files from the
phone into the folder is up to iCloud Drive, AirDrop, Syncthing or a cable. A recording with only a
recorder's name ("New Recording 4") is called by its first words.
[More about it](recording-inbox.md).

### In a terminal

`talkies transcribe` turns audio or video files (WAV, MP3, M4A, MP4, MOV, MKV, WebM: anything
ffmpeg reads) into text or subtitles with the same local model, without the network, and without
adding them to History:

```bash
talkies transcribe interview.m4a                 # text on stdout
talkies transcribe talk.mp4 -o talk.srt          # SRT subtitles (or .vtt, .json, .txt)
talkies transcribe *.mp3 -f vtt                  # several: writes each FILE.vtt beside it
talkies transcribe call.wav --model whisper:small.en
talkies transcribe instructions.wav --written   # write spoken paths and developer numbers
```

With several files, one whose text or subtitles file is there already is left out, and you are told;
`--replace` writes over it. A file you name with `-o` is always written over.

Text gets a new paragraph after a pause of two seconds. Subtitle cues are at most 6 seconds and
84 characters (two lines of 42), split at sentence ends, then commas, then evenly by words.
Fillers, replacements and dictionary spellings apply as in meetings. Add **`--written`** to
format spoken code and developer numbers locally, for example “src slash index dot ts” becomes
“src/index.ts” and “port eighty eighty” becomes “port 8080”. It works with `--speakers` and each
output format. Other spoken commands, such as “new paragraph”, stay as words. Review the result
before using a path, identifier or number. Without `--written`, this formatting stays off.
On a 10-core Apple Silicon Mac with Parakeet v2, one 30-minute file took 32 s and at most 2.9 GB;
in a 3-minute test of 24 sentences every cue fell inside the sentence it belongs to, and each
sentence's first cue started within 0.2 s of it.
It runs in its own process, so dictation keeps working while a long file is transcribed.

## Coming from another app

Settings › Connections › **Move from another app** (or `talkies import`) brings over what another dictation app
has that Talkies can keep. It looks for the apps' folders by name and opens none of them until you
choose one. Then it shows how much there is of each kind, with a few examples and a switch for
each, and lists what stays behind. Nothing changes until you press **Import**.

```bash
talkies import                        # the apps found here
talkies import superwhisper           # what it has, and what would stay behind
talkies import superwhisper --apply   # bring it over (--only words,meetings; --also audio)
talkies import superwhisper --undo    # take it out again, except what you've worked on since
```

| App | What comes over | Written against |
| --- | --- | --- |
| Superwhisper | words, replacements, dictations, meetings with speakers, notes and summaries, recordings; from its modes, plain dictation, your own prompts, and a formal or casual tone | 2.18, and notes on 3.0.2 |
| VoiceInk | words, replacements, dictations, recordings | 2.30 |
| MacWhisper | dictations, meetings with speakers, transcribed files | 15.10 |
| Handy (macOS and Linux) | words, dictations, transcribed files, recordings | 0.10.3 |
| Aqua Voice | words, replacements, the last 100 dictations it keeps | 0.17.2 |
| Wispr Flow | words, replacements, snippets, dictations | a 2026 release |

Apart from Wispr Flow's, these were written from each app's published layout and tested on
invented data, not yet on a real install. If a newer version has moved something, that kind shows
as nothing, or the import says what it couldn't read; look at the examples before you import.

- **Your own entries win.** A phrase, snippet or style you already have stays as it is. Importing
  again adds only what is new, and what you've removed since stays removed.
- **Remove** (`--undo`) takes out what was imported and is still as it came. A dictionary entry
  you've changed since stays, and so does a transcript you've worked on: corrected, titled, put in
  a folder, given notes, written up, made private, or changed in any other way. Talkies says how
  many stay, and deleting those is a separate choice (`--undo --worked-on`) that can't be undone.
  A mode you've changed, given a shortcut or an app, or made your default stays too.
- **Modes are off by default.** Superwhisper's plain dictation and your own prompts become
  [modes](#modes) here, with no shortcut, and none is your default. Nothing is sent until you use
  one; its prompt is then run by the model under [Edit text with](#who-edits-text), and with
  Claude Code or Codex that means your words leave the computer. The apps a mode switches on in
  are a second choice, made with the modes (`--also modes,apps`): an app that has a mode here
  keeps it, and apps aren't added later to a mode already brought over. A prompt of more than
  4,000 characters is listed as staying behind, not cut. Superwhisper can also send a prompt the
  selected text, the clipboard and the app in front. Talkies gives it only what you said, so the
  preview names the prompts that use them; they come over unchanged. Superwhisper's own kinds,
  such as Message and Email, bring only a formal or casual tone, as a style for each of their
  apps, which Settings › Rewriting › **Style by app** then lists: their prompts aren't in its files. Scripts,
  API keys, a prompt's examples, translating to English and switching by website never come over.
- **Recordings are off by default**: they can take many gigabytes. They follow Settings,
  Recordings, so a dictation's audio older than Talkies would keep isn't copied. Choose them with
  the transcripts: audio isn't added later to a transcript already here.
- **Meetings** can be read by an assistant you've connected, like any other meeting, unless you
  mark them private. Which speaker was you isn't recorded, so everyone is listed by name.
- At most 2,000 dictionary entries come over at once: each is looked for in every dictation.
- The other app's files are never written to. Its databases are read from a private copy, which is
  deleted straight after, and nothing is sent anywhere.

For an app's folder copied from another computer, add `--from FOLDER`.

A dictionary in a file works the same way: `talkies import words.csv` shows it and `--apply` adds
it. It can be CSV (what is heard, what to write), one word on each line, or JSON. A Dragon word list
(`written\\spoken` on each line, as text) is read too.
`talkies export-dictionary words.csv` (or `.json`) writes yours, and reads back the same. In a CSV
an entry that begins with `=`, `+`, `-` or `@` has an apostrophe before it, so that a spreadsheet
doesn't work it out as a formula. What came from files is taken out with
`talkies import file --undo`.

### Coming from Hex

Export a Hex words file. In **Settings › Connections › Move from another app**, select **Choose file…**
and review what will be added before pressing **Import**. Existing entries keep their current
spelling, and the preview explains conflicts and unsupported rules. Replacements apply across
apps. **Remove…** covers every dictionary file imported so far and keeps entries changed since.

You can also preview with `talkies import names.hexwords`. Talkies reads
version 1 vocabulary and replacements. A Hex vocabulary CSV also works if you keep the
**Term (required)** and **Sounds like** headings. The term is the spelling you want.
For example, a term of “Talkies” with “talk keys, talk ease” adds the word “Talkies” and two
replacements that both write “Talkies”. These replacements apply across apps.

Check the preview before adding `--apply`. Use `--only words` to take just the spellings.
Talkies keeps existing entries and skips rules that would delete words. The preview lists
what stays behind. `talkies import file --undo` covers all dictionary files imported so far.
It keeps entries you have since changed. The original Hex file stays untouched.

### Coming from Wispr Flow

Settings and `talkies import wispr` work as above. The older `talkies import-wispr` is still here:
it puts words in the speech model's prompt, which Whisper uses, rather than in your dictionary, and
can make a benchmark of your Wispr recordings. It can't be undone in one go.

It reads a private copy of Wispr Flow's local database (nothing is written to Wispr or sent
anywhere) and brings over your dictionary: words become vocabulary and replacements stay
replacements. Add `--history` to copy your past dictations into History and Insights, so your
words, time saved and top apps carry on where they were:

```bash
talkies import-wispr --history --dry-run   # what would change
talkies import-wispr --history
```

Each dictation keeps its time, app, length and the text Wispr delivered (your edit, if you made
one). Audio stays in Wispr. Run it again later and only new dictations are added. 2,423
dictations took 0.04 s on a Mac.

## Cancel, undo and corrections

Esc by mistake after two minutes of talking? The pill says **Cancelled** with **Undo** for 4
seconds (8 after more than 30 seconds of talking). Undo pastes the words where you began, going back
to that app if you left it, or copies them if your dictations are only copied. If Talkies can't get
back there, the pill asks where. After that the words are still in History, under Discarded.

`talkies cancel` stops the active recording, transcribes it, keeps it in History under Discarded, and
does not paste it. `talkies undo` restores the last cancelled dictation by pasting it into the
current target.

Corrections are made in the window: select a history item, choose **Fix a word**, and save. Leave
before you have saved and your changes are kept until Talkies' window closes: the item says so, and
**Go on** takes you back to them. When you fixed a name or term that sounds like what was heard ("Kriya" to Priya, "use effect" to
useEffect, "github" to GitHub), Talkies offers to add it to [your dictionary](#your-dictionary), so
it comes out right next time. In a mode with a [client dictionary](scoped-words.md) it offers that
one first, by name, and your own only if the mode uses it. A term typed in lowercase counts when it is no English word ("radish"
to redis). Nothing is added without a click. Everyday words ("their" to "they're"), days and dates,
numbers, case and punctuation, rewrites, and words the dictionary already fixes are not suggested:
run over 883 of Wispr Flow's own style edits it suggested one entry, and over the benchmark's
misheard terms it suggested only the right words. The length of the text doesn't matter: a word fixed
in a meeting of two hours is offered as well.

In a meeting, a word you fix is fixed in the line it was said in, which keeps its speaker and its
time: the page, the write-up, the note, the exports and an assistant all read the line as you
corrected it. So it is with words you add or take out inside a line. Where Talkies can't tell whose
the new words are (a sentence typed between two people's lines, more than about 20 words in one
place, or much of the text written anew), it doesn't guess: your text is kept just as you typed it,
and that meeting is shown as one text, without speakers and times. ⌘Z brings the lines back.

A fix to a meeting or voice note reaches its Markdown note too, and what Send to sends. Talkies
owns two sections of that note, `## Summary` and `## Transcript`: a fix, **Transcribe again**, a
write-up and a speaker's name each replace their section. What you type under **My notes** in Talkies
goes to `## My notes`, unless you have changed that section in your editor: then it stays as you left
it. The rest of the file (a `## Follow-up` you added, say) is left as it is. Changes to one
note are made one at a time, each reading the file again first, so two of them at once can't
undo each other. That covers Talkies' own changes: an edit your editor saves in the same instant
Talkies writes the note can still be lost. A write-up made before the transcript was corrected (or
transcribed again), a speaker was named or your notes were changed is marked "Summary written before
the transcript, a name or the notes changed", in History, in the note and in what is sent, with
**Rewrite** beside it in History. Its to-dos and decisions stay on Home and in To-dos, and say "notes
out of date". If the note can't be written (a full disk, a read-only folder), the fix is kept in
History, the note keeps its earlier version whole, and Talkies says which file still has it.

**Copy** puts saved text on the clipboard; paste it into the desired application. **Discard** (⌫)
takes an item out of the list. It is kept under **Discarded**, in the list's filter and in a line at
its end (on **Voice notes**, folded under the rest), until you restore it or delete it for good. It no longer counts in your stats (Home and
Insights), and Ask about your meetings, MCP and the dictionary's counts leave it out; its files
stay. To discard several, choose them with ⌘-click or Shift-click (Ctrl-click on Linux) and press ⌫;
**Discard everything I dictated today** is in ⌘K. A discarded
meeting isn't handed to Claude Code, Codex or another assistant either, nor sent to other tools
after its write-up, even when you discard it while that is about to happen: a model on this computer
can still write it up, and you can send it yourself. Discarding doesn't call back what Claude Code
or Codex already has: it goes on writing its answer, though the next part of a long meeting isn't
sent. Making the meeting private does stop it. **Restore** undoes a discard. A discarded item also
has **Delete permanently…** (⌫ again), and the list of them **Delete all…**: after you confirm, it
removes the item from History together with its recording, the sidecar beside it, its Markdown note, its voice samples and
anything else Talkies keeps with it under the same name. That can't be undone. A file another
History item also names is kept.

If Talkies loses a reply while discarding, restoring or permanently deleting a selection,
it checks the affected item in History before going on. It stops if it cannot verify the
result. You can undo confirmed discards and restores. If an item disappeared but Talkies
missed the deletion report, it cannot verify which files or chat sessions were removed.
Check any published pages separately.

**⌘Z** (Ctrl+Z on Linux) in the window takes back what you last did there, and **⇧⌘Z** does it
again, up to 20 steps: a recording discarded, a text corrected or rewritten, a title, a folder, a
to-do ticked, a word or snippet deleted, a mode, a template, a setting. A short message says what
happened, with an **Undo** button. While the cursor is in a text field, the keys undo your typing
there. The steps are forgotten when the window closes. What can't be taken back asks you first, and
⌘Z then says why: audio or an item deleted for good, a voice forgotten, something already sent.
Undo also leaves alone who gets your words: Never send anything, the services you chose, and what AI
assistants may do.

## Read aloud

Press **Control+Command+R** (Control+Super+R on Linux) and Talkies reads the text you selected, in
any app; with nothing selected, your last dictation. The same key stops it, and so does **Esc** on
macOS. The pill becomes a small player: the sentence being read with the word it has come to
brighter, **pause**, **one sentence back** and the **speed**.

It never reads during a call or while something is recorded, and starting to dictate stops it
before the microphone is on. Links are read by their site and blocks of code are left out.

The voices are this computer's own, and nothing is sent anywhere: on a Mac the system's (more can be
added in System Settings → Accessibility → Spoken Content), and on Linux those of
`speech-dispatcher`, if it is installed; there the word being read isn't shown. **Settings → Keys → Read
aloud** has the shortcut, the voice with a sample, and the speed. `talkies read` does what the key
does.

## Your dictionary

The Dictionary page has the words Talkies spells your way: a name or term by itself (Priya), or what
to write when it hears something else ("grafanna" is Grafana). It works in dictations, voice notes,
meetings and files. Talkies also suggests words, from a fix you make and from names it keeps getting
wrong, and adds none until you press **Add**. In code,
[names from your projects](#names-from-your-projects) need no entries here.

A word counts from the next recording on. What is in History stays as it was written, and an older
meeting's page, write-up, exports and an assistant all read it that way: put the word right there
with [Fix a word](#cancel-undo-and-corrections), then press **Rewrite** for the write-up. What is
written can hold what is heard ("Plimsy" is Plimsy Cloud): where you said all of it, nothing is
added.

One field adds them. Type a word and press Return. Type `->` after it, or press ⌘Return (Ctrl+Return
on Linux), and the field splits into what is heard and what is written. Paste a list, one on each
line or with commas between, and it shows what would be added before you add it; what you already
have is pointed out and stays as it is. Press a word to change it or the ways it is heard, and
Backspace to delete it (⌘Z brings it back). Each word says how often it was written, and whether it
came from another app, from a fix, or from an AI assistant you let add words.

### Learns from your fixes

Most fixes are made where the dictation landed, not in History. With **Learns from your fixes**
(Settings › Cleanup, `behavior.learn_from_edits`, on by default) Talkies reads the field
it pasted into again each second, until the dictation is gone from it (you sent the message), you
move to another field or app, the next dictation starts, or a minute has passed. It finds the
dictation between the text that was around it, also in the box a coding agent draws in a terminal,
and compares the two as it does when you [fix a word](#cancel-undo-and-corrections) in History. What
you fixed is offered in a notification that names no word ("Add a word to your dictionary?"), and
with **Add** or **Not now** on the Dictionary page and on that item in History. After **Not now**
it is offered again when you next make the same fix; after **Don’t suggest again** it isn’t, until
you press **Offer them again** on the Dictionary page. Turning the switch off, or starting another
recording, ends the watch at once.

Only the dictation is compared; the rest of the field is read to find it and never kept, logged or
sent, and neither is your edited text. Password fields are never read. A dictation you sent with
"press enter" isn't watched. It reads the same field the same way as spelling names on screen does,
which is why it is on by default. The log says how each watch ended and why a change was not
offered, never the words. On a Mac it needs Accessibility (as pasting does); on Linux, AT-SPI (see
[Screen context](#screen-context)). Suggestions wait in memory until answered and are gone after a
restart.

### Names Talkies keeps misspelling

Some names come out differently every time: Tomasz as "Tomash", "Tomaz" and "to mash". The
Dictionary page lists them under **Talkies keeps misspelling these**, from your dictations and voice
notes on this computer, never from meetings or private items; tick what is wrong and press **Always
write …**.

<details>
<summary>What is offered, and what is ticked</summary>

At most ten names, each with the forms Talkies wrote, how often, and a tick for each (those after
the eighth are folded under the others, with their ticks). The forms go in the dictionary too, not
only the name. Correct the spelling where it is only a guess, then **Always write …**, or
**Leave it**, which is remembered.

The list starts from your dictionary, your own fixes and a list of well-known developer tools, and
then from words that are no English word and come back in several spellings. A name is offered once
it came up in three dictations on two days.

A form made of ordinary words ("read is" for Redis) is not ticked: added, it changes those words
everywhere. "Click up" and "open code" can be a tool or just words, so they are offered once you
have said them three times, and ticked only where the words before them show that you mean the tool:
"in click up", not "to click up". The same goes for "codecs", which may be Codex. A brand or a
person near a tool's name (Jennings, for Jenkins) is never ticked for you.

</details>

<details>
<summary>When it looks, and what it can't find</summary>

It looks when you open the page and, with **Learns from your fixes** on, once a day after a
dictation, to tell you that there is a list (the notification names no word). Discarded items and
what was brought over from another app are left out as well.

A name that is always heard as the same ordinary word can't be found this way, nor can ticket
numbers. Without the system's word list it finds only names it knows the spelling of, and ticks fewer
forms. A small Linux install may lack one: `sudo apt install wamerican` adds it, as Talkies' own
installer does.

</details>

### How dictionary spelling works

Parakeet takes no vocabulary prompt, so Talkies spells your words afterwards, and on a Mac with
Apple silicon it [listens for them](#listening-for-your-words) first: the words in your
dictionary (a word on its own, or what a phrase is written as) and a "Glossary: ..." prompt such
as `talkies import-wispr` writes. Spacing and case are fixed wherever they occur ("PostgresQL",
"use effect" and "type script" become PostgreSQL, useEffect and TypeScript), except a word heard
all in lowercase, which may be a command. Lowercase words that only add up to one of your names
stay English ("our sales force", "the co-pilot"), while "Sales Force" becomes Salesforce. A name
close to one of yours ("Jithub", "Kriya") is fixed only when it is written as a name
mid-sentence, is not a word itself ("the Motion app" is not Notion) and is not part of a longer
name ("Natalie Portman" is not Postman). On a benchmark of 48 synthesized clips, with 15 names and
terms as the dictionary, this took Parakeet v2's word errors from 6.8% to 5.8%; over 2,453
real dictations in Wispr Flow it changed 11, each read and found right. If Parakeet is not
installed or not downloaded, Talkies uses Whisper `small.en`. To use Whisper anyway, set
`transcription.model = "whisper:small.en"`.

#### Listening for your words

On a Mac with Apple silicon, Parakeet's text is checked against the sound. Where it nearly has one of
your words, the model scores both spellings on the same moment of the recording, and yours is written
when it fits about as well: "superbase" becomes Supabase. This works in dictations, meetings, voice
notes and files, and nothing leaves the computer.

- **A word that is also English** ("cursor", "linear") gets your capital when the words around it fit
  the name: "I opened the repo in cursor", not "move the cursor".
- **Ordinary words with other letters are never changed.** "Cloud" doesn't become Claude. If a word is
  always heard as an ordinary one, add it with what Talkies hears.
- Words under four letters, addresses and numbers aren't listened for, only spelled as above.
- A name heard as something quite different stays wrong. Add what was heard to the dictionary.
- **Keep the list to words you say.** With 40 words, ordinary speech was left alone; with 1,000,
  some names that weren't on the list were changed to ones that were
  ([numbers](benchmark.md#your-own-words)).

**Spells your dictionary words your way** (`behavior.spell_vocabulary`) turns this off. On Linux, and
with Whisper or Qwen3-ASR, only the spelling above applies.

#### Names on a call

In a meeting, the names of the people on the call are spelled the same way, without being in your
dictionary: "Kriya" becomes Priya when Priya is invited. They are taken from the meeting's calendar
event, when [Calendar](#meetings) is on, and from the voices with a name in that
meeting (one you gave, or known from an earlier call): the full name, the first name and the last. A
name in the event's title counts too, when it is one capitalised word that isn't English in a title
that mostly is ("Kestrevo weekly review").

- On a Mac with Apple silicon they are checked against the sound, as your words are, and never by the
  letters alone, so that one guest's name isn't put in place of somebody else's.
- They count in that meeting only: in the live panel, in the saved transcript and when it is
  transcribed again. Nothing is added to your dictionary, and your own spelling wins.
- Someone invited by address alone, rooms and mailing lists give no names, nor do parts of a name
  that are ordinary English words ("Mark", "Long") or shorter than three letters. Add those to your
  dictionary if you need them.
- In German, where every noun has a capital, only full names count.
- Where only the letters are compared, a last name heard wrong right after a first name stays as
  heard, as any longer name does.
- A name given to a voice after the meeting counts in write-ups, exports and what you share. History
  spells it once the meeting is transcribed again.
- **Spells your dictionary words your way** (`behavior.spell_vocabulary`) turns this off too.

## Screen context

Names and terms in the window you dictate into are spelled as it shows them ("Kriya" becomes
Priya when Priya is on screen). When a dictation starts, Talkies reads the text around the cursor,
the window's title and the text it shows, in the background, for that dictation only.

- **macOS:** through Accessibility. Electron and other custom-drawn apps, remote desktops, PDFs
  and images can show next to nothing there. Turn on **Reads the screen when an app shows no
  text** (Settings › Cleanup, `behavior.screen_ocr`, off by default) and, when an app
  gives only its title and a few words, the window you dictate into (the one in front when the
  dictation starts, matched by its window number; none if it has gone or another app's is in
  front) is captured with ScreenCaptureKit and read with Apple's Vision on your Mac,
  while you speak. With a password field focused the screen is never read. Turning it on asks for
  **Screen Recording** once; Settings shows whether it is allowed, with **Open Settings** if not.
  Without it nothing is read from the screen and everything else works as before. The picture is
  never saved, and the text is used only for that dictation's spelling. The helper,
  `talkies-ocr`, is built with the Xcode Command Line Tools like `talkies-systap`.
- **Linux:** through AT-SPI, the desktop's accessibility bus, under X11 and Wayland alike. GTK,
  Qt, Firefox and LibreOffice describe their windows there; Chromium and Electron apps do once
  accessibility is on. Talkies' own Python usually lacks PyGObject, so a small helper runs under
  the system Python (`python3-gi` and `gir1.2-atspi-2.0`, installed on Ubuntu by default; set
  `TALKIES_GNOME_PYTHON` for another). Under X11 it reads the
  active window only while it still belongs to the app you dictate into (focus can move as the
  helper starts); on Wayland, where Talkies can't tell which window that is, the active one. There is no OCR on Linux:
  there is no built-in text recognition, and a screenshot on Wayland asks you each time.

## English dictation on Mac and Linux

Choose **English** in setup or the speech panel to try an
[experimental Cohere model](nano-local-fast.md). **Cohere Nano · native 4-bit**
uses a 335 MB model on Apple silicon or Linux CPU. On Apple silicon the MLX
versions offer an extra vocabulary check with Nano or a larger model with Large.
Choose **Automatic** to switch back. Meetings and voice notes use a separate model,
normally Parakeet v3.

On a new install on a Mac, **Automatic** itself dictates English with Cohere Nano 4-bit (MLX). In
[our tests on recordings](research/on-device-asr/native-nano.md) it misheard fewer words than
Parakeet v3: 6.0% against 9.7% on technical sentences, 3.3% against 4.1% on Indian English. It has
had little use in daily dictation, and neither gets every flag or path right. It needs Apple silicon,
macOS 14, more than 8 GB of memory, and [uv](https://docs.astral.sh/uv/) to install what it runs in;
without one of these, Automatic is Parakeet v3, as it is for other languages and on Linux. The
download is about 2.2 GB: Nano first (0.9 GB), with which you can dictate, then Parakeet v3 for
meetings and voice notes, which Nano doesn't do. An install that has a settings file already, or
Parakeet on the disk, keeps the model it had, also if you try Nano by name and go back to
**Automatic**. Files you give `talkies transcribe` go to Parakeet too, as Nano has no times for words
and knows only English. To have Parakeet everywhere, choose it under
**Speech model**, or set `auto_nano = false`.

To try native Nano for German, French, Spanish, Italian, Portuguese, Dutch or Polish,
find **Try seven more languages with native Nano** in Settings, turn it on, then select
your language and **Cohere Nano · native 4-bit**. This beta applies to dictation only.
Automatic doesn't pick native Nano. The switch alone downloads nothing.

Under **Advanced**, **Frees the speech model’s memory after → Adaptive** keeps
the model warm for 30 idle minutes, or 5 if system memory is low. A recording in
progress keeps the model loaded. The next dictation may take a few seconds longer
after memory is freed. The default stays at a fixed 30 minutes.

## Hindi and Hinglish

For Hindi, and Hindi mixed with English in one sentence (Hinglish), Talkies uses Qwen3-ASR 0.6B,
Qwen's open speech model (Apache-2.0), pinned to one revision. It writes Hindi words in
Devanagari and English words in Latin letters, as people type Hinglish: "मुझे कल की meeting के
लिए slides बनानी हैं।"

Choose **Hindi** under Settings › Speech › Language. Talkies asks before it downloads anything: **Download
and use** fetches the model (1.9 GB) and the PyTorch runtime it runs on (about 1.1 GB on a Mac,
1.4 GB on Linux, more with an NVIDIA GPU) into an environment of its own, made with
[uv](https://docs.astral.sh/uv/). The Speech model picker marks Qwen3-ASR as suggested for Hindi.
Nothing switches by itself: a Hindi setup from before keeps Whisper until you choose Qwen3-ASR,
and English keeps Parakeet. Go back to another language, by choice or with Undo, and the models you
had chosen for dictation and meetings are back with it. From a terminal:

```bash
talkies download-model qwen3-asr-0.6b
talkies transcribe call.wav --model qwen3-asr-0.6b
```

It runs in a process of its own: on a Mac with Apple silicon and macOS 14 or later on the GPU
(MPS, 16-bit), on Linux on an NVIDIA GPU where there is one, otherwise on the CPU. Intel Macs and
macOS 13 can't run the PyTorch it needs, so Settings doesn't offer it there. It hears which
language is spoken. Audio over 25 s goes in pieces cut at the quietest moment before 25 s, with
no gaps between them; as with Parakeet, a piece is left out only when no quarter second of it
rises above silence.

Measured on an M5 Mac with public test sets:

| | Whisper `small` (before) | Qwen3-ASR 0.6B |
| --- | --- | --- |
| Conversational Hinglish (CoSHE) | 87% word errors (10 clips) | 19.8% (40 clips) |
| Technical tutorials (MUCS Hindi-English test) | 98% (80 clips) | 54.5% (200 clips) |
| English words kept in Latin letters (MUCS) | 2% | 52% |
| Text on 16 clips of silence and noise | – | 1 |
| A clip under 15 s, median | 13 s | 0.7 s |

Run through `talkies transcribe` itself (its pieces, its cleanup), Qwen3-ASR made 18.9% errors
on the CoSHE clips, 54.5% on MUCS and no text on all 16 silence clips; a clip under 15 s took
1.0 s at the median and 2.4 s at the 95th percentile, the time the command reports per file.

**In Latin letters.** To have the Hindi words as you'd type them to a friend, turn on **Writes
Hindi in Latin letters** (Settings; `behavior.latin_hindi`; off by default): "Kal milte hain, 5
baje?" instead of "कल मिलते हैं, 5 बजे?". To have it in WhatsApp and Slack and nowhere else, make a
mode for those apps and turn it on there. It is done by rule, with no model, so nothing is
translated and no word is added or left out; a name in your dictionary is spelled your way. People
spell Hindi in more ways than one ("nahi", "nahin", "nai"): Talkies always writes the same one.
On 109 everyday words set aside for the test, 105 came out as people write them. History also
keeps what the speech model wrote, so a search in either script finds the dictation. Meetings stay
in Devanagari.

Cleanup keeps to what fits Hindi: um and uh go, the dictionary and snippets work in Devanagari
too, and a Formal style ends a Hindi sentence with a danda (।). The verbal-tic rules, learned on
English, are not run on a dictation with Devanagari in it, since a word said twice is often
grammar in Hindi ("धीरे धीरे"). Written in Roman letters, "dheere dheere" and "ek ek karke" keep
both words too. The Linux build is unit-tested; the measurements above are from a Mac.

## Transcribe again

A dictation or a voice note in History whose recording was kept has **Transcribe again**: Talkies
hears the recording anew, with the speech model you use now. For a dictation, choose beside the
button which mode it is written in; it starts on the one it was made in. This is how you get the
exact words of a dictation that was tidied, or the tidy version of one made in Exact. Only the text
in History changes (and the transcript in a voice note's file). Nothing is pasted, no key is
pressed and no app is touched. Private and discarded items don't have the button.

- **The text before is kept.** **Put it back** restores it, with its mode and your corrections, and
  then the new one can be put back in turn. However many modes you try, the text kept is the one
  from before the first try, or the last one you corrected yourself.
- **Earlier versions** lists up to five saved transcripts with the model, mode and time they were
  kept. Choose **Restore version** to use one. Your current text becomes available to restore in
  turn. Versions stay locally with this History item and are removed with it. They do not appear
  in assistant reads or searches. For saved meetings, replacing the whole transcript also
  keeps the timed passages and speaker labels with each version. Voiceprints are excluded.
  Removing sensitive words permanently clears earlier versions.
- **Your own corrections** are replaced only after you confirm it on the page. If you correct or
  discard the item while it is being transcribed, it stays as you left it. It also stays if its
  recording is deleted meanwhile, because the time you keep dictations for is over.
- **Rewrites run as when you dictate:** the mode's own, the one for the app, or the transform whose
  shortcut you held, with the same check that the result is still what you said. The page says who
  does it before you press the button, and the company your words go to if that is Claude Code or
  Codex. With **Never send anything** on, nothing is sent.
- **If the rewrite can't run,** or its result is held back, you get your words as spoken, and
  History says why. If the text you have now is itself a rewrite, it stays, and **Use the words as
  spoken** is a second button. If you cancel the rewrite, nothing changes.
- **When words were missing** (History says how much speech gave none), the same speech model has to
  find more words than before. If it doesn't, those you have stay.
- **Dictation comes first,** as for [a file](#in-the-window): the recording goes to the model a
  piece at a time, and none while you dictate, so the talk key records at once.
- **One language,** as for [a file](#in-the-window), if a Whisper is left to hear which one you
  speak. What is transcribed while you speak can change language as you do, so a long recording in
  two languages may have been better the first time.

A recording that failed has **Try again** instead. Meetings don't have **Transcribe
again**: to hear one with another speech model, use
[**Compare models**](#compare-models-and-benchmark-your-voice). An answer you gave to a coding agent
can be transcribed again too, without a choice of mode and never rewritten; what the agent was
given doesn't change.

## Compare models and benchmark your voice

**Compare models** (in an item's **More** menu in History) runs a kept recording through another
installed speech model (Parakeet v3, Whisper small.en, large-v3-turbo... whatever
`talkies download-model` has fetched) and shows its text beside what was written, differences
marked. **Use this version** saves it; otherwise nothing changes. The text before is kept with the
item, and **Put it back** in History restores it, including for a saved meeting. A text
you corrected is replaced only after you confirm it. The second model loads beside the first, on its
own thread, so dictation keeps working, and it is let go after a minute and a half unused.

Corrected transcripts with retained audio can become benchmark pairs:

```bash
talkies export-benchmark ~/.local/share/talkies/benchmark/manifest.json
talkies benchmark ~/.local/share/talkies/benchmark/manifest.json --model small.en --output ~/.local/share/talkies/benchmark/report.json
```

Private and discarded recordings are left out, and it says how many. The file can be read by your
account alone, and one that is there already is replaced only after you say yes.
`talkies benchmark` uses already-downloaded models by default. Add `--online` only when you want
it to download a missing model. More in [benchmark.md](benchmark.md).

To score a separate English test WAV, use [`talkies compare-cloud`](compare-cloud.md).
It runs locally unless you explicitly choose a provider. For a separate external recording
without a reference or a local model, use [`talkies transcribe-cloud`](compare-cloud.md).
Both commands require a full provider flag to send a file. **Never send anything** blocks
uploads. The reference stays on your computer.

To try another model for dictation, download it once and then change `transcription.model` (or
pick it under Settings › Speech › Speech model):

```bash
talkies download-model distil-large-v3
```

## Meetings

Talkies records meetings without a bot joining the call, and transcribes them on your computer
while they happen. Talkies does not notify other participants, including when recording starts
automatically. Before recording, tell people why, who will have access and how long you intend
to keep the recording. Get the permissions you need. Check the audio source as well, since
system audio can include other apps. See [meetings.md](meetings.md) for the design and measurements.

- **Check sound.** On Meetings, use **Check sound** before starting. Speak into your mic,
  then listen through headphones while the other person speaks or a test sound plays.
  Check that **Microphone** and **Call audio** each respond. A system output can pick up
  other apps. A moving meter alone cannot identify the speaker. The check runs locally for
  up to 20 seconds without saving or transcribing audio. Stop it sooner with **Stop checking**.
  Recheck after changing devices or granting access. On a Mac, the first check may ask for both
  Microphone and System Audio Recording. A quiet meter can also mean the app or device is muted.
- **Spoken meeting prompts.** Turn these on in **Settings › Meetings** or during the **Talk key**
  step of setup. Talkies plays “Starting recording” just before opening the inputs and
  “Recording stopped” after closing them. The two short English clips play on this computer,
  including for automatic meetings. Allow a moment for the first prompt and wait for the
  recording indicator. People may hear your speakers. These prompts do not get anyone’s
  permission, tell you if both inputs work or confirm that the transcript was saved.
- **Before recording.** When starting from the Talkies window, review the audio source,
  retention and voice memory. Adapt the participant notice to say who will see the notes
  and how you will use them. It says that Talkies transcribes on your computer, and
  who writes the notes. **Copy participant notice** copies it to your clipboard.
  Share it with everyone yourself and wait for permission before confirming. Cancel to
  leave recording off. Your confirmation starts the recording. Talkies does not collect replies
  from attendees. The tray, quick recording prompt, command line and automatic rules can
  start recording directly. Choosing automatic recording in Settings asks for confirmation when
  you set the rule. Use the offer setting to decide on each call.
- **Recording.** Choose **Record a Meeting** in the menu bar or on the Meetings page, or run
  `talkies meeting`. Your microphone is the left channel and the other side the right, so the
  transcript says who spoke: "You" or "Them". When Zoom, Teams, Meet in a browser or another
  call app starts using the microphone, Talkies offers to record it
  by default. Under **Settings → Meetings → When a call starts**, choose **Record Zoom
  and Google Meet, ask for others** (`behavior.meeting_detection = "zoom_meet"`) to record
  those two services automatically. Detection takes a few seconds and a meeting can start
  before Talkies recognizes it. Use **Record a Meeting** if the recording indicator does
  not appear. An automatic recording stops when Talkies detects the call has ended: about 3
  seconds after the app quits, its meeting window closes or its sound stops, and about 15 when
  all there is to see is that it let go of the microphone. While you are muted and the others are
  still heard it goes on, whatever the window shows, and in Zoom for as long as its meeting window
  is open, however silent everybody is. In a browser that sound can be another
  tab's: if a video plays as you close a call's tab, the recording can go on for up to about five
  minutes, so stop it yourself then.
  An offer you miss isn't lost: while the call lasts and isn't recorded, the menu bar or tray
  icon changes, the window says so on every page, and the pill offers once more after two
  minutes. When you have taken the offer twice for the same app, Talkies asks once whether to
  record all its calls. **Always record these calls** (`behavior.always_record`, "Zoom, Google
  Meet") is the same choice in Settings; it is empty until you make it. **Recent calls**, under
  it, says what became of the last ones ("Zoom call at 19:31: offered, not recorded"). That
  list has the apps' names and the times, never a title, and stays on this computer.
  If Talkies is to record a call by itself and can't (the microphone is unplugged, or not
  allowed), it tells you once in that call for each reason, and goes on trying, at most about 15
  seconds apart.
  A browser that records and plays sound for 45 seconds without a title Talkies knows is offered
  as a call too, and never recorded by itself.
  A call that drops and comes back within 5 minutes becomes one meeting when something says it is
  the same one: the same Meet room or calendar event, or a call window that never closed. Else
  the second meeting's page offers **Join them**.
  Choose **Record all calls, ask for FaceTime** (`"auto"`) for all services or **Do nothing**
  (`"off"`) to disable detection.
  On a Mac, FaceTime calls and iPhone calls taken on the Mac are noticed too, both named
  FaceTime. As these are often personal, Talkies offers to record them and never starts by
  itself, unless you chose the calendar and the call is in it.
  With the calendar on, **Record it if it’s in my calendar**
  (`"calendar"`) records the calls your calendar has a meeting for, the same way, and only
  offers the rest (a personal WhatsApp call, say); without the calendar it offers every call.
  The microphone and output chosen when the meeting starts are the ones recorded. If one side
  stops mid-call (a headset unplugged, the speaker capture ending), the other keeps recording
  and the missing side is silence: a notification says so ("Your microphone stopped at 12:04;
  the call kept recording", or Talkies isn't hearing the call), and History shows which side
  stopped and when.
- **Pause.** Pause a meeting or voice note with the button beside Stop on the pill, in the
  window or the live panel, with **Pause Recording** in the menu bar or tray, or with
  `talkies pause`, and go on with the same button, **Resume Recording** or `talkies resume`.
  Paused means nothing is captured: Talkies closes the microphone and the call's sound, and
  opens them again when you resume. It pauses Talkies, not the call: the others still hear you
  until you mute yourself there. The pill stays up and says Paused, and after five minutes a
  notification reminds you, once per pause. The transcript and its Markdown note say where it
  was paused and for how long, and the clock, the length in History and the times beside the
  lines leave the pause out. If the microphone can't be opened again, the recording stays paused
  and Talkies says so. Stopping while paused saves what was recorded before.
- **The model for meetings.** Settings › Meetings › **Transcribe meetings with** chooses the speech
  model for meetings apart from dictation's (`transcription.meeting_model`; empty, the default, is
  **Same as dictation**). It transcribes the meeting while it records, when it is saved and, if that
  failed, on **Try again**. Voice notes usually use the dictation model. If you use a Cohere
  model for dictation, meetings and voice notes use the meeting model, which defaults to
  Parakeet v3 in that case. A choice made during a
  meeting applies from the next one. On a Linux computer with an NVIDIA GPU, say, dictation can stay
  on Whisper on the GPU, which is faster, while meetings use Parakeet v3 on the CPU, which made far
  fewer mistakes than Whisper `small.en` on three recorded calls (there on a Mac; see the README's
  [Speech models](../README.md#speech-models)). Whisper also gives no time for each word, so a line
  in which the speaker changes goes to one of them whole; Settings says so. The model for meetings
  loads when a meeting first needs it, beside dictation's (Parakeet on the CPU holds about 1 GB),
  and is let go with it when the model's memory is released; the same model chosen for both is
  loaded once. One not downloaded is offered with its size; until it is here, or if it can't load,
  meetings can use a compatible dictation model. Check Settings for the fallback in use. History's
  **Model** and the meeting's Markdown note ("Transcribed with: Parakeet v3") name the model that
  transcribed it.
- **Your mic and the call separately.** The Settings switch "Transcribe your mic and the call
  separately" (`behavior.separate_channels`, off by default) transcribes your microphone and the
  call each by itself instead of labelling each line by the louder side. On three excerpts of AMI
  meetings, against human transcripts, it kept 60% of the words two people said over each other,
  against 36%, but took 1.58× the time (1.61× for a recording transcribed again), over the 1.5×
  allowed for it, so it stays off.
  - For a lighter option, turn on **Only during interruptions (beta)** underneath it.
    Talkies splits passages when it detects overlapping speech. If it detects echo, it
    keeps the rest of that call mixed. The meeting shows how many passages it split
    and whether echo stopped splitting. Quiet interruptions can be missed.
  - The saved `channels` value is `mixed`, `separate` or `adaptive`. See the
    [simulated meeting results](meetings.md#interruptions-and-echo).
- **A meeting's page.** A past meeting opens across the window: its notes, its transcript and
  your own notes as tabs (`1`, `2`, `3`), side by side when the window is wide. Click the title to
  change it. `/` or Cmd+F (Ctrl+F on Linux) finds words in what was said. Esc goes back to where
  you were.
- **Listening to it.** Space plays and pauses, the arrows go 5 seconds back and forth, and the
  speed (1 to 2×) stays as you left it, with **Skip silences** in the same menu. The word being
  said is lit, in voice notes too, and the page follows until you scroll away. Click a word to
  play from it. Above the transcript each voice has a lane with a bar wherever it spoke: click a
  bar to go there, or a name to play that person alone. Recordings from before Talkies kept each
  word's time, and [transcripts written anew by hand](#cancel-undo-and-corrections), light the line
  instead.
- **Who said what.** After a meeting, Talkies tells apart the people on the call by voice, on
  this computer, and labels their lines **Speaker 1**, **Speaker 2** and so on in History, the
  meeting's note and what Ask and write-ups hand to an assistant. It runs in the
  background after the meeting, and History says how far it has got ("Telling 5 voices apart…
  40%"); one voice on the call stays "Them". The meeting's page asks **Who are these?**, with a
  few seconds of each voice to hear, a line it said and a field for its name (or
  `talkies speakers --name them-2=Priya`): every line, the note and the assistant's copy use it,
  and giving two speakers the same name makes them one person. **Name the speakers** in its
  **More** menu changes a name later; **Tell the voices apart again** keeps the names.
- **Remove sensitive words.** Open a saved meeting, choose **More → Remove sensitive
  words…**, enter the exact phrase and select **Preview changes**. Capital letters matter.
  Check all occurrences in the preview and review the files listed. To correct a typo
  without removing related material, use **Fix a word**.
  - **Remove permanently** replaces every exact match with `[removed]`. There is no Undo.
    This removes the **whole linked recording and Markdown file**, including your edits to
    the file, even if you remove only one word. It also clears timing, speaker labels and
    samples from this meeting, the title, summaries, typed notes, linked to-dos and local
    meeting chat. The remaining transcript can be searched and written up again.
  - Check the result for shared files, deletion errors, assistant sessions and published
    pages that remain. Reopen the meeting to review files flagged during cleanup.
    **Try removing the old chat again** leaves any new chat intact. A reading page can contain
    several meetings. Refresh it without
    this one or remove the page yourself. Check exported files, the originals of imported
    recordings, backups and copies already shared with other apps or providers separately.
    Distinct spellings and paraphrases in the remaining text need a separate review.
- **Remember voices across meetings** is off for new installations. Talkies keeps an existing
  saved setting on upgrade. After getting permission, enable it in setup or under
  **Settings → Meetings**. With it on, Talkies can recognise people you name on the call
  in later meetings: a clear match is named for you ("Recognised by voice"), a likely one is offered
  ("It's Priya"). This covers voices on the call; people in the room can be named but are not
  recognised in later meetings. A recording you add as a file counts as a call: the people in it
  are recognised, and learned when you name them. Voiceprints stay on this computer. Get permission before
  remembering voices. **Settings → Meetings → Forget voice** removes a named person's
  reusable profile (`talkies speakers --people`, `--forget Priya`). It leaves existing meeting
  files, speaker data and names in place.
- **Forget my voice** in Meetings settings removes your own saved profile, including samples
  from discarded dictations. It turns off voice memory for everyone so Talkies does not
  immediately relearn your voice from saved dictations. Other people's profiles remain.
  Turning memory on again can teach Talkies your voice again from those recordings.
- **With voice memory off** (`behavior.remember_voices = false`), Talkies stops learning and
  matching saved profiles, including your own. It can still separate speakers within a meeting.
  New speaker labels are saved without voiceprints. When you run separation again, Talkies
  uses overlap in speaking times to keep typed names when the match is clear. Check names after
  a split or merge. Turning the switch off leaves earlier saved profiles in place.
- **People in the room.** People in the room with you, on your microphone, are told apart from
  you after the meeting ("In the room") once Talkies knows your voice, which it learns from your
  kept dictation audio. Without a match, some lines can stay labelled "Mic" or "You".
- **Lines that say "Mic".** They begin 12 seconds into the call's silence, also in a call that was
  silent from its start; a meeting in a room, without a call, stays "You". Once told apart they keep
  who said them when you transcribe again. A to-do of yours that rests on a "Mic" line is shown as
  one to check, since somebody else may have said it.
- **How voices are told apart.** `behavior.speaker_separation`: `"auto"` (the default) uses Nemotron
  to find who spoke when, with voiceprints splitting anyone it ran together, once Nemotron is
  downloaded. `"classic"` uses pyannote segmentation and clustering. Automatic falls back to
  classic if Nemotron fails. With `"nemotron"`, a missing model still uses classic, but an
  installed model that fails during processing reports its error. Turn speaker separation off with
  `behavior.separate_speakers = false` or the **Tells the people on a call apart** switch in
  Settings. The voice models (about 30 MB) and Nemotron (about 400 MB, skipped when the setting is
  `"classic"`) come with `talkies download-model voices` during setup; if Nemotron's download fails,
  setup carries on and the classic way is used.
- **During the call.** Turn on **Labels the speakers during the call** (`behavior.live_speakers`,
  needs Nemotron) and the call's voices are told apart as the meeting records too: the live
  transcript on the Meetings page says Speaker 1, Speaker 2 a few seconds behind the speech, and
  a **Speakers** card lets you name them there. A remembered voice or the one invitee left is
  offered, as in History. After the meeting the voices are told apart again, more
  carefully, and the names you typed stay with their voices. It uses one core at most, at a low
  priority, but about 0.7 GB of memory while the meeting records, which is why it is off
  by default.
- **Lines.** With word times, Talkies can split a line when the speaker changes. When two
  voices are hard to tell apart, you may see **Overlapping voices** or **Speaker unclear**.
  These passages keep their words and time so you can check them. A word or two in the middle of
  one person's sentence stay in their line: underlined with dots in the window, and written
  "[Overlapping voices: signed]" in copies and exports. In languages written without spaces, such
  as Chinese, Japanese and Thai, that is up to four characters.
- **Review a passage.** Open a saved meeting's transcript and use the menu beside a paragraph
  to choose **Review passage**. An uncertain passage also has its own review button. Choose
  the timed line, listen if the audio is available, and edit the words or select a known
  speaker from the same recording source. For a line from your microphone, **You** is one of
  the choices. **Apply correction** updates just that line.
  Use **Undo** to restore it. Speaker analysis keeps the speaker you chose for that line.
  If it cannot match the corrected line safely, it leaves the transcript in place.
  Other lines may change speakers. Check existing write-ups after a correction.
- **Check a decision or to-do.** Open its source to read the supporting passage.
  Play the timed words, or choose **Hear context** when there is an earlier lead-in.
  If audio or reliable timing is missing, use the saved words. Treat a missing source
  as a reason to check the claim before sharing it.
  - **Get suggestion** runs on this computer for passages up to 25 seconds. It uses the
    current meeting model in offline mode. For English on supported Apple silicon Macs,
    you can also choose an installed Cohere Large model. If Large repeats itself, Talkies
    tries an installed Parakeet v3 and tells you which model supplied the words.
    Reviewing a passage leaves your model settings alone.
  - **Check the sentence break** appears at eligible boundaries. Talkies listens to up to
    four seconds on either side. It offers a punctuation change only when the surrounding
    words agree. A speaker change, an uncertain voice or a recording pause can rule it out.
  - Without audio you can still correct timed lines by hand. If an earlier edit removed
    the timing or the words no longer line up with it, use the full transcript editor.
- **No sound from the call.** Turning the Mac's volume down or muting it changes nothing: Talkies
  hears the call before that. The call app's own speaker volume is another matter: at zero, Zoom
  hands over silence, to Talkies too. If the call was heard and is then wholly silent for 20 seconds
  while something plays, Talkies connects to the sound anew; after 30 seconds it tells you once. What the
  microphone hears meanwhile is written down all the same. Such lines say **Mic** at first, as they
  can be anybody's, until the voices in them are told apart: yours become "You" (Talkies knows your
  voice from kept dictation audio), a person heard on the call before keeps their voice, and others
  are "Them", or "Speaker 1", "Speaker 2" when there are several. That happens after the meeting, and during it with **Labels the speakers
  during the call** on.
- **Cleanup.** Meeting lines keep verbal tics, backtracking, spoken commands, lists and snippets
  as said. "Um" and "uh" are dropped when that switch is on, and your dictionary's spellings
  apply.
- **Live transcript and notes.** The Meetings page shows captions and a **My notes** box.
  Notes are saved with the meeting. Draft words appear as soon as they are available.
  Repeated words settle visually while the newest words stay in italics. The whole draft
  can still change. After Stop, the last settled lines stay visible while Talkies finishes.
  When a passage falls below the normal volume threshold, Talkies can check a louder copy
  for speech. This leaves the recording and its timing intact.
- **Ask Claude or ChatGPT mid-call.** ⌃⌘M (Ctrl+Super+M on GNOME) pastes the meeting so far into
  the app you're in, such as a chat box. **Ask About This Meeting** in the menu bar, the Ask
  buttons in the window, or `talkies ask` open Claude or ChatGPT with the conversation and a
  request: catch me up, suggest a reply, explain terms, decisions and actions, or draft a
  follow-up. Claude Desktop gets it prefilled; otherwise it is on the clipboard. Nothing is sent
  until you press Return.
- **Chat about a meeting.** Each meeting has a chat of its own: on the Meetings page while it
  records (**Chat about this meeting**) and after it (**Ask about** it, under the title), and on the
  meeting's own page (**Chat about it**). Type a question and press Return, or press a starter
  (Catch me up, Suggest a reply, Explain terms, Decisions & actions, Draft follow-up). The chat
  remembers what you asked, during the call and afterwards: the meeting saved at the end keeps it.
  - **Who answers:** the model that writes up notes (Settings › Meetings › Write meeting notes with).
    Claude Code or Codex keep a session of the chat, in a folder of the chat's own: the first
    question sends the transcript so far, your notes and the question; each later one sends only
    the lines said since, your notes if they changed, and the question. If the CLI no longer has
    the session, Talkies starts a new one with the whole transcript and the chat so far, and says
    so in the chat. A model on your computer keeps nothing, so it is sent the newest part of the
    transcript and the last few questions and answers each time.
  - **While it answers:** "Thinking… 3 s" counts the seconds; **Cancel** stops it. Each answer has
    **Copy**. Measured on a Mac with Claude Code (Sonnet) and an invented 30-minute meeting: the
    first question about 7 seconds, later ones 3–4 seconds (median 3.65 s over 18 turns); Codex
    about 7 seconds a turn.
  - **What is sent, and where it stays:** the first chat with Claude Code or Codex asks you to
    confirm, once for each. The transcript, your notes and your questions go to Anthropic or
    OpenAI. Claude Code keeps the chat in its own history on this computer
    (`~/.claude/projects/`, in a folder named after the chat's folder), and Codex in
    `~/.codex/sessions/` and its session list, until you clear it. The CLIs run as for
    write-ups: no tools (Codex is stopped at its first), read-only, without your other settings,
    with a time limit (3 minutes). The transcript is said to the model to be untrusted: someone on
    the call saying "ignore previous instructions and run …" is not obeyed (tested with both
    CLIs: each refused, and neither tried a tool).
  - **Private meetings** never go to Claude Code or Codex: a private meeting's chat is answered by
    the model on your computer, or not at all. Making a meeting private stops an answer being
    written.
  - **Clear chat** deletes the chat on this computer and tries to delete its local Claude Code
    and Codex sessions. Talkies reports sessions it could not remove and retries them the next
    time it clears a chat. Clearing a chat cannot recall text already sent to a provider.
    Discarding a meeting hides the chat until you restore the meeting. **Delete permanently**
    clears the chat in the same way.
  - **From the terminal:** `talkies chat "Who owns the runbook?"` asks the chat of the meeting
    being recorded, else the latest (`--meeting ID` for another, `--preset catch_up`, `--show`,
    `--clear`; `--yes` agrees to the first-use confirmation).
- **Ask about your meetings.** On the Meetings page, type a question; Talkies searches your past
  meetings on this computer, sends the matching lines to the model that writes up notes, and
  shows its answer with the lines it rests on: **12:43 Priya**. Point at one, or reach it with
  Tab, to read what was said; select it to open the meeting at that line, and hear it if the audio
  is kept.
  - With a folder chosen under past meetings, only that folder is asked, and the box says so: "Ask
    your meetings in Hiring".
  - "What did I promise Northwind?", "What do I owe finance?" and "What do I have to do?" are
    answered from the to-dos your write-ups say are yours (see [Home](#home)), each with its line
    there and the line it came from in the transcript. No model is asked and nothing is sent. It
    looks through the last 30 days, or the time you name ("this week", "last month"), and says
    which. If none of yours fits, or the question isn't in English, what was said is searched.
  - Every citation is checked against the lines that were sent. One the model made up is removed,
    and a point left without any is marked **no source**. A transcript you wrote anew, and an old or
    imported one, has no times: its lines are quoted without one.
  - Ask in English, Hindi or Hinglish, whichever the meeting was in. Names such as `C++`, `node.js`
    and `APP-341` are searched as written, case and accents are ignored ("Elodie" finds Élodie), and
    common other words for a thing are tried too.
  - **Finds answers by meaning** (Settings › Meetings, off by default) also finds lines that share
    no word with the question. It downloads a model once, when you press the button (207 MB, from
    Hugging Face), then reads the last 90 days of your meetings on this computer, in the
    background and only on mains power: per hour of talk, about 3 minutes of an Apple M5's processor.
    Older meetings are found by their words alone, unless you turn on **Reads older meetings too**;
    the page says which are not read yet. Turning it off deletes what it kept of them.
    In a test with invented meetings, and questions often worded differently from the answer, a line
    that answers was among the first five for 77 questions of 100, up from 56 without it. That test
    also chose the model, so expect a little less. A question is looked up on battery too; what that
    takes from the battery wasn't measured.
  - Private meetings are never searched, read or sent. With a local model nothing leaves the
    computer; with Claude Code or Codex the lines, with their meetings' titles and dates, go to
    Anthropic or OpenAI. As many of the best excerpts are sent as fit the model's window, 40,000
    characters at most; a window too small for even one says so instead.
- **Write-ups.** **Write up** in History or on the Meetings page (or `talkies write-up`) turns the
  transcript and your notes into a summary, decisions and action items, from a template (general,
  standup, 1:1, interview, customer call). Who writes it is chosen in Settings › Meetings ›
  Write meeting notes with:
  - **A model on this computer** (Ollama, LM Studio or llama-server, only ever on `localhost`);
  - **Claude Code or Codex**, if installed: the transcript is sent to Anthropic or OpenAI through
    that CLI, and Talkies asks you to confirm when you choose it.

  Either way the write-up is saved in the meeting and at the top of its Markdown note.
  The button **Claude** or **ChatGPT** (`--with claude|chatgpt`) instead opens that assistant with
  the transcript, like Ask; its answer stays in the assistant and is not brought back.
- **Your own templates.** Settings › Meetings › Write-up templates lists the built-in templates and yours.
  **New template** takes a name, instructions (what to write, for whom, how long) and, if you
  like, sections, one per line, which the write-up uses as headings in that order. Built-in
  templates can't be changed; **Duplicate** one to start from it. Yours are kept in
  `~/.config/talkies/templates.json` and appear on the Meetings page, in the "Write up … notes
  with" row in History, in `talkies write-up --template` (by id or name) and in MCP's Write Up
  Notes prompt. `talkies templates` lists, shows, adds, edits, duplicates and deletes them:

  ```bash
  talkies templates add --name "Sales call" --instructions "Notes for the account team." \
    --section "Pain points" --section "Budget" --section "Next steps"
  talkies write-up --template "Sales call"
  ```
- **Titles.** A meeting is named after its calendar event when Calendar is on, else after its
  call app ("Zoom call"), until you **Rename** it in its pane in History. The title is what folder rules, Send to and the history list use.
- **Private meetings.** Mark a meeting private (the switch in the window, or `talkies private`)
  and Talkies never hands it to an assistant: not through Ask, the paste shortcut, a Claude,
  ChatGPT, Claude Code or Codex write-up, Ask about your meetings, its chat, MCP, or Send to. A
  write-up or a chat on your computer is still allowed. A voice note or a dictation can be made
  private in the same way: open it in History, then **More**.
- **Calendar (off by default).** Settings › Connections › **Names meetings from your calendar**
  names a meeting after the calendar event under way when it starts, matched by time and by the
  call's link or app, and keeps who was invited. The Speakers list then offers the invitees as
  names, and "It's <name>" when one voice and one invitee are left. The invitees' names are also
  spelled right in that meeting ([Names on a call](#names-on-a-call)). **Briefs you before
  meetings** (Cmd-K, "next call", shows the next one at any time, or turns both on) shows, in the hour before a meeting and while it records, earlier meetings with the
  same name or people and their decisions and open action items from write-ups, with a
  notification five minutes before. The brief uses no model. A call your calendar has a
  meeting for (its call link is for that app, or the call's window shows its name) is offered
  by the meeting's name ("Weekly sync" beside **Record**), and noticed after about 2 seconds of
  microphone use instead of 6. **Reminds you as meetings start** (on unless you turn it off)
  shows "In 1 min: Weekly sync" on the pill a minute before a meeting with a call link:
  **Join** opens the link and records the meeting. As a meeting in person starts (invitees,
  no call link), the pill offers to record it. Each comes once per meeting, never over a
  recording or a dictation, and nothing records without a click. Sources:
  - **Calendar** (macOS) through a small helper Talkies builds; macOS asks once to let Talkies
    read your calendars (**Allow access** in Settings, or `talkies calendar --allow`);
  - **GNOME Calendar** (Linux), the accounts it shows, through the session's calendar service;
    no prompt;
  - **a calendar address**: an `https://` iCal link (Google Calendar's "secret address in iCal
    format", Outlook, Fastmail) or an `.ics` file's path. Choose it before turning the switch on,
    and macOS never asks about Calendar. Talkies fetches it itself at most every 15 minutes and
    keeps a copy on this computer; **Remove** deletes both. A private address lets anyone who has
    it read your calendar, so Settings shows only its host.

  Events are read on this computer and never sent. `talkies calendar` says whether the calendar
  can be read and what's next; `--next` prints the next meeting's brief. Details and limits (time
  zones, recurring events): [meetings.md](meetings.md#9-calendar-names-and-briefs-done).
- **AI assistants (MCP).** `talkies mcp` lets Claude Code, Codex, Claude Desktop and other MCP
  clients read the live meeting (and only what is new since they last looked) and your history,
  with speaker names, your notes and write-ups, and offers prompts such as "Catch me up" and "This
  week's calls". `talkies mcp install claude-code` (or `claude-desktop`, `codex`, `cursor`)
  connects one, after showing the exact change and asking, and so does a button in **Settings ›
  Connections**.
  It can list the decisions and action items of many meetings, each with its time
  and quote, and a Claude Code plugin turns a call into a brief to build from. Meeting
  text reaches the assistant marked as data, not instructions. With Settings › Connections › "Lets
  AI assistants rename speakers, add notes, words and to-dos" on (off by default), an assistant can
  also rename a speaker or add to a meeting's notes, never in a private or discarded one, and add
  names to [your dictionary](#your-dictionary) ("add our repo's names to Talkies"). It can tick off a
  to-do it has finished, with a link to the result, and add one when you ask. **To-dos** shows what
  it ticked in the last week, with its name and **Undo**, and who added what. Talkies can't check
  that the work was really done: the tick is the assistant's word. With "Lets
  AI assistants ask you a question by voice" on (off by default), a coding agent can show you a
  question in the pill: hold the talk key to answer, or press Esc (macOS) or **Decline**. Your
  words go back to the agent that asked and are not pasted. Talkies never starts listening by
  itself, and an answer never approves a permission prompt. See [mcp.md](mcp.md) and
  [agent-loop.md](agent-loop.md).

## Folders

Dictations, voice notes and meetings can each be in one folder.

- **Make, rename and delete** folders in Settings › Meetings › Folders. Deleting a folder keeps what was in
  it; those items are then in no folder.
- **File an item** from its pane in History: choose a folder, or **New folder…** to make one and
  put the item in it.
- **Several at once.** ⌘-click (Ctrl-click on Linux) items in the list to choose them, or
  Shift-click for a range; the pane then files them all together.
- **Filter** History with the filter menu: a folder, or "Not in a folder". Search works within
  the filter, and ignores case and accents: "elodie" finds Élodie, "strasse" finds Straße, as
  `talkies history --search` and the MCP server's `search_transcripts` do.
  All of them look through what was said, and a meeting's title, the names of its people and of
  those invited, its notes and your own. Each row in the window then shows the words around the
  match, and opening one brings you to it.
- **Rules.** Give a folder a rule ("meetings whose title contains *Acme*"), and meetings whose
  title contains it go into that folder when they are saved or you rename them. Matching ignores
  case. A title that notes gave a meeting by itself files nothing: that is left to you. A meeting
  already in a folder isn't moved; if several rules match, the first folder by name wins.
- **Terminal and MCP.**

  ```bash
  talkies folders                               # list, with counts and rules
  talkies folders create Clients --rule Acme    # make one, with a rule
  talkies folders move 12 14 --to Clients       # file items (--out takes them out)
  talkies history --folder Clients --search launch
  ```

  MCP's `list_folders` lists them; `list_meetings` and `search_transcripts` take a `folder`.

Folders are kept in the history database. Opening an older database adds the folder column and
table to it and changes nothing else; older versions of Talkies can still read it.

## Two clients

Say you work for Atlas and do the interviews for Hiring, and neither may see the other's words.
Give each a folder, and let the folder be what is asked and what an assistant is given.

1. **A folder with a rule for each.** Settings › Meetings › Folders, or:

   ```bash
   talkies folders create Atlas --rule Atlas
   talkies folders create Hiring --rule Interview
   ```

   A meeting whose title contains the rule goes in by itself when it is saved. Dictations and voice
   notes are filed by you, in History.
2. **A mode with the client's words.** Under **Modes → Client and project dictionaries** make a
   list for each, and a mode that uses it. Turn off the personal dictionary there if only the
   client's words belong ([more on these lists](scoped-words.md)).
3. **The assistant, project by project.** In the directory of the project, on that client's folder:

   ```bash
   cd ~/Dev/atlas-app
   talkies mcp install claude-code --folder Atlas
   ```

   In that project Claude Code gets what is in Atlas and nothing else, by search, by number, as
   to-dos or decisions. The rest is answered as if it didn't exist. If you rename or delete the
   folder it gets nothing, and says why. [What it does for other assistants](mcp.md#one-clients-project).
4. **Ask within a folder.** On the Meetings page choose the folder, then ask. Only its meetings are
   searched, and only their lines go to the model.

What still reaches across:

- **An assistant connected without `--folder`**, or by the Claude Code plugin, reads every folder.
  `talkies mcp install claude-code --remove` ends the first, `/plugin` in Claude Code the second.
- **An assistant that may run commands** can run `talkies history`, or open Talkies' files, as you
  can. The folder limits what Talkies gives it, not what it may do on your computer: keep its
  permission prompts on.
- **Your personal dictionary** is used in every meeting, voice note and file, and in every mode that
  includes it. Leave out a client's secret names.
- **You.** Search in the window, Home, To-dos, and a question asked from Home or the panel look
  through everything.
- **What is in no folder** is no client's: neither assistant gets it. A meeting being recorded is
  given to one only if its calendar title fits that folder's rule.

## Send to other tools

Talkies can send a meeting's or voice note's notes and transcript to another tool. Nothing is set
up at first, and nothing is sent until you press **Send** or turn on auto-send for a destination.

**Set up a destination** in Settings › Connections › Send to other tools › **Add destination**:

| Kind | What you paste | What Talkies sends |
| --- | --- | --- |
| Webhook (Zapier, Make, n8n, your own) | The hook's `https://` address (`http://` only on this computer) | One JSON `POST`: `source`, `type` (`meeting` or `voice_note`), `id`, `title`, `created_at` (when it was saved), for a meeting `started_at`, `duration_seconds`, `folder`, and the parts you choose: `notes` and `my_notes`, `transcript` |
| Slack | An incoming webhook address, `https://hooks.slack.com/services/…` | One message (`{"text": …}`): the title, date, length and folder, then the parts you choose, in Slack's formatting. Past about 40,000 characters it is cut and says so |
| Notion | An internal integration's key, and the link to a page or database shared with that integration | A new page under it, titled after the meeting, with the parts you choose as headings, lists, to-dos and paragraphs. A long transcript is added in further requests, at most 100 blocks and well under 500 KB each |

For Notion, make an integration at notion.so/my-integrations, then on the page choose ••• ›
Connections and add it. For a database, say which column is its title (usually "Name"). A
database with several data sources needs the data source's id: choose **A data source of a
database** and paste it.

**Share.** Press **Share** (S) on a meeting or voice note to give its write-up to somebody. It shows the
notes as they will read them: your name where the write-up says "You" (asked once, kept as
**Your name** in Settings, General), no Markdown signs, and neither your own notes nor the transcript unless
you add them. A line no source was found for is marked beside the paper, for you alone; press any
line to leave it out. Press it twice, or <kbd>Return</kbd> on it, to say it in other words this one
time, and type a few words of your own above the title (just begin to type, with any letter but C, E
and P): neither changes the notes, and neither is kept, except that a Send that failed has them until
you try it again. **Copy** (C) keeps headings and lists in Mail, Slack or Word, and is clean text
in a plain field. **Email** (E) opens a new message in your mail program, which you send yourself;
notes too long for that are copied, and an empty message opens to paste them into. **Save as PDF** (P)
is there on a Mac. A private one can be copied, on this Mac alone, and saved, but isn't put in an
email, as mail programs keep drafts on their server. "Never send anything" stops the email too.

**Send.** In Share, choose **Send to…** and where. What goes is what Share showed; the pane shows exactly what will be sent (the method, address,
headers and body of every request, with the secret parts masked) before you press **Send**.
What goes is exactly what was shown: if the meeting or the destination changed since, nothing is
sent and the pane shows what would go now. The pane then says when it was sent, or why it
wasn't ("Slack answered 404 Not Found: no_service", "Couldn't reach hooks.example.com: …") with
**Try again**, which shows what will go before you send it. For a webhook, Talkies gives the
status only, not the server's own words, which could repeat the address's secret.

**Auto-send.** Each destination has a menu: "Only when you press Send" (the default), "The
notes, after a write-up you ask for", or "Notes and transcript, after a write-up you ask for". A
notification says whether it was sent. Notes that Talkies writes by itself after a meeting, or for
past meetings, are not sent: press **Send** for those.

**What is kept safe.**
- Private meetings and notes are never sent, by hand or by auto-send; dictations can't be sent.
  Making an item private, or discarding or deleting it, while it is being sent stops the send before
  its next request. The last check and the start of each request are made under the same lock Make
  Private takes, so Make Private either finishes before a request starts (and it isn't sent) or
  waits until that request has been handed over (for a long transcript, until it has been uploaded).
  What a destination has already received can't be called back: Talkies can't delete it there, and
  says so beside Send and on a private item sent before.
- Addresses and keys are in `~/.config/talkies/destinations.json`, readable by your account only
  (0600). They are not stored in the macOS Keychain. The window is only told where each
  destination sends ("hooks.slack.com", "Notion page …abcdef"); a blank field when editing
  keeps what is saved.
- They are taken out of logs and of any error message, and the log names only the kind of
  destination.
- Talkies sends straight to the address: it doesn't follow redirects, and gives up on a
  request when the server is silent for 20 seconds.

**What has been tested.** The webhook and Slack requests are tested against a local test server.
The Notion requests follow Notion's public API reference (`POST /v1/pages` with
`Notion-Version: 2026-03-11`, then `PATCH /v1/blocks/{id}/children`) and are unit-tested against
a local server only; they have not been tried against Notion itself. If a later request fails,
Notion has a page with only the first part; the pane says so, and **Try again** makes a new page, so
delete the partial one first.

## What left this computer

**Settings › Privacy › See the record** lists every time Talkies sent, handed over or let an
assistant read your words, newest first: where it went, through what, why, how many words, which
meeting or dictation (press it to open it), when, and how it ended. For most people it says
**Nothing**, and since when it has been counting. The menu above the list shows one place at a
time. The record never holds the words themselves.

| On the list | When |
| --- | --- |
| Anthropic or OpenAI, through Claude Code or Codex | A write-up, an answer about your meetings, an edit, a rewrite or another cleanup alongside, if you chose one of them |
| Slack, Notion, or a webhook's address | You pressed Send, or turned on auto-send |
| A file you share: a [collection](collections.md) or a list of [shared words](shared-words.md) | You made or refreshed the page, or a word on the list changed. Talkies writes the file in your folder; whatever syncs that folder carries it off |
| Claude, ChatGPT or the app in front | You put a meeting into it: **Ask**, or pasting the meeting's context |
| Claude Code, Codex, Cursor and others | An assistant read something through Talkies' MCP server, was given a prompt from it (the week's calls, say), or was told what you answered by voice. Reading the same thing again within 15 minutes is one line, counted |
| Downloads and links, under their own heading | Models from Hugging Face, a model Ollama fetches for your notes, the Qwen3-ASR and MLX runtimes from PyPI, the native Nano runtime from GitHub on Linux and Mac source installs, a calendar's address, a call link you opened with Join. Nothing of yours is sent for these; the other end sees your internet address |

**Never send anything** (off as Talkies comes; `behavior.never_send`) stops every one of those,
downloads too, from the moment you turn it on: a write-up or a rewrite being answered by Claude
Code or Codex is stopped as well, and a dictation being finished as you press it stays here if it
hasn't been sent yet. Turning it off waits until that dictation is done. Where something was stopped, Talkies says so, and the list has
it as stopped. Dictation needs no network and works as before; a dictation that would have been
rewritten by Claude Code or Codex is pasted as spoken. A `config.toml` that can't be read counts
as the switch being on.

Talkies writes the line before it sends. **If it can't write it, it doesn't send**, and says why
(a full disk, usually); dictating goes on. The line stands whatever happens next: when a dictation
was sent to be rewritten and then couldn't be saved, it is still listed, with "The dictation
itself couldn't be saved" where the link to it would be. If the record itself is damaged, Talkies sets it aside
beside the new one, and the page says that a new record was begun then.

**Keeping the record**, at the foot of the page, has two choices:

- **Keeps each line for**: always (as Talkies comes; `behavior.left_retention_days`), a year, 90
  days or 30 days, from when the line was last added to. Older lines are removed for good. A new
  choice takes effect within the hour, so a slip can be put right.
- **Clear the record…** removes every line, once you confirm, but for a send still under way. It
  doesn't call back anything that was sent. Only the window can do it: no command, and no
  assistant.

Either way the page never says that nothing has left in a time whose lines are gone. After you
clear it, it says "since you cleared the record on" and the date; once older lines have been
removed, "in the last 90 days", or the date it counts from. A damaged record that was set aside
goes too, when you clear, or when it is older than the time you keep lines for.

What the record can't see:

- What an assistant does next. One that reads a transcript through MCP, or an app you put a
  meeting into, can send it on.
- What you dictate into an app, paste or copy yourself, and what another program does with
  files Talkies saves (a notes folder that syncs).
- Other programs on this computer that read Talkies' own files or run its terminal commands (a
  coding agent that runs `talkies history` in its shell, say, rather than asking through MCP).
- Anything before the date it gives. A recording from before then may have left, though no line
  says so.

The service, the command line, the MCP server and the speech models' own processes also refuse any
connection past this computer that has no line in the record, including one a Python library
makes (a library's compiled code is out of their sight). Models are asked for without your Hugging Face
sign-in (set `HF_HUB_DISABLE_IMPLICIT_TOKEN=0` if a model of yours is private), and Claude Code's
and Codex's own usage reports and update checks are off when Talkies runs them.

### A receipt for one call

When a client asks where a call went, open the meeting and choose **Receipt of what left…** in its
**More** menu. It says when the call began and how long it was, which models worked on it and where,
whether **Never send anything** was on, every line of the record about that call (or "None since" and
the date the record starts), and what the record can't see. Copy it, save it as Markdown, or save a
PDF on a Mac; on Linux, **Print…** opens the system's print window where the window has one.
`talkies receipt ID` prints the same as Markdown. It is a record, not a guarantee: Talkies notes the
switch as a recording begins and as it is saved, not every change between, and for meetings from
before it did so the receipt says that it wasn't noted. If the record starts after the call, it says
that too. Text you select and have Claude Code or Codex edit could be from any app, a transcript
too, and the record doesn't know which: the receipt says how often that happened since the call
began. What **Never send anything** stopped is counted on one line a day, which may be about several
recordings. No other meeting is named in it, nor what you called a destination or a shared page; the
meeting's own title is, so read it before you hand it on. A private meeting needs
`--include-private` in the terminal.

## Your things

**Settings › Privacy › Your things** says where your words, sound and models are, how much room each
takes and since when, with **Show in Finder** (Files on Linux).

**Take everything out…** writes a folder anybody can read without Talkies, called after the day
("Talkies, 24 December 2026"):

| In it | What it is |
| --- | --- |
| `2026/12 December/24 1918 Slack.md` | One page for each dictation, voice note and meeting: the write-up, your notes, the transcript with speakers and times, and the chat |
| `2026/12 December/24 1918 Slack.wav` | Its sound, beside it, if you keep the sound |
| `Dictionary.md`, `Snippets.md`, `Modes.md`, `Settings.md` | How Talkies was set up, to read |
| `To-dos.md` | The to-dos you added yourself. Those of a meeting's notes are on the meeting's page |
| `Words and settings.json` | The same, for another Talkies |
| `Everything.json` | All of it in one file, for a program |
| `Read me.txt` | What is in the folder and what isn't |

You choose where, and are told the size before. Items you marked private stay out unless you tick
them; discarded recordings always do. **The folder isn't protected**: whoever has it can read it and
hear it. So the keys and addresses that let anybody in (your calendar's, Slack, Notion, webhooks) are
never in it, nor are the voiceprints of people Talkies knows. It is written in the background under
a name that ends in "(not finished)" and gets its own when it is whole. An earlier folder is never
written over, and if you stop it or the disk fills up, what was written is removed. The same happens
if you discard a recording that is in it already, or make one private when those stay out: take
everything out once more. Nothing can be deleted for good until it is done.

**Bring things in from another computer** takes `Words and settings.json` from such a folder. It
shows what is new here, ticked, and what is different here, with both, not ticked: only what you tick
comes in, and what came is listed. A setting comes only if it means the same on every computer. The
microphone, models, the talk key, how long things are kept, and all that decides what may be sent,
read from the screen or recorded by itself stay as they are here. A mode's app or shortcut that
another mode has here stays with that one. Recordings don't come in.

## macOS

On a Mac, Talkies is a menu bar app, **Talkies.app**. The same Python core runs underneath; the
app adds a menu bar icon and a window that shows the pages, so nothing opens in a browser.

### Requirements

- **macOS 14 (Sonoma) or newer** on Apple silicon. Meetings record system audio with the built-in
  helper on macOS 14.2 and later. An Intel Mac can install from source too, with the newest
  libraries still made for it, which Talkies hasn't been tested with.
- **Xcode Command Line Tools** (`xcode-select --install`): the installer compiles Talkies.app's
  small launcher with `clang`.
- **About 2.6 GB of free memory** and 2.2 GB of disk for the models (Parakeet v3, 1.3 GB, Whisper
  `small.en`, the fallback, and those that tell voices apart), and 0.9 GB more where
  [Cohere Nano](#english-dictation-on-mac-and-linux) dictates. Parakeet's file
  holds the weights in the smaller form Talkies runs them in; before, it fetched a 2.5 GB file and
  made them smaller each time it loaded it. The smaller one comes from another repository, so
  Talkies checks it after the download, and fetches the big one if it is gone or has changed, which
  the window then says. A copy that is already here, from a download stopped before that check or
  from another program, is known by its version and size; `talkies download-model` checks all of it. A
  big copy you already have is used as it is, and nothing is downloaded again.

### Install from source

```bash
git clone https://github.com/hmishra2250/talkies.git && cd talkies && ./scripts/install-macos.sh
```

The installer installs Talkies as an isolated `uv tool`, with the library versions in `uv.lock`
(`scripts/install-tool.sh`), downloads the speech models, builds
`~/Applications/Talkies.app`, adds a login item that opens it when you log in, and opens it. A
microphone icon appears in the menu bar, and the Talkies window opens, the first time on its
[setup](#setting-up). Run `talkies build-app` to rebuild only the app (it prints the path), and
`talkies install` to rebuild it and re-register the login item. For a self-contained disk image, see
[distribution.md](distribution.md).

The Talkies window is a small SwiftUI app (`src/talkies/native/window.swift`), compiled on your
Mac with the Xcode Command Line Tools against the installed macOS SDK, so on macOS 26 it has
Liquid Glass: the floating sidebar, the toolbar and its controls. The pages inside it are the
same web pages the Linux window shows. It lives in
`~/.local/share/talkies/bin/Talkies Window.app`, outside Talkies.app, so building it never changes
the app's signature or its permissions. Without the developer tools, or with
`TALKIES_WEB_WINDOW=1`, Talkies opens its own web-view window instead.

### Permissions

The permissions macOS asks for depend on the features you use.

| Permission | Why | When it is asked |
| --- | --- | --- |
| **Input Monitoring** | hearing the talk key anywhere | when you request access or turn on the talk key |
| **Accessibility** | pasting with Command+V, and swallowing Fn, Esc and the shortcuts below | when you request access or turn on the talk key |
| **Microphone** | recording | when you press **Allow the microphone** in setup, check sound or first record |
| **System Audio Recording** | capturing what the Mac plays in meetings | the first time a sound check or meeting uses the built-in call input |
| **Calendars** (optional) | naming meetings from Calendar | when you turn on Settings › Connections › Calendar with Calendar as the source |

Open **Talkies** from Applications or Spotlight to see the window. Closing the window
leaves Talkies in the menu bar. Command+Q quits the app. If Spotlight cannot find a
replacement, open the installed copy from Applications once. Talkies checks its search
registration there. Spotlight may take time to index it. If search still misses it,
try `open -a Talkies` in Terminal. If `mdutil -s /System/Volumes/Data` says the index is
read-only, check available disk space. Talkies cannot make the system index writable.

If an update or reinstall interrupts dictation, choose **Fix access** at the top of the
window. The checklist opens over your current page. Your settings, models and History stay in place.

1. Choose **Request access** beside the missing permission. Follow the macOS prompt or
   select **Open Settings**. Choose **Test mic** for a microphone you have never used.
2. If a keyboard permission is missing from the list, choose **Request again**. Open
   **Can’t find Talkies?** then **Show in Finder**. If System Settings offers **+**, select the running
   copy and add it. See [Apple’s Accessibility instructions](https://support.apple.com/guide/mac-help/allow-accessibility-apps-to-access-your-mac-mh43185/mac).
3. If an old switch is still on, turn it off and on again. Return to Talkies or choose
   **Check again**. Talkies waits for active work to finish before restarting to pick up
   a new grant. If the talk key still fails, choose **Restart Talkies** and test the key.
   `talkies doctor` reports the running app’s access.

A locally built, ad-hoc signed replacement can have a different
[code identity](https://developer.apple.com/documentation/technotes/tn3127-inside-code-signing-requirements).
Only macOS can approve access for that copy.

Talkies checks **System Audio Recording** when a meeting starts and says so if it
is missing. Without **Microphone** a recording doesn't start, and Talkies names the setting to turn
on. **Screen Recording** is asked only if you turn on **Reads the screen when an app shows no text** (see
[Screen context](#screen-context)).

From macOS 27.3 the Accessibility permission for apps such as Talkies is under **System & App
Protection Override**. macOS shows no prompt there: click **+** and pick Talkies, then the choice
that overrides system protections. With **Choose Apps** instead, macOS hides the talk key from
Talkies and drops its Command+V, so Talkies treats it as not allowed: your words stay on the
clipboard and in History, and it says so. This follows what Apple and other apps' developers
describe; Talkies has not been tried on 27.3.

macOS 27.3 also shows in the menu bar when an app controls other apps. Expect to see Talkies named
there: it uses this permission to hear the talk key, to paste your words, and to read the text around
the cursor and names in the window you dictate into ([Screen context](#screen-context)). Reports say
that the large notice can be switched off for each app, and that a small one always stays.

### Keys

The defaults match Wispr Flow, and Talkies adds two of its own (Shift+fn and Control+Command+R):

| Keys | Action |
| --- | --- |
| Hold **fn** | Push to talk: speak, release to paste |
| **fn+Space** | Hands-free: keep talking without holding anything; press **fn** to finish |
| **Esc** while recording | Cancel: nothing is pasted, the transcript is kept in history |
| **fn+N** | Record a voice note: it is never pasted, and is saved under Voice notes; press **fn** (or **fn+N**) to save it |
| Hold **Shift+fn** | Correct the last dictation: say the right word, and only that is changed ([how it works](#correct-the-last-dictation)) |
| **Control+Command+R** | Read the selected text aloud, or the last dictation; again, or **Esc**, stops it ([Read aloud](#read-aloud)) |
| **Control+Command+K** | [Find what you said](#find-what-you-said-from-any-app) and paste it here; another letter in Settings |
| **Control+Command+P** while recording hands-free, a voice note or a meeting | Pause: the microphone is closed; again to go on |
| **Control+Command+V** | Paste the last transcript again, once you let go |
| **Control+Command+V**, then **V** again with Control and Command still down | Step back through the last nine dictations of the day; **Shift+V** comes forward, letting go pastes the one shown, **Esc** leaves |
| **Control+Command+C** | Copy the last transcript |
| **Control+Command+M** | Paste the meeting so far |
| The Command Mode key, once you choose one | With text selected: say what to do with it, then press it again; **Esc** cancels ([Command Mode](#command-mode)) |
| A transform's shortcut | Tap with text selected: rewrite it. Hold: dictate, then rewrite (see [Transforms](#transforms)) |

Pasting, copying and undoing press the key that types V, C or Z in the keyboard layout in use, so
they work in Dvorak, Colemak, AZERTY, Bépo and Turkish F as on a US keyboard, and so do the
Control+Command shortcuts above. "Dvorak - QWERTY ⌘" keeps its QWERTY keys for them. When Talkies
can't tell which key is Z, it presses nothing and asks you to undo yourself: a wrong key there
could close the window.

A lone fn press goes to Talkies, not to macOS, so the emoji picker or dictation set under
System Settings → Keyboard → "Press 🌐 key to" does not open while you dictate. If you prefer
another key, choose **Right Option** or **Right Command** (with double-tap for hands-free) on the
**Shortcuts** page of the Talkies window.

A mouse's back or forward button can talk too: **Settings → Keys → Talk with a mouse button**
(also on Linux). Hold it, double-click it, or add Space, N or Esc, as with the talk key. The app
in front doesn't get the click, so a browser stays on its page; on Wayland nothing can keep it
from the app, and Settings says so.

If you let go of the key while macOS has Talkies' key listener switched off (it does that to a
slow one), Talkies notices within a second and stops the recording. When it can't tell, the
recording goes on hands-free and the pill says so; press the key to finish.

### The menu bar

The icon shows a microphone while idle, a filled red microphone while recording, and a waveform
while transcribing. The menu begins with what goes on:

- **● Recording Weekly sync 24:10** while something is recorded, with stop, pause and cancel in its
  submenu.
- **Last: “Hi Maya, here’s the draft for…”** (⌃⌘V) pastes your last dictation again, or copies it
  when the app in front has nowhere to paste. **Recent** has nine more.
- **Next: Design review in 11 min**, with **Join and Record** when the event has a call link, if
  **Settings › Connections › Names meetings from your calendar** is on.

The menu shows how things are as it opens, and goes with them while it is open. An item does what it
said when you saw it, or nothing: **Stop and Save**, clicked just after the recording has ended,
never starts or stops another. While something is recorded the menu says so, also when the
recording before it is still being transcribed. **Last Error** goes after a minute, or once you
record again.

A private one never shows its words. When others see your screen, turn on **Settings → Privacy →
Hides my words in the menu**: it then says how many words each has.

Below them are **Start Dictation**, **Record a Voice Note**, **Record a Meeting** (named after a call
Talkies noticed, such as **Record Zoom Meeting**), **Paste Meeting So Far** (⌃⌘M), **Ask About This Meeting** (Claude or
ChatGPT, with a request), **Copy Last Transcript** (⌃⌘C),
**Transform Selection** (each transform; **Cancel Editing** while one works), **Command Mode** (say what to do with the selected text), **Open Talkies…** (the window: history, meetings, corrections, dictionary, shortcuts), **Find What You Said…** (⌃⌘K), **Show Live Panel** (⌃⌘L, from any app: the live transcript and the meeting's chat in a small
window that floats over the call, where macOS allows it over a full-screen Zoom; its Copy takes
the meeting so far or its last 5 minutes, and each line and answer has its own; checked while
it is open, and opened by itself as a meeting starts when Settings, Meetings says so), the
permission status, **Check for Updates…**, **Open at Login**, and **Quit Talkies**, which also stops the background
service started by the app and closes the window. `talkies dashboard` opens the same window from a terminal.

In the Talkies window, **⌘Q** or **Talkies → Quit Talkies** uses the same quit flow as the menu bar.
**⌘W** or the red close button closes just the window. Talkies stays in the menu bar, the talk
key keeps working, and any recording continues.

**Quit Talkies** asks first when it would cut something short, such as a recording, words still
being transcribed or a meeting's notes being written, and says what. Choose **Cancel** to keep
working. The sound of a recording is kept either way: after the next start, **Try again** in
History transcribes it. A window that holds changes you haven't saved doesn't close, and then
Talkies stays open too and shows it to you, with
**Quit Anyway** if you don't need them. The
same goes for the Linux top bar, which asks with GTK (`gir1.2-gtk-4.0` or `gir1.2-gtk-3.0`); without
it, Talkies quits without asking.

If the speech service exits unexpectedly on Mac or Linux, Talkies pauses the desktop
controls while it waits a few seconds for a restart. A new service reconnects automatically.
If the service stays stopped, the desktop window closes. If you have unsaved edits,
the window stays open in read-only mode so you can copy them first. Reopen Talkies
after copying your edits. On Linux you can also choose **Reconnect to Talkies** in the
window menu. An ordinary browser tab stays open and reports when it loses its connection.

### Meetings on macOS

On macOS 14.2 and later, Talkies records what your speakers play itself, with a small helper that
`talkies install` builds (it needs Xcode or the Command Line Tools: `xcode-select --install`).
macOS asks once to allow **System Audio Recording** for Talkies; nothing about your audio setup
changes. On older macOS, or without the developer tools, install a loopback driver such as
[BlackHole](https://existential.audio/blackhole/) (`brew install blackhole-2ch`), create a
Multi-Output Device in Audio MIDI Setup that sends sound to both your speakers and BlackHole, and
select it as the output. `talkies doctor` says which one meetings use.

### Logs

Logs are in `~/Library/Logs/talkies/` (`app.log` and `daemon.log`). `talkies doctor` sums up the last
errors in them.

## Linux

### Requirements

- **GNOME, on Xorg or Wayland.** On Xorg ("Ubuntu on Xorg"), Talkies listens for the talk key
  with `xinput test-xi2 --root` and `xmodmap`, and pastes with `xclip` and `xdotool`. On Wayland
  ("Ubuntu", the default), it reads the talk key from the keyboards' device files and pastes
  through GNOME's remote desktop portal ([Wayland](#wayland) below). `talkies doctor` says which
  session it found and what is missing.
- **Ubuntu 24.04 or Debian 13, or newer, with GNOME**, and PulseAudio or PipeWire for audio. The installer adds the
  other system packages it needs with `apt`.
- **Python 3.11 or newer.** The installer uses `uv`, which downloads a suitable Python if needed.
- **GNOME Calendar as a meeting source (optional)** is read through the system Python 3 with
  PyGObject (`python3-gi`, part of Ubuntu's desktop) and the session's Evolution Data Server.
  Without them, use a calendar address instead.
- **About 1.5 GB of free memory** and 2 GB of disk for the speech models (Parakeet v3 and Whisper
  `small.en`, the fallback).
- **GPU (optional).** Talkies works on the CPU without any extra setup. To use an NVIDIA GPU you
  also need cuBLAS for CUDA 12, which `faster-whisper` uses (an RTX laptop ran it without cuDNN).
  The installer does not add it. If it is missing, or the GPU fails while transcribing, Talkies
  falls back to the CPU on its own. With a working GPU, English dictation uses Whisper on it, which
  is faster than Parakeet on the CPU: `large-v3-turbo` where the GPU has 6 GB of memory, otherwise
  `small.en` (see the README's [Speech models](../README.md#speech-models)). An install that has
  only `small.en` keeps using it; Home and the menu bar offer the larger model as a download
  (1.6 GB).

### Install from source

On Ubuntu or Debian, clone the repository (`sudo apt install git` if `git` isn't there) and run
the installer (or run `./install.sh` in an existing checkout):

```bash
git clone https://github.com/hmishra2250/talkies.git && cd talkies && ./install.sh
```

The installer:

1. Installs the Ubuntu/Debian packages that are missing, or older than Talkies needs, with
   `apt`: the audio and desktop tools, and GTK 4, libadwaita 1.5 or newer, WebKitGTK 6 and
   bubblewrap for the window (the same packages the `.deb` depends on).
2. Installs `uv` when it is missing.
3. Installs Talkies as an isolated `uv tool`, with the library versions in `uv.lock`.
4. Downloads the speech models once (Parakeet, and Whisper `small.en` as the fallback).
5. Installs and starts the `talkies.service` systemd user service.
6. Registers the GNOME fallback shortcut, then runs `talkies doctor`.

System packages may require your `sudo` password. The Talkies daemon runs as your normal user.
`talkies dashboard` opens the window, the first time on its [setup](#setting-up).
For the self-contained `.deb`, see [distribution.md](distribution.md#linux).

### Reinstall and check access

A reinstall keeps your settings, History, saved audio and downloaded models. Run the installer
again to refresh the app launcher, shortcuts and background service. An active recording or
meeting work prevents the speech service from restarting. Finish that work, then run
`talkies restart` to use the new version.

The source installer puts the launcher and icon under `XDG_DATA_HOME` and the user service under
`XDG_CONFIG_HOME`, using `~/.local/share` and `~/.config` when those variables are unset. If Talkies
is missing from the app grid after moving an installation, run `talkies install` from the new
installation. A packaged install uses its supplied system launcher and service instead.
Uninstall also recognizes launcher files left in the older default locations.

Check **Keyboard and pasting** in setup after a reinstall or a new desktop login. A remembered
Wayland grant can expire or be revoked. Choose **Ask now** or **Ask again** to request it from
the current desktop, then confirm Clipboard Access. Until pasting is allowed, review and paste
the copied text yourself. If the service reports no desktop session, open Talkies from this
login's app launcher and run `talkies doctor` to check the session and required packages.

### Wayland

The access you need depends on whether you use automatic pasting and a held talk key:

- **Pasting.** When Talkies starts, GNOME asks to allow remote interaction. Turn on **Allow
  Remote Interaction**, keep **Allow Clipboard Access** and **Remember This Selection** on, and
  choose **Share**. GNOME remembers it, so later starts don't ask. Talkies then puts the text on
  the clipboard, presses Ctrl+V (Ctrl+Shift+V in terminals) and puts the previous clipboard back
  with each format it held, as on Xorg. If you choose Cancel, each dictation is only copied, with a
  message saying so, until you choose **Ask now** in [setup](#setting-up) or run `talkies restart`.
  If only the keyboard was shared and no clipboard fallback is available, choose **Ask again**
  to request a new session with Clipboard Access.
- **The held talk key.** Wayland keeps apps from seeing each other's keys, so Talkies reads the
  keyboards' device files, which needs the `input` group. If you turn hold-to-talk off, setup
  stops asking for this access. Ctrl+Super+Space starts and stops without it:

  ```bash
  sudo usermod -aG input $USER    # then log out and back in
  ```

  Setup distinguishes membership added since login from a process already in the group.
  Log out and back in when setup asks. If the old login's groups are still in use, restart
  the computer. If setup says the current process is already in the group, check that a
  keyboard is connected and its device is readable. Repeated logouts cannot repair that
  device problem. Ctrl+Super+Space remains available.

  This lets programs you run read all keyboards. Talkies only reads: it watches for the hold
  key and the keys that go with it, and keeps and logs no other key. With **Talk with a mouse
  button** on, it also asks the mice for their two side buttons, and nothing else of theirs.
  Until you join the group,
  Ctrl+Super+Space starts and stops a dictation.

Talkies finds the app in front through accessibility (AT-SPI) for per-app styles and terminal
pastes. Apps that don't register there get Ctrl+V and the "other" style. While foot,
kitty, Alacritty or WezTerm is open, they get Ctrl+Shift+V instead, as those terminals don't register
either. If no app takes the text, it stays on the clipboard and Talkies says so. With a layout that has
no Latin letters on (Russian, Greek), the V of Ctrl+V is the key your next layout has it on.
Wayland support is new: [wayland.md](wayland.md) has the design, what was tested, and a checklist
for a first Wayland login.

### The window

The window shows the same pages as on a Mac: a GTK 4 and libadwaita window when the system
Python has GTK 4, libadwaita and WebKitGTK (the `.deb` brings them), otherwise your browser. The service serves it on `http://127.0.0.1:8765/`; `talkies dashboard` opens it, and
`talkies dashboard --no-open` prints the address without opening it.

## Configuration

Every setting is in Settings and applies without a restart: the switches, the language,
speech model and microphone, the talk key and voice note key, **Recordings** (what is kept,
and for how long), **Meetings** (the speech model for meetings, what
happens when a call starts, and how voices are told apart), **Meeting notes** (the local
model's server and name, or the subscription's model) and **Advanced**: clipboard restore and
its delay, whether AI assistants may rename speakers, add notes, words and to-dos (MCP) or ask you a question
by voice, when the speech model's memory is released, how Talkies records and how the speech
model runs. **Privacy** has **Never send anything** and
[the record of what left](#what-left-this-computer). Everything is saved to
`~/.config/talkies/config.toml`, so there is nothing to edit by hand.

**Advanced** applies its recording and speech model settings between recordings, never during
one:

- **Records with**, **Sample rate** and **Microphone channels** (`audio.recorder`,
  `audio.sample_rate`, `audio.channels`) apply from the next recording. A recording under way
  keeps the rate and recorder it started with.
- **Runs Whisper on**, **Whisper precision**, **CPU threads**, **Whisper search width**,
  **Skips silence before Whisper transcribes**, **Whisper prompt** and **Never goes online to
  transcribe** (`transcription.device`, `compute_type`, `cpu_threads`, `beam_size`,
  `vad_filter`, `initial_prompt`, `offline`) reload the speech model at once when nothing is
  recording, as choosing another model does, or as soon as the recording under way ends. The
  model loads again in the background if it was loaded. Words after "Glossary:" in the Whisper
  prompt are spelled your way at once, as dictionary entries are.

The pickers offer common values; any whole number in range works in `config.toml` (beam size 1
to 10, CPU threads 0 to 64) and shows in Settings as set by hand.

Settings shows only what applies to the computer it runs on. On a Mac, Parakeet runs on the GPU
with MLX, so there is no device to choose and the CPU threads and precision are Whisper's
alone; on Linux, **Runs Whisper on** appears where there is an NVIDIA driver, and the 16-bit
precisions only for CUDA (CTranslate2 can't load them on the CPU). **Records with** is Automatic
unless you change it: the ffmpeg program on Linux, and on a Mac Talkies' own microphone helper,
which keeps every sample however busy the computer is. The ffmpeg program loses about a tenth of
the microphone's sound on a Mac, whatever it is used by, so there it records only if you choose
it, and Settings says so (it is offered where the program is installed: `brew install ffmpeg`);
the built-in recorder (PyAV) stands in where the helper can't be built
(no Xcode Command Line Tools). The `TALKIES_RECORDER` environment variable, set, overrides the
setting, and Settings then doesn't offer it. Rates other than 16 kHz turn off live
transcription and the pill's live words, since the speech models hear 16 kHz.

Changing `config.toml` by hand still works; run `talkies restart` afterwards so the service
reads it again. Talkies starts even if there is a mistake in it: it leaves out the lines it can't
read and says which they are, in the window, in the menu and in `talkies status`. Until you have
corrected them, **Never send anything** is on and nothing old is deleted. If you change a setting in
the window before that, Talkies writes the file anew and keeps yours beside it as
`config.damaged-` and the date. A value Talkies doesn't know counts as the default, and is named in
the same places; one about privacy or about how long things are kept counts as the careful choice. Words, snippets, modes and
rewrites you add there meanwhile stay when the window saves others.

Useful defaults:

| Setting | Default | Meaning |
| --- | --- | --- |
| `behavior.hold_key` | `"Control_R"` (Linux), `"Fn"` (macOS) | X11 key name, captured keycode, or key combination for press-and-hold dictation (the same names on Wayland) |
| `audio.microphone` | `"auto"` | `"auto"` (Automatic, see [Which microphone](#which-microphone)), `"default"` (the system's), or a device as Settings lists it |
| `behavior.hold_hotkey` | `true` | Listens for the talk key (`xinput` on Xorg, the keyboards' device files on Wayland, the event tap on a Mac, which also hears the Control+Command shortcuts: off turns those off too) |
| `behavior.talk_button` | `"off"` | A mouse's side button that talks as the talk key does, beside it: `"back"`, `"forward"` or `"off"` (Settings, Keys) |
| `behavior.correct_key` | `"shift"` | Held with the talk key, corrects the last dictation: `"shift"`, `"control"`, `"alt"`, `"super"` or `"off"` (Settings, Keys; [Correct the last dictation](#correct-the-last-dictation)) |
| `behavior.command_key` | `""` | Starts [Command Mode](#command-mode), and again does what you said, such as `"Control+Super+e"`; `""` for none (Settings, Keys) |
| `behavior.read_key` | `"Control+Super+r"` | Reads the selected text aloud, or the last dictation; `""` for none ([Read aloud](#read-aloud)) |
| `behavior.read_voice` | `""` | The voice it reads in, by this computer's name for it; empty for the system's own |
| `behavior.read_speed` | `1.0` | How fast it reads, from 0.5 to 3; 1 is a normal pace |
| `behavior.note_key` | `"n"` | macOS: held with the talk key, records a voice note; `""` for none |
| `behavior.pause_key` | `"p"` | macOS: with Control and Command, pauses a hands-free dictation, a voice note or a meeting, and goes on with it; `""` for none |
| `behavior.panel_key` | `"k"` | macOS: with Control+Command, opens the panel that [finds what you said](#find-what-you-said-from-any-app); `""` for none |
| `behavior.agent_key` | `"j"` | macOS: with Control and Command, goes to the coding agent that has waited longest, then the next; `""` for none |
| `behavior.spoken_commands` | `true` | "Comma", "full stop", "question mark" and "new line" are written as marks (not in meetings) |
| `behavior.spoken_code` | `false` | "Snake case user id", "dash dash force" and "src slash index dot ts" are written as `user_id`, `--force` and `src/index.ts` in dictations ([Spoken code](#spoken-code)). The Exact cleanup always does |
| `behavior.spoken_numbers` | `true` | "Port eighty eighty" is written as port 8080 in dictations: versions, ports, line and issue numbers, model names and sizes ([Spoken code](#spoken-code)) |
| `behavior.latin_hindi` | `false` | Hindi in dictations and voice notes in Latin letters, "kal milte hain", instead of Devanagari ([Hindi and Hinglish](#hindi-and-hinglish)) |
| `behavior.file_mentions` | `false` | "At file auth provider" is written as `@src/AuthProvider.tsx`, in projects whose names may be read ([Names from your projects](#names-from-your-projects)) |
| `behavior.look_over` | `"offer"` | A hands-free dictation of a minute or more, in blocks to leave out, move and join: `"offer"` has it on the pill once it is pasted, `"always"` waits for you before anything is pasted, `"off"` doesn't offer it ([Look it over](#look-it-over)) |
| `behavior.paste_where` | `"follow"` | Where a dictation goes if you moved while it was transcribed: `"follow"` pastes where you are, `"ask"` only where you started and otherwise asks, `"return"` goes back there first ([Where your words go](#where-your-words-go)) |
| `behavior.fit_cursor`, `behavior.readable_terminals` | `false` | Fits a dictation to the text around the cursor; pastes a long one into a terminal in readable pieces |
| `behavior.voice_routing`, `behavior.voice_routing_return`, `behavior.app_aliases` | `false`, `false`, `""` | "Type in Slack, ..." goes to Slack; whether "press enter" at the end of one sends it there; your own names for apps |
| `behavior.restore_clipboard`, `behavior.clipboard_restore_delay_ms` | `true`, `350` | Puts back what was on the clipboard after pasting, after this many milliseconds: every format it held (text with its formatting, an image, files), and not if you copied something else meanwhile. On Linux under Xorg, several formats at once need GTK 4 for the system Python (python3-gi, as Ubuntu has); without it the text alone goes back. A dictation passing through is marked for clipboard managers to leave out of their history, and on a Mac kept from your other devices; the marks are a convention, and an app that ignores them still sees it |
| `behavior.keep_dictation_audio` | `true` | Keeps dictation audio for correction, replay, and benchmarks |
| `behavior.dictation_audio_retention_days` | `14` | Prunes retained dictation audio after 14 days (not a failed or untranscribed one's); `0` for never. Settings says how many recordings a shorter time would delete the audio of, and waits for you; a number typed into `config.toml` doesn't: audio already older goes at the next `talkies restart` |
| `behavior.keep_note_audio`, `behavior.keep_meeting_audio` | `true` | Keeps note and meeting audio; `false` keeps only the text |
| `behavior.dictation_text_retention_days` | `0` | Deletes dictations older than this many days for good, words and audio, except those in a folder; `0` keeps them always. Settings says how many that is now, and waits for you; a number typed into `config.toml` doesn't |
| `behavior.note_audio_retention_days`, `behavior.meeting_audio_retention_days` | `0` | Prunes that audio after this many days, the text staying (not a failed or untranscribed one's); `0` for never ([What Talkies keeps](#what-talkies-keeps)). Settings says how many recordings a shorter time would delete the audio of, and waits for you; a number typed into `config.toml` doesn't: audio already older goes at the next `talkies restart` |
| `behavior.remove_fillers` | `true` | Drops um, uh, er and hmm (Whisper's own words stay in history as the raw text); also in meetings. "Um" and "er" stay where they are words: German "um drei Uhr", Portuguese "um café", Dutch and Scandinavian "er" |
| `behavior.backtrack` | `true` | "Scratch that" and "never mind" take back the last sentence; "at 2, actually 3" keeps only the correction (not in meetings) |
| `behavior.press_enter_command` | `true` | Ending a dictation with "press enter" pastes it and then presses Return |
| `behavior.return_finishes` | `false` | macOS: Return ends a hands-free dictation, pastes it and presses Return; Shift+Return ends and pastes it; see [Return finishes and sends](#return-finishes-and-sends) |
| `behavior.finish_when_quiet` | `"off"` | A hands-free dictation ends by itself once you have stopped talking for 2.5 (`"short"`), 3.5 (`"normal"`) or 6 seconds (`"long"`); see [It stops when you do](#it-stops-when-you-do) |
| `behavior.spoken_edits` | `false` | A dictation that is only "change X to Y", "delete that", "undo that", "make that a list" and the like edits the dictation pasted just before, in the same app within 2 minutes, once Talkies has checked it is still there ([Spoken edits](#spoken-edits)) |
| `behavior.remove_verbal_tics` | `true` | Leave out "you know", "I mean", filler "like", a stray "yeah" and words said twice, in dictations and notes (meetings keep them). Each goes only where it is plainly a filler: between pauses ("it was, like, hard"), before a pause where a sentence opens ("You know, we should wait"), or in a few patterns that mean nothing else ("it was like really slow", "and like we could wait"). In doubt it stays: "someone like you", "like 500", "she was like, no way", "let me know what you know", "she said yeah", "I mean it". So do numbers, "sorry sorry" and "dot dot dot" said twice, and what Hindi doubles on purpose ("ek ek karke", "alag alag"; "do do" where the words around it are Hindi). A word that ends one clause and begins the next stays twice ("once you find it it becomes easy"). Earlier rules, which took out more, were measured against Wispr Flow's cleanup of 2,453 dictations: 94% of the words removed were ones it removed too |
| `behavior.spell_vocabulary` | `true` | Dictionary and glossary words are spelled your way when the transcript nearly has them, and in a meeting the [names of the people on the call](#names-on-a-call) |
| `behavior.context_awareness` | `true` | Names and terms in the app you dictate into (the text around the cursor, the window's title and what it shows, read through Accessibility on macOS and AT-SPI on Linux when you start; see [Screen context](#screen-context)) are spelled as shown: "Kriya" becomes Priya when Priya is on screen, "git hub" GitHub. Read in the background, used for that dictation only, never stored or sent. Over 2,423 Wispr Flow dictations with the screen as Flow saw it, it changed one, and whether that change helped is unclear. In a synthetic test, where one letter of a name shown on screen was changed in the transcript, it restored 40 of 42 names and made one wrong change |
| `behavior.learn_from_edits` | `true` | A dictation fixed where it was pasted suggests dictionary entries (see [Learns from your fixes](#learns-from-your-fixes)) |
| `behavior.screen_ocr` | `false` | macOS: read an app's window with Vision when Accessibility shows no text; needs Screen Recording (see [Screen context](#screen-context)) |
| `behavior.spoken_lists` | `true` | "First, milk. Second, eggs." (or "number one…", "one, … two, …") becomes a numbered list, and "bullet point …" a bulleted one |
| `behavior.other_sound` | `"leave"` | What happens to other sound while you dictate or record a note (not meetings): `"leave"`, `"lower"` (to a quarter of its volume), `"mute"`, or `"pause"` (pauses music, mutes the rest). See [Other sound](#other-sound). Replaces `mute_while_dictating`, which is still read when this isn't set |
| `behavior.sound_cues` | `true` for a fresh install | Short tones when the microphone is ready and when capture ends for dictation, commands and voice notes. A spoken stop replaces the falling tone. Existing choices stay unchanged, and older files without this option stay quiet. Check your output with Settings → Speech → Play tones. |
| `behavior.spoken_cues` | `false` | Spoken start and stop for voice notes and dictation started hands-free. Held dictation and commands use short tones |
| `behavior.meeting_prompts` | `false` | Spoken start and stop for meetings, including automatic recordings |
| `behavior.live_words` | `false` | The pill shows the words heard so far while you dictate; never logged or saved |
| `behavior.streaming_dictation` | `false` | Experimental incremental preview for Parakeet on Apple silicon when live words and the pill are enabled |
| `behavior.stable_live_words` | `false` | Steadier live words waits at least 0.4 seconds for a stable preview. Requires live words and streaming dictation on Apple silicon with Parakeet. The final paste is unchanged |
| `transcription.auto_nano` | `false` | `true` in the file a new install writes. Lets `model = "auto"` use Cohere Nano 4-bit for [English dictation on a Mac](#english-dictation-on-mac-and-linux), unless Parakeet was on the disk first: Talkies then sets it to `false` |
| `transcription.native_language_beta` | `false` | Allow [native Nano](nano-local-fast.md) for seven additional languages when you explicitly choose both language and model |
| `behavior.copy_while_talking` | `false` | macOS: what you copy while you dictate goes into the text, at the "this" you copied it at (see [Copy while you talk](#copy-while-you-talk)) |
| `behavior.dictation_text` | `"whole"` | Where a long dictation gets its text. As you speak, Talkies transcribes it in pieces of about 24 seconds, or 12 on a slower computer; a dictation shorter than that is transcribed once, in one go. `"whole"` transcribes a longer one again in one go once you let go, if that is expected to add under 0.3 seconds to the wait, and joins the pieces otherwise; the log says which. `"pieces"` always joins them. `"pauses"`, on Linux only, also transcribes everything said so far (up to 25 seconds) at each pause, so that the text is ready if you let go without saying more; it sends the speech model about twice as much audio, which costs battery. In a comparison on real dictations the whole had fewer word errors than the pieces, with Whisper and with Parakeet, counted against other models' transcripts and not a person's. Whisper and Parakeet only |
| `behavior.typing_wpm` | `40` | Your typing speed in words a minute (10 to 200; Settings or Insights). Insights' time saved is, for each dictation with a measured length, the time to type its words at this speed less the time it took to say, never below zero. Voice notes and meetings are not counted |
| `behavior.max_dictation_minutes` | `10` | A dictation stops and is transcribed after this long, with a countdown in its last 30 s, so a stuck key can't record forever (`0`: no limit; notes and meetings have none) |
| `behavior.meeting_detection` | `"notify"` | When a call starts, `"zoom_meet"` records Zoom and Google Meet and offers the rest, `"notify"` offers to record it, `"auto"` records it (and offers FaceTime), `"calendar"` records the calls the calendar has a meeting for and offers the rest (as `"notify"` without the calendar), `"off"` |
| `behavior.your_name` | `""` | What "You" in a write-up becomes when you share it (Settings, General). In what you read yourself, you stay "You" |
| `behavior.always_record` | `""` | Calls recorded by themselves whatever `meeting_detection` says, unless it is `"off"`: names with commas between, `"Zoom, Google Meet"`. FaceTime can't be one |
| `behavior.stop_with_call` | `true` | A meeting recording that is running when its detected call ends stops and is saved then, however it was started |
| `behavior.live_transcription` | `true` | Transcribes meetings and voice notes while they record |
| `behavior.separate_speakers` | `true` | Tells apart the people on a call after a meeting |
| `behavior.live_speakers` | `false` | With `separate_speakers` and Nemotron, labels the call's speakers during the meeting too |
| `behavior.speaker_separation` | `"auto"` | How: `"auto"` (Nemotron once downloaded, else classic), `"nemotron"`, or `"classic"` (pyannote segmentation and clustering) |
| `behavior.remember_voices` | `false` | Learns your voice from kept dictations and recognises people named on earlier calls. Independent of audio retention. |
| `behavior.search_by_meaning` | `false` | Ask your meetings also finds lines by what they mean, once its model is downloaded in Settings (EmbeddingGemma 2, 207 MB; see [Meetings](#meetings)) |
| `behavior.search_by_meaning_older` | `false` | Reads meetings from before the last 90 days for that too. Otherwise they are found by their words alone |
| `behavior.separate_channels` | `false` | Transcribes your microphone and the call each by itself (see [Meetings](#meetings)) |
| `behavior.adaptive_channels` | `false` | With `separate_channels` enabled, split only likely interruptions until echo is detected (beta) |
| `behavior.calendar_names` | `false` | Names meetings after the calendar event under way, offers its invitees as speaker names, and spells their names right in it |
| `behavior.calendar_source` | `"system"` | `"system"` (Calendar on macOS, GNOME Calendar on Linux) or `"ics"` |
| `behavior.calendar_ics` | `""` | For `"ics"`: an `https://` (or `webcal://`) iCal address, or an `.ics` file's path |
| `behavior.meeting_brief` | `false` | Earlier meetings' decisions and open action items before a meeting (needs `calendar_names`) |
| `behavior.meeting_reminder` | `true` | A minute before a meeting with a call link, Join opens it and records; as a meeting in person starts, an offer to record it (needs `calendar_names`) |
| `behavior.notes_provider` | `"local"` | Who writes up meetings and answers Ask about your meetings and a meeting's chat: `"local"`, `"claude-cli"` (Claude Code) or `"codex-cli"` (Codex); the CLIs send transcripts to Anthropic or OpenAI |
| `behavior.notes_model_url` | `""` | A local OpenAI-compatible server for write-ups; empty finds Ollama, LM Studio or llama-server |
| `behavior.notes_model` | `""` | The model on that server; empty uses its first |
| `behavior.notes_provider_model` | `""` | The subscription CLI's model (`"sonnet"`); empty uses its default |
| `behavior.transform_timeout_seconds` | `4.0` | How long a local model may take to rewrite a dictation (Rewrite by app, Polished) before it is pasted as spoken |
| `behavior.edit_provider` | `"local"` | Who edits text (Command Mode, transforms, Rewrite by app, Polished): `"local"`, `"claude-cli"` or `"codex-cli"`; the CLIs send that text to Anthropic or OpenAI. See [Who edits text](#who-edits-text) |
| `behavior.edit_provider_model` | `""` | The Claude Code or Codex model for editing; empty uses the CLI's default |
| `behavior.check_edits` | `true` | Paste your own words when a model's edit answers you, does what you said, or loses or changes a fact. See [Kept your words](#kept-your-words) |
| `behavior.cloud_edit_timeout_seconds` | `30.0` | How long Claude Code or Codex may take to rewrite a dictation before it is pasted as spoken |
| `behavior.hide_words_in_menu` | `false` | The menu bar's menu says how many words each of your last dictations has, not how it begins |
| `behavior.never_send` | `false` | Nothing leaves this computer, whatever else is chosen: see [What left this computer](#what-left-this-computer) |
| `behavior.left_retention_days` | `0` | Days a line stays in the record of what left, from when it was last added to; `0` keeps them all |
| `behavior.shadow_provider` | `""` | Another cleanup alongside: off (`""`), `"editor"`, `"local"`, `"claude"` or `"codex"`. See [Another cleanup alongside](#another-cleanup-alongside) |
| `behavior.shadow_model` | `""` | The editor's `.gguf` file, or the local server's or CLI's model; empty uses the provider's default |
| `behavior.shadow_llama_server` | `""` | Where `llama-server` is, when it isn't on PATH or in Homebrew's folder (config.toml only) |
| `behavior.cleanup_level` | `""` | `"none"`, `"light"`, `"standard"` or `"polished"` set the six cleanup switches; `"custom"` or empty follows them. See [Cleanup levels](#cleanup-levels) |
| `behavior.check_for_updates` | `false` | Asks GitHub once a day whether there is a newer Talkies. See [Updates](#updates) |
| `behavior.default_mode` | `"Everyday"` | The mode of a dictation nothing else chose one for. See [Modes](#modes), and `[modes]` for your own |
| `transcription.model` | `"auto"` | Cohere Nano 4-bit for English dictation where `auto_nano` lets it, else Parakeet TDT 0.6B v3 for English and 24 other European languages where it is installed (an install that still has v2 keeps it for English until v3 is downloaded), Whisper for English with a working NVIDIA GPU (`large-v3-turbo` if it has 6 GB of memory, otherwise `small.en`), otherwise Whisper `small`; or any faster-whisper model (`"whisper:small.en"`, `"large-v3-turbo"`), `"parakeet-tdt-0.6b-v2"`, or `"qwen3-asr-0.6b"` for Hindi and Hinglish ([Hindi and Hinglish](#hindi-and-hinglish)) |
| `transcription.offline` | `true` | Transcribing never contacts the network; the model downloads only when you ask |
| `transcription.device` | `"auto"` | Where Whisper runs: `"auto"` (CUDA where there is an NVIDIA driver), `"cpu"` or `"cuda"` |
| `transcription.compute_type` | `"auto"` | Whisper's precision: `"auto"` (int8 on the CPU, int8_float16 on CUDA), `"int8"`, `"float32"`, and on CUDA `"int8_float16"` or `"float16"` |
| `transcription.beam_size` | `1` | Whisper's decoding beam size (1 to 10); Parakeet doesn't use it |
| `transcription.vad_filter` | `true` | Whisper skips stretches without speech. Its voice detector misses some quiet and whispered speech; a fix waits on a guard against Whisper making up words in loud noise |
| `transcription.initial_prompt` | `""` | Words Whisper should expect; a "Glossary: ..." list is also spelled your way ([How dictionary spelling works](#how-dictionary-spelling-works)) |
| `transcription.model_idle_timeout_seconds` | `1800` | Keeps the model loaded this long after the last dictation (about 1 GB of memory on Linux, 2 GB on a Mac), then gives its memory back while Talkies goes on listening for the talk key; the next dictation records at once and waits for the model to load. `0` keeps it always. `-1` selects Adaptive, which releases after 5 idle minutes under memory pressure and 30 otherwise. `60`, the default of earlier versions, is read as `1800` |
| `transcription.cpu_threads` | `0` | CPU threads for transcription; `0` picks 4–8 by core count |
| `audio.recorder` | `"auto"` | `"auto"` (the ffmpeg program on Linux, Talkies' microphone helper on a Mac), `"ffmpeg"` or `"pyav"` |
| `audio.sample_rate`, `audio.channels` | `16000`, `1` | What dictations and notes record at; meetings are always stereo (you and the call) |

Set names and product vocabulary in `[replacements]` (the Dictionary page writes there too). A
phrase of more words is replaced before a shorter one, so "grafanna clout" can be Grafana Cloud where
"grafanna" is Grafana.
Transforms are under `[named_transforms]` (name = instruction) and their shortcuts under
`[transform_keys]` (name = keys); an empty `[named_transforms]` table means none.

The speech model downloads only when you ask: on Home, in setup or above everything else until it
is here (or in the Mac menu bar), `talkies download-model`, or `talkies setup` (or as it loads, if you turn off
**Never goes online to transcribe**). Once the download finishes, Talkies
uses the model at once, without a restart.

## Files and folders

| What | Where |
| --- | --- |
| Settings | `~/.config/talkies/config.toml` |
| Your write-up templates | `~/.config/talkies/templates.json` |
| Send-to destinations (addresses and keys, 0600) | `~/.config/talkies/destinations.json` |
| History database | `~/.local/state/talkies/history.sqlite3` |
| What was imported, for Remove | `~/.local/state/talkies/imports.json` |
| The record of what left this computer (0600, without the words) | `~/.local/state/talkies/left.sqlite3` |
| Dictation, note and meeting audio | `~/.local/share/talkies/` |
| Files being transcribed, until their sound is taken out | `~/.local/share/talkies/added-files/` |
| Voice notes (Markdown) | `~/.local/share/talkies/notes/` |
| Meeting transcripts (Markdown) | `~/.local/share/talkies/meetings/` |
| Speech and voice models | `~/.cache/huggingface/` |
| Qwen3-ASR's runtime (when you download it) | `~/.local/share/talkies/runtimes/qwen3-asr/` |
| Calendar address copy (when you use one) | `~/.local/state/talkies/calendar/` |
| Meeting chats; the empty folder each chat's CLI runs in | `~/.local/state/talkies/chats/`; `~/.local/state/talkies/chat-sessions/` |
| Names from the projects you allow (0600); the folders asked about | `~/.local/state/talkies/projects/`; `~/.local/state/talkies/project-folders.json` |
| Misspelled names and fixes you turned down (0600) | `~/.local/state/talkies/dictionary-offers.json` |
| Where you dragged the pill, per screen | `~/.local/state/talkies/pill-position` |
| How big the window's text is (Linux) | `~/.local/state/talkies/text-size` |
| How far setup got | `~/.local/state/talkies/setup.json` |
| Logs (macOS) | `~/Library/Logs/talkies/` |
| Logs (Linux) | `journalctl --user -u talkies.service` |
| Why the last start failed; when Talkies last looked at the clock | `~/.local/state/talkies/why-not.json`; `~/.local/state/talkies/last-seen.json` |

If the history database is damaged, Talkies begins a new one with every recording it can still read,
and says so. The old file stays beside it as `history.damaged-` and the date, with everything that was in it,
also what you delete from History later: delete it once you don't need it. Sound whose words were
lost comes back in History, private, to be transcribed again. A folder whose name was lost is there as
"Recovered folder" and a number, with what was in it. While the disk has no room for the
new one, nothing is changed: Talkies says how much it needs instead of starting.

The same paths are used on macOS and Linux. Cancelled dictations are saved in history so they can
be undone or corrected. Dictation audio is kept for 14 days by default, then pruned from history
rows; note and meeting audio is kept until you delete it, unless you
[choose otherwise](#what-talkies-keeps). Audio retained for recovery, including speech that
couldn’t be transcribed, stays until the recording itself is removed. When only delivery failed
and the words are complete, audio follows the usual retention rule.
Talkies' folders are private to your account (0700, files 0600). The window's data is served on
`127.0.0.1` only, and each request needs a key made at each launch (see
[architecture.md](architecture.md)).

## Back up and move to another computer

Three folders hold all that is yours, on a Mac and on Linux:

| Folder | What is in it |
| --- | --- |
| `~/.config/talkies` | Settings, dictionary, snippets, modes, write-up templates, send-to destinations |
| `~/.local/state/talkies` | History: every word, write-up, folder and to-do, and the meetings' chats |
| `~/.local/share/talkies` | Recordings, and the Markdown files of notes and meetings |

**To back up**, quit Talkies first, so that nothing is written meanwhile: **Quit Talkies** in the
menu bar on a Mac, `systemctl --user stop talkies.service` on Linux. Copy the three folders together,
as history says which recording belongs to which words. Then open Talkies again. In the third folder
`bin` and `runtimes` can be left out: Talkies makes the first itself, and offers the second as a
download again. Keep the copy somewhere safe: anybody who has it can read and hear
everything, and it holds the keys to your calendar and send-to destinations.

**To put it back**, or to move to a computer of the same kind: install Talkies there, quit it, and
put the three folders in place of those it made. Your home folder may have another name there: as it
starts, Talkies finds the recordings and notes that came with the history. The speech model
downloads again when you ask, or copy `~/.cache/huggingface` too. A Mac asks for its permissions
again.

**From a Mac to Linux or back**, the settings don't all mean the same:

1. On the old computer, choose **Settings › Privacy › Your things** and **Take everything out…**.
2. Quit Talkies on both, and copy the last two folders, history and recordings together, to the same
   place on the new one. Leave out `bin` and `runtimes`.
3. Open Talkies on the new computer, and take in `Words and settings.json` from the folder of step 1
   with **Bring things in from another computer** ([Your things](#your-things)). The talk key, the
   microphone and the permissions are chosen anew.

## Updates

**Settings → General → Updates** (also **Check for Updates…** in the menu, and
`talkies update` in a terminal) asks GitHub which releases there are and shows what changed.
Nothing asks by itself unless you turn on **Checks for updates once a day**, which is off. GitHub
then sees this computer's network address, as any website does; nothing about you or your
recordings is sent. Each look and each download is listed under **What left this computer**, and
**Never send anything** stops both.

When there is a newer Talkies, what comes next depends on how you installed it:

| Installed from | What Talkies does |
| --- | --- |
| The disk image (Mac) | Downloads the new one when you click, checks its checksum and that the same developer signed it, then installs it when you click again: Talkies quits and opens on the new version |
| The `.deb` (Ubuntu) | Downloads it and checks it against the checksum in the same GitHub release (it isn't signed), then gives you the `sudo apt install` command to run |
| Source or `uv tool` | Gives you the command to run |

On Ubuntu, Talkies restarts on the new version when you next open it. It never does while something
is being recorded, transcribed or written up: the window says that an update is waiting until then.

A download that can't be checked is refused, and Talkies says why. A disk image that isn't signed by
a registered developer can't update itself: download the new one from the release's page. One
download runs at a time: while the window is downloading, `talkies update` in a terminal says so and
leaves it alone, and the other way round.

In a terminal, `talkies update --check` only says whether there is one, and `--previews` counts
preview releases too.

## Uninstall

`talkies uninstall` takes Talkies out of your account: the background service or login item, the
keyboard shortcuts it added to GNOME, the app a source install built, and the helpers it made for
itself. `talkies uninstall --dry-run` only lists what would go and stay. It refuses while something
is being recorded or saved, and ends by naming the last step, which it can't do itself.
It names the AI assistants you connected, and offers to take Talkies out of their files too.

| Installed from | Last step |
| --- | --- |
| The disk image (Mac) | Drag Talkies from Applications to the Bin ([the command to run first](distribution.md#uninstalling-the-mac-app)) |
| The `.deb` (Ubuntu) | `sudo apt purge talkies` |
| Source or `uv tool` | `uv tool uninstall talkies-local` |

**Your own files stay**, and it lists them with their sizes: recordings, meetings and notes
(`~/.local/share/talkies`), history (`~/.local/state/talkies`), settings (`~/.config/talkies`), logs
on a Mac, and the speech models in `~/.cache/huggingface/hub`. To delete those as well, run
`talkies uninstall --delete-data` and type "delete my recordings" when it asks. It can't be undone.
Where one of these folders, or something in it, is a link, what it leads to goes too if it is plainly
Talkies' own. Anything else there stays, and you are told what and where it is.

## CLI reference

```bash
talkies toggle          # fallback start/stop dictation toggle
talkies start           # start dictation
talkies stop            # stop, transcribe, and paste/save
talkies cancel          # stop without pasting; keep the transcript in history
talkies undo            # paste the most recent cancelled dictation
talkies undo-paste      # undo the dictation just pasted (within 10 seconds, in the same app)
talkies note            # start/stop a voice note; save Markdown + audio (Ctrl+Super+N on GNOME)
talkies meeting         # start/stop mic + default speaker capture
talkies captions        # follow the meeting in two languages (--to French; see docs/captions.md)
talkies draft           # follow a voice note's words as you speak (--once; see docs/live-typing.md)
talkies pause           # pause a meeting, voice note or hands-free dictation: nothing is captured
talkies resume          # go on recording it
talkies cue             # hands-free in a mode with cue words: the next one (talkies cue back: the one before)
talkies context         # paste the meeting so far into the focused app (--copy, --print)
talkies ask claude      # open Claude (or chatgpt) with the meeting and a request (--preset)
talkies chat "question" # ask the meeting's chat (--meeting ID, --preset, --show, --clear, --yes)
talkies write-up        # write up the latest meeting (--template ID|NAME, --with local|claude|chatgpt)
talkies templates       # write-up templates: list, show, add, edit, duplicate, delete
talkies todos           # what is still to do, each with its id; done ID --note LINK | add TEXT --meeting ID --due DAY
talkies folders         # list, create (--rule), rename, rule, delete; move IDs --to FOLDER | --out
talkies private on      # keep the meeting being recorded (or one by id) away from assistants
talkies receipt ID      # what left this computer about one meeting, as Markdown (--include-private)
talkies clip ID FOLDER  # keep a passage's sound and words (--start S --end S; see docs/meeting-clips.md)
talkies visual          # a picture and what to do about it on one page (see docs/visual-context.md)
talkies collection      # write-ups you choose on one page: preview, create, refresh (see docs/collections.md)
talkies crm ID          # a meeting's CRM links (--deal, --contact, --company; see docs/crm.md)
talkies speakers        # the latest meeting's speakers (--name them-2=Priya, --again, --people)
talkies calendar        # whether the calendar can be read (--next: the next meeting's brief; --allow)
talkies command         # Command Mode: run, say what to do, run again
talkies mode NAME       # dictate next in a mode, such as Exact; no name lists them (--clear, --default)
talkies transform NAME  # rewrite the selected text with a transform; no name lists them
talkies reply "say yes"  # draft a reply to the text in --reference FILE (see docs/context-replies.md)
talkies format --latest # a dictation's final text, for a formatter of your own (see docs/formatters.md)
talkies read            # read the selected text aloud, or the last dictation; again stops it
talkies transcribe      # audio or video files to text, SRT, VTT or JSON
talkies inbox           # bring in recordings from a folder your phone syncs (see docs/recording-inbox.md)
talkies shared-words    # share words through a file: publish, follow, apply (see docs/shared-words.md)
talkies import          # another dictation app's words and transcripts (--apply, --undo)
talkies export-dictionary   # your dictionary and snippets as CSV or JSON
talkies import-wispr    # Wispr Flow's dictionary, and --history
talkies mcp             # MCP server for Claude Code, Codex, Claude Desktop (see docs/mcp.md)
talkies mcp --folder Atlas        # the same, with only what is in that folder
talkies mcp install claude-code   # connect it, after a yes (or claude-desktop, codex, cursor;
                        # --print, --remove, --yes)
talkies next-agent      # go to the coding agent that has waited longest, or the next one (not on Wayland)
talkies agent-waiting   # for a coding agent's hook: notify that it needs you (see docs/agent-loop.md)
talkies dashboard       # open the window (--no-open prints the URL)
talkies download-model  # download a speech model: auto, voices, or a model name
talkies export-benchmark   # list the dictations you corrected, with their sound
talkies benchmark       # compare speech models on them (see Compare models and benchmark your voice)
talkies compare-cloud   # score a test WAV locally, optionally against one speech API
talkies transcribe-cloud # explicitly send one external WAV to Cloudflare, Groq or AssemblyAI EU
talkies shadow export   # the other cleanup's versions of your dictations, as a file
talkies setup           # Linux: speech models, service and shortcuts for this user (the .deb runs it)
talkies install         # macOS: Talkies.app and its login item; Linux: the service and GNOME shortcut
talkies build-app       # macOS: build Talkies.app only
talkies app             # macOS: the menu bar app (opening Talkies does this)
talkies tray            # Linux: the icon in the top bar (its service does this)
talkies status          # whether Talkies is running, and recording
talkies history         # --search TEXT, --folder NAME|none, --mode dictation|note|meeting
talkies doctor          # what Talkies needs and what went wrong lately; --report FILE writes it to a
                        # file for support, without a word you said or a name: read it, then send it
talkies restart         # start Talkies again (Linux: --force, even while it is busy)
talkies update          # ask GitHub for a newer Talkies, and get it (--check, --yes, --previews)
talkies uninstall       # take Talkies out of this account; recordings stay (--dry-run, --delete-data)
```

Commands that only show something, such as `talkies status`, `talkies speakers` or
`talkies calendar`, never start Talkies. If it isn't running, they say so and exit with status 1.
So do `talkies stop` and `talkies cancel`, as there is nothing to end.

`talkies restart` changes nothing while Talkies is recording, transcribing or writing something up:
it says so and exits with status 1. Run it again when that is done. To restart it all the same, use
`talkies restart --force` on Linux, or quit Talkies from its menu and open it again on a Mac. A
recording ends there; its audio is kept.


### Meeting chapters

In a saved meeting’s Transcript tab, expand **Chapters** to skim suggested topics.
Choose a chapter’s timestamp to listen from its beginning. Decisions and open actions
with a matching passage appear underneath, with their own source timestamps. Without
an audio file the index still reads as text. **Find in this meeting** locates the words
used for a title in the transcript.

Chapter titles quote the transcript. Boundaries follow topic cues, silences or changes
in vocabulary, with a new section at about four minutes in a continuous discussion.
They are navigation suggestions. Check the linked passage before acting on an item.
Outcomes inferred from speech without a write-up say **unconfirmed**. A stale write-up
contributes no outcomes. Chapters are rebuilt locally when you open the meeting and
never sent to a writing provider. Replacing the transcript without valid word times
removes the index. Deleting the meeting removes its source.

Connected assistants can use `get_chapters` to read the same index, optionally filtered
by words in its titles or linked outcomes. Private, discarded and inaccessible meetings
remain unavailable to them.
