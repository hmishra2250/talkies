<p align="center">
  <img src="src/talkies/assets/icon-1024.png" width="96" height="96" alt="Talkies icon">
</p>

<h1 align="center">Talkies</h1>

<p align="center">
  <b>Hold a key, speak, let go: your words are typed where the cursor is.</b><br>
  Dictation, voice notes and meeting transcripts for macOS and Linux, transcribed on your own computer.
</p>

<p align="center">
  <a href="https://github.com/hmishra2250/talkies/actions/workflows/ci.yml"><img src="https://github.com/hmishra2250/talkies/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-MIT-blue" alt="MIT licence"></a>
  <img src="https://img.shields.io/badge/platforms-macOS%2014%2B%20%7C%20Linux%20(GNOME)-lightgrey" alt="macOS 14+ and Linux on GNOME">
</p>

<p align="center">
  <a href="https://github.com/hmishra2250/talkies/releases/download/v0.1.0-preview.2/Talkies-demo.mp4">Watch the 26-second demo</a> ·
  <a href="#install">Install</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#guides">Guides</a> ·
  <a href="#privacy">Privacy</a> ·
  <a href="#speech-models">Speech models</a> ·
  <a href="#faq">FAQ</a>
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/home-dark.png">
  <img src="docs/images/home.png" alt="The Talkies window's Home page: One thing due today, a dictation to try again, the call that just ended with Name the voices, open to-dos that play where they were said, and the last dictations, each copied with a number key.">
</picture>

<sub>Every screenshot here comes from a demo profile with invented people, meetings and words.</sub>

## Why Talkies

- **On your computer.** Speech is transcribed locally with NVIDIA's Parakeet (through
  [`parakeet-mlx`](https://github.com/senstella/parakeet-mlx) on Apple Silicon and
  [`onnx-asr`](https://github.com/istupakov/onnx-asr) on Linux) or Whisper (through
  [`faster-whisper`](https://github.com/SYSTRAN/faster-whisper)). After the speech model is
  downloaded once, transcribing never touches the network.
- **No account, no telemetry.** History, audio and notes are files and a SQLite database in
  your home folder. Anything that leaves the computer leaves only because you chose it; see
  [Privacy](#privacy).
- **Mac and Linux, one app.** A menu bar app with its own window on macOS; a background service
  with a GTK window (or your browser) on Ubuntu and Debian with GNOME, on Xorg or Wayland. The
  same pages on both.
- **Made for talking to coding agents.** In a project you allow, "auth provider dot tsx" is written
  `AuthProvider.tsx`, as that project spells it, in a terminal as well as in an editor. "Port eighty
  eighty" is port 8080. The Exact mode writes "dash dash dry run" as `--dry-run` and leaves out
  nothing but "um" and "uh". Copy a line while you talk and it goes in below your words; think aloud
  for two minutes, and [look it over](docs/guide.md#look-it-over) before the agent gets it. ⌃⌘J goes
  to the agent that has waited longest for you. An assistant such as Claude Code can read your
  dictations, voice notes and meetings through [MCP](docs/mcp.md), if you connect it.
- **You can hear that it's true.** Every decision and to-do in a write-up plays the moment it rests
  on, and one nothing was found for says so. The recording of a meeting stays on your computer until
  you delete it, unless you choose a shorter time, so you can play any line again.
- **A failed transcription keeps the recording.** It waits in History with its sound: press **Try
  again**.
- **Music keeps its quality.** With **Automatic**, the choice on a new install, Talkies listens
  through the computer's own microphone rather than a Bluetooth headset's, which would make
  everything you hear sound like a phone call.
- **More than dictation.** Voice notes, meetings with who-said-what, questions answered from your
  past meetings, write-ups, a personal dictionary, and per-app styles.

## Features

<table>
<tr>
<td width="50%" valign="top">

### History

Search everything you said, replay it, fix a word, copy it again, all from the keyboard. Search
takes words in any order, other forms of them ("pricing" finds "price") and plain days
("tuesday"). ⌘K finds a recording, a setting or a command from any page, and on a Mac ⌃⌘K does so
from any app. ⌘Z takes back what you did.

Narrow the list by date, app or folder. [Pin an original](docs/guide.md#pinned-recordings)
to Home to reopen it or copy its current text. A missed paste can be recovered from Home. [Check details](docs/guide.md#check-details)
highlights addresses, numbers and code in context. Hear a matching passage, fix the selected
words or copy a formatted version while keeping the original.

</td>
<td width="50%" valign="top">

### Meetings with speakers

Record a Zoom, Teams or Meet call. No bot joins it, and Talkies doesn't upload the recording. Tell
people that you are recording. The transcript appears live; afterwards the people on the call are
told apart by voice, on this computer, and you name them. With their permission you can turn on
**Remember voices across meetings**: somebody you named is then recognised in later calls, and in
recordings you add as files. The words light up as you listen, and each voice has its own lane. If
you turn it on, your calendar names the meeting, offers to join and record it a minute before, and
briefs you beforehand on earlier decisions and open to-dos.

</td>
</tr>
<tr>
<td><img src="docs/images/history.png" alt="History: today's dictations on the left with the icons of the apps they went to; on the right a prompt for a coding agent under the headings Goal, What I see, Leave alone and Done when, a player, and Copy, Fix a word, Play and Discard."></td>
<td><img src="docs/images/meeting-speakers.png" alt="A recorded call's transcript page: Who are these? with a line to play and a name field for each of three voices, It's Ines Duarte offered for the one who introduced themselves, and a timeline of who spoke when."></td>
</tr>
<tr>
<td valign="top">

### Write-ups

A summary, decisions and to-dos from a template (general, standup, 1:1, interview, customer call,
or one you write), by a model on your computer, or by Claude Code or Codex if you choose them.
Press a line to hear where it was said. To-dos know whose they are and when they are due ("by
Thursday"). **Share** shows the notes as the other person will read them: copy, email, or a PDF on a
Mac. A line that nothing said in the meeting supports is marked **No source found**, for you alone,
so you can leave it out.

</td>
<td valign="top">

### Ask about your meetings

Ask a question in plain words. Talkies finds the meetings that bear on it and answers with
citations you can click to open each meeting. Or chat with one meeting, during the call or after:
it remembers what you asked.

</td>
</tr>
<tr>
<td><img src="docs/images/meeting-notes.png" alt="A meeting's notes: In short, Decisions and Action items written by a local model, a line the user typed kept above them with the moment it was said, and No source beside a line nothing was found for."></td>
<td><img src="docs/images/ask-meetings.png" alt="The Meetings page: the question What did we decide about single sign-on? answered in two sentences that link to 1:00 and 1:05 of the meeting, those two lines quoted below, then folders and past meetings."></td>
</tr>
<tr>
<td valign="top">

### Dictionary

Names and terms spelled your way: "post gress" becomes PostgreSQL, and a name close to one of
yours is fixed. Hold Shift with the talk key and say the right word: only that is changed. Fix a
misheard name where you dictated it, and Talkies offers to add it. Turn a reviewed dictation
or voice note into a [snippet](docs/guide.md#snippets). Say the phrase to reuse it, or find
**Copy a snippet** from the keyboard. **Adapt a copy** lets you change a name or date for
one reply while keeping your saved phrase intact.

</td>
<td valign="top">

### Insights

The name it keeps getting wrong, with a button to put it right. Then your words by day, week or
month, where you dictate and how long typing would take at the speed you set. Review your
latest day and see which dictations had delivery problems. Calculated from local History.

</td>
</tr>
<tr>
<td><img src="docs/images/dictionary.png" alt="The Dictionary page: a field to add a word or a name, words such as kubectl, Postgres and Tomasz with what Talkies hears instead and how often each was used, and three snippets below."></td>
<td><img src="docs/images/insights.png" alt="The Insights page for a month: It keeps getting Tomasz wrong, with a button to always write it right, 9,303 words and the time that typing would have taken, a words-per-day chart, and words by app."></td>
</tr>
<tr>
<td valign="top">

### Voice notes

Press a shortcut, think out loud, press it again. The note is kept as Markdown and audio, and
never pasted anywhere. The list is on the left and the note beside it: read it as you said it,
tidied, as a list, a message, or a prompt for an agent. Return to a longer recording in the
same window and choose [Resume](docs/guide.md#resume-listening) to pick up where you paused.

</td>
<td valign="top">

### Settings

Nine panes in plain words, and a search that knows other names for things ("um" finds how much to
clean up). Speech model, language and microphone; one cleanup level (None, Light, Standard,
Polished, or Custom for each switch); meetings and who writes them up; who edits text; your
calendar; how long words and audio are kept; style and rewrite by app. Every setting is here, and applies at
once, or from the next recording for the recorder and the speech model.

</td>
</tr>
<tr>
<td><img src="docs/images/voice-notes.png" alt="The Voice notes page: notes by day on the left; on the right one of them as said, with Tidy, List, Message and Prompt for an agent to choose from, and a player."></td>
<td><img src="docs/images/settings.png" alt="The Settings page: nine panes from General to Advanced with a search above them, and General open with help, setup, text size, background, your name and updates."></td>
</tr>
</table>

Also: **Your day**, **Your year** and **Your things** on [Home](docs/guide.md#home),
[cue words](docs/guide.md#cue-words) (speak through a short list, pasted under its headings),
[Command Mode](docs/guide.md#command-mode) (select text, press a key you choose, say what to do with it),
[transforms](docs/guide.md#transforms) (named rewrites on a shortcut, such as "Make it formal"),
[file transcription to text or subtitles](docs/guide.md#transcribe-files),
[import from Superwhisper, Wispr Flow and four other apps](docs/guide.md#coming-from-another-app),
[model comparison on your own recordings](docs/guide.md#compare-models-and-benchmark-your-voice),
and an [MCP server](docs/mcp.md) for Claude Desktop, Claude Code and other assistants.

For a client project, [choose its dictionary and websites in Modes](docs/workflows.md),
limit a Mac recording to the call app and export a short passage after the meeting.
The [workflow guide](docs/workflows.md) also covers bilingual captions, a phone recording
inbox, local 4-bit Nano and which tools currently need a terminal.

## Install

Talkies is free and open source (MIT). Install it from a clone of this repository, with the one
command for [macOS](#macos) or [Linux](#linux-ubuntu-2404-or-debian-13-and-newer-gnome) below.
Speech models download separately. You can also build a standalone macOS disk image or Linux package.

The [last published preview](https://github.com/hmishra2250/talkies/releases/tag/v0.1.0-preview.2)
is older than this page: it has no import from other apps, no modes and no `talkies update`.

| | From source | Self-contained package |
| --- | --- | --- |
| **macOS 14+** | `./scripts/install-macos.sh` | `scripts/package-macos.sh` builds `Talkies-<build>-arm64.dmg` (macOS 14.2+, Apple silicon) |
| **Ubuntu 24.04+ / Debian 13+ (GNOME)** | `./install.sh` | `scripts/package-linux.sh` builds `talkies_<build>_amd64.deb` |

`<build>` is the version and the commit it was built from, such as `0.1.0+412.g1a2b3c4d5`
(`scripts/build-id.sh`), so each build installs over the one before. `talkies --version` says
which build is installed.

### macOS

```bash
git clone https://github.com/hmishra2250/talkies.git && cd talkies && ./scripts/install-macos.sh
```

<p align="center"><img src="docs/images/mac-window.png" width="800" alt="The Talkies window on a Mac in dark mode, on its Meetings page: a question box for past meetings, buttons to ask Claude or ChatGPT about the last meeting, and four past meetings from Zoom, Google Meet and Teams."></p>

The installer installs Talkies as an isolated `uv tool`, downloads the speech models, builds
`~/Applications/Talkies.app`, adds a login item, and opens it. A microphone icon appears in the
menu bar and the Talkies window opens. It needs the Xcode Command Line Tools
(`xcode-select --install`). At its end it asks, for each of Claude Code, Claude Desktop, Codex and
Cursor on your Mac, whether to connect it to Talkies.

Talkies walks you through **Accessibility** for pasting and handling the talk key,
**Input Monitoring** if needed, and **Microphone** when you test it or record.
You approve access in macOS. If a permission stops working after an update, choose
**Fix access** in the Talkies window. The checklist lets you request it again or find the exact
copy of Talkies to add in System Settings. See the [macOS guide](docs/guide.md#macos).

### Linux (Ubuntu 24.04 or Debian 13 and newer, GNOME)

```bash
git clone https://github.com/hmishra2250/talkies.git && cd talkies && ./install.sh
```

If `git` isn't there yet: `sudo apt install git`. The installer adds missing audio and desktop
packages with `apt`, installs `uv` and Talkies, downloads the speech models, starts the
`talkies.service` user service and the top-bar icon (`talkies-tray.service`), registers the GNOME
fallback shortcut, runs `talkies doctor`, and offers to connect the AI assistants on this computer.

Both GNOME sessions work. On **Ubuntu on Xorg** nothing more is needed. On **Ubuntu** (Wayland, the
default), GNOME asks once to allow remote interaction so Talkies can paste: turn on **Allow Remote
Interaction**, then choose **Share**. The talk key needs you in the `input` group: `sudo usermod -aG
input $USER`, then log out and back in, or restart if that isn't enough (until then,
Ctrl+Super+Space starts and stops). Wayland support is new: whole dictations were tested in a
headless GNOME 46 session, not yet on a real Wayland login. Details: [Linux
guide](docs/guide.md#linux) and [docs/wayland.md](docs/wayland.md).

Talkies then lives in the top bar, at the right beside the other status icons, with the same menu
as on the Mac: start and stop dictation, voice notes and meetings, paste or copy the last
transcript, **Show Live Panel** (or `talkies dashboard --live-panel`) for the live transcript
and the meeting's chat in a small window, kept above other windows on X11 and, through Xwayland,
in GNOME's Wayland session, and **Open Talkies…** for the window. Ubuntu's GNOME shows it through
its AppIndicator extension, which is on by default. Plain GNOME without that extension shows no icon; open the
window from **Talkies** in the app grid or with `talkies dashboard` instead.

### Packages for teammates

`scripts/package-macos.sh` makes a disk image with its own Python (about 81 MB); the build is
signed ad hoc unless you have a Developer ID. `scripts/package-linux.sh` makes a `.deb` for
Ubuntu 24.04 on GNOME (about 79 MB) that installs with `sudo apt install ./talkies_*.deb`.
Neither bundles the speech model: it downloads on first run. See
[docs/distribution.md](docs/distribution.md).

## Quick start

1. **Follow the setup** on the Home page: the speech model, if the installer didn't download it
   (Parakeet v3 is about 1.3 GB on Apple Silicon, 2.2 GB where Cohere Nano comes with it, and
   670 MB on Linux), permissions, microphone, talk key and a first try. Every step can be skipped.
2. **Click into any text field, hold the talk key and speak.** On a Mac the key is **fn**; on
   Linux, **Right Ctrl** (change it under **Settings → Keys** or the Shortcuts page). Let go and
   the text is pasted.
3. **Hands-free:** **fn+Space** on a Mac, or double-tap the key on Linux; press the key again to
   finish. On a Mac, **Esc** cancels (`talkies cancel` anywhere); the transcript is kept in
   History.
4. **Voice note:** **fn+N** on a Mac, **Ctrl+Super+N** on GNOME.
5. **Meeting:** choose **Record a Meeting** in the menu bar or on the Meetings page. Ask everyone's
   consent first.

## Guides

Short versions here; the full reference is [docs/guide.md](docs/guide.md).

<details>
<summary><b>Dictation</b>: keys, spoken commands, lists, corrections</summary>

| Mac | Linux (GNOME) | Action |
| --- | --- | --- |
| Hold **fn** | Hold **Right Ctrl** | Push to talk: speak, release to paste |
| **fn+Space** | Double-tap the key | Hands-free; press the key to finish |
| **Esc** while recording | `talkies cancel` | Cancel: nothing pasted, kept in History |
| `talkies undo` | `talkies undo` | Paste the most recent cancelled dictation |
| **Control+Command+P** | | Pause a hands-free dictation, voice note or meeting; again to go on |
| **Control+Command+V** | | Paste the last transcript again; keep Control and Command down and tap **V** for the ones before it |
| **Control+Command+C** | | Copy the last transcript |
| | **Ctrl+Super+Space** | Fallback toggle: press, speak, press again |

- Say **"new line"**, **"new paragraph"**, or punctuation by name ("comma", "question mark",
  "open paren"). "The trial period" stays words.
- Say **"scratch that"** to take back the last sentence; "meet Tuesday, no, Wednesday" is written
  "meet Wednesday".
- End with **"press enter"** to paste and press Return.
- Turn on **spoken edits** in Settings, then say only **"change Tuesday to Wednesday"**, **"delete
  that"** or **"make that a list"** to edit the dictation you just pasted
  ([all of them](docs/guide.md#spoken-edits)). Not in Wayland apps yet.
- **"First, milk. Second, eggs."** or **"bullet point …"** becomes a list.
- **Names from your projects.** Dictating into a terminal or editor that works in a git repository,
  Talkies asks once whether it may use the names of that project's files, branches and packages,
  and then spells them its way. They stay on this computer
  ([how it works](docs/guide.md#names-from-your-projects)).
- "Um" and "uh" are left out; so are "you know", "I mean" and filler "like" in dictations and
  notes.
- A dictation stops after 10 minutes (`behavior.max_dictation_minutes`), with a countdown.

Fix a transcript in History with **Fix a word**. When the fix is a name or term that sounds like
what was heard, Talkies offers to add it to the dictionary; nothing is added without a click.
More: [Dictation reference](docs/guide.md#dictation).

</details>

<details>
<summary><b>Meetings</b>: record, name speakers, write up, keep private</summary>

- **Record** from the menu bar, the Meetings page or `talkies meeting`. Your microphone and what
  your speakers play are recorded (on macOS 14.2+ with a small built-in helper; otherwise a
  loopback device such as BlackHole). When Zoom, Teams, Meet in a browser or another call app
  starts using the microphone, Talkies offers to record it.
- **Pause** and go on with the button beside Stop, in the menu bar or tray, or with `talkies pause`
  and `talkies resume`. Paused, the microphone and the call's sound are closed, not muted, and the
  transcript says how long you were away.
- **Check sound** on the Meetings page to test the microphone and call audio separately.
  The meters listen for up to 20 seconds without saving audio. When starting from the
  window, review what will be recorded and copy a notice to share with participants.
  Talkies does not notify them for you.
- **Live transcript** on the Meetings page. The newest words are marked as a draft. You can
  see which model is listening and when Talkies is finishing the transcript.
- **Review a passage** from the menu beside a saved paragraph. Listen again, check a sentence
  break or compare a local suggestion with the saved words. Correct the speaker on one line.
  **Apply correction** saves your change. Speaker analysis respects a speaker you assigned.
  If you replace a saved meeting transcript, History can restore up to five earlier versions
  with their timing and speaker labels.
- **Check a decision or to-do** against its source. Play the timed words and use **Hear
  context** to hear the lead-in when available.
- **Keep more interruptions** on a two-track call. In Settings → Meetings, enable separate
  transcription and **Only during interruptions (beta)**. It falls back to mixed audio on
  detected echo. [Simulations and limits](docs/meetings.md#interruptions-and-echo).
- **Remove sensitive words** from a saved meeting after reviewing an exact-match preview.
  Permanent removal also deletes the entire linked recording, Markdown file and related
  notes and chat. Check [the full scope and exceptions](docs/guide.md#meetings) first.
- **Who said what.** Lines are "You" or "Them" by the louder channel while recording. The people
  on the call are told apart by voice on this computer and shown as Speaker 1, Speaker 2…: after
  the meeting, and with Nemotron and Settings' **Labels the speakers during the call**, in the
  live transcript too. **Remember voices across meetings** is off on new installations.
  If you turn it on after getting permission, Talkies learns your voice from kept dictations
  and can recognise people you name on the call. Audio retention choices leave this switch
  unchanged. You can forget saved profiles in Settings › Meetings.
- **Write up** a summary, decisions and action items from a template. A model on your computer
  (Ollama, LM Studio or llama-server, on `localhost` only) or Claude Code or Codex writes it and
  it is saved at the top of the meeting's Markdown note. The button **Claude** or **ChatGPT** opens
  that assistant with the transcript instead; the answer stays there.
- **Your own templates.** Settings › Meetings › Write-up templates: give a template a name, instructions
  and, if you like, the sections to use. Built-in templates can't be changed but can be
  duplicated and edited. Yours appear wherever you choose a template: the Meetings page, History,
  `talkies write-up --template` and MCP.
- **Rename a meeting** from its pane in History (**Rename**), so you can find it again.
- **Make private** and the meeting is never handed to an assistant: not through Ask, the paste
  shortcut, a cloud write-up, MCP or Send to. A write-up on your computer is still allowed.

More: [docs/meetings.md](docs/meetings.md) and the [Meetings guide](docs/guide.md#meetings).

</details>

<details>
<summary><b>Voice notes</b></summary>

**fn+N** (Mac), **Ctrl+Super+N** (GNOME), the Voice notes page, or `talkies note` start a note; the
same again saves it. Notes are transcribed live, never pasted, and saved as Markdown in
`~/.local/share/talkies/notes/` with their audio. Snippets and the dictionary apply. Notes can be
written up, paused and made private like meetings. The page lists them by title, with the one you
choose beside the list: its words and sound, **As said**, **Tidy**, **List**, **Message** or
**Prompt for an agent** (1 to 5; the last two need a model), and History's keys.

</details>

<details>
<summary><b>Ask</b>: about this meeting, or all of them</summary>

- **During a call:** ⌃⌘M (Ctrl+Super+M on GNOME) pastes the meeting so far into the app you're
  in. **Ask About This Meeting** in the menu bar, the Ask buttons in the window, or `talkies ask`
  open Claude or ChatGPT with the conversation and a request: catch me up, suggest a reply,
  explain terms, decisions and actions, draft a follow-up. Claude Desktop gets it prefilled;
  otherwise it is on the clipboard. Nothing is sent until you press Return.
- **Chat about one meeting:** the meeting's own chat, on the Meetings page during the call and
  after it, and on the meeting in History. It remembers what you asked: type a question (Return
  sends) or press a starter (catch me up, suggest a reply, ...). The model that writes up notes
  answers: Claude Code or Codex keep a session of the chat, so each question sends only what was
  said since the last one; a model on your computer is sent the chat each time. Thinking… shows
  the seconds, with Cancel; each answer has Copy; **Clear chat** deletes the chat and Claude
  Code's or Codex's copy of it. A private meeting's chat stays on this computer (a local model,
  or none). `talkies chat "question"` asks from the terminal.
- **Across past meetings:** type a question under **Ask about your meetings**. Talkies searches
  your meetings on this computer (ignoring case and accents), sends only the matching excerpts
  that fit the model's window, with room for its answer, to the model that writes up notes, and
  shows the answer with clickable citations. Private meetings are never searched.
  With a local model, nothing leaves the computer; with Claude Code or Codex, the excerpts go to
  Anthropic or OpenAI.

</details>

<details>
<summary><b>Folders</b>: file dictations, notes and meetings</summary>

- Make folders in Settings › Meetings › Folders, or from **New folder…** in an item's pane in History.
- Put an item in a folder from its pane. To move several, ⌘-click (Ctrl-click on Linux) or
  Shift-click them in the list.
- Filter History by folder, or by "Not in a folder", with the filter menu.
- A folder can have a rule: meetings whose title contains a phrase go into it when they are saved
  or renamed. A meeting already in a folder stays where it is.
- `talkies folders` and `talkies history --folder` do the same from the terminal; MCP can list
  folders and search within one.

</details>

<details>
<summary><b>Send to other tools</b>: a webhook, Slack or Notion</summary>

Add a destination in Settings › Connections › Send to other tools:

- **Webhook**: Talkies posts JSON to the address (Zapier Catch Hook, Make custom webhook, n8n
  Webhook node, or your own server).
- **Slack**: an incoming-webhook address; Talkies posts one message to that channel.
- **Notion**: an integration key and the page (or database) to add pages under.

Then press **Share** (S) on a meeting or voice note, choose what goes in and **Send to…**, and
Talkies shows exactly what will be sent before you press Send. If it fails,
the pane says why in plain words and offers **Try again**. Each destination can also send by itself after each
write-up; that is off until you turn it on. Private items are never sent.

The webhook and Slack formats are tested against a local test server. **The Notion requests are
built from Notion's public API docs and unit-tested only; they have not been tried against
Notion itself.**

</details>

<details>
<summary><b>Style and rewrite by app</b></summary>

- **Style by app** (Settings › Rewriting › Style by app, or `[styles]`): messages (Slack, WhatsApp, Messages,
  Discord, Teams) are casual by default, without a final full stop; email, code and everything
  else are written as said. Styles: "as-said", "formal", "casual", "lowercase". An app can have
  its own.
- **Rewrite by app** (Settings › Rewriting › Rewrite by app, or `[transforms]`): save an instruction for an
  app, such as "Turn this into a short, friendly Slack message", and the model under **Edit text
  with** rewrites each dictation into that app before it is pasted. If it fails, takes too long
  (4 seconds for a local model, 30 for Claude Code or Codex), or you press Cancel on the pill,
  the dictation is pasted as spoken. History keeps what you said.

</details>

<details>
<summary><b>Modes</b>: a way to dictate for each kind of work</summary>

Three come ready: **Everyday** (what you chose in Settings), **Exact** (your words as said, but for
"um" and "uh": for commands and prompts) and **Polished** (a model smooths it). Give a mode apps or a shortcut, or
pick it for one dictation on the Modes page or with `talkies mode Exact`. Copy one to make your own,
with its own cleanup, shortcut and, if you like, a rewrite by a model. More:
[Modes](docs/guide.md#modes).

</details>

<details>
<summary><b>AI editing</b>: cleanup levels, transforms, and who edits</summary>

- **Cleanup** (Settings › Cleanup): **None** (as transcribed), **Light** (no "um" and "uh"; your
  spellings), **Standard** (also verbal tics, corrections and spoken lists; the default),
  **Polished** (Standard, then a model smooths each dictation), or **Custom** to set each switch.
  Only Polished uses a model.
- **Transforms** (Settings › Rewriting › Transforms): a name and an instruction, such as "Make it formal",
  with an optional shortcut. Select text and tap the shortcut to rewrite it in place; hold it and
  speak to dictate, then rewrite. Also in the menu bar or top-bar menu, and `talkies transform`.
  Three come ready: Fix grammar, Make it formal, Make it shorter. The rewrite replaces the
  selection only in the field and place you selected it; if you moved elsewhere meanwhile, it is
  left on the clipboard.
- **Edit text with** (Settings › Rewriting): who does Command Mode, transforms, a mode's rewrite,
  Rewrite by app and Polished. A model on your computer (Ollama or LM Studio) by default, or Claude
  Code or Codex on the plan you already pay for. Choosing one shows exactly what it sends and waits
  for you to confirm. The pill shows the edit working, with a Cancel button.

</details>

<details>
<summary><b>MCP</b>: let Claude or another assistant read your dictations, voice notes and meetings</summary>

`talkies mcp` is a [Model Context Protocol](https://modelcontextprotocol.io) server for Claude
Code, Codex, Claude Desktop and other clients: the live meeting (or only what is new since the
assistant last looked), recent meetings, transcripts with speaker names, your notes and
write-ups, search, and prompts such as "Catch me up". Meeting text is marked as data, not
instructions. It only reads, unless you turn on Settings › Connections › "Lets AI assistants rename
speakers, add notes, words and to-dos". Private meetings are left out. What a tool returns becomes part
of your conversation with that assistant. Connect one in setup, in Settings › Connections, or with
`talkies mcp install`. Setup: [docs/mcp.md](docs/mcp.md), also for
[one client's folder only](docs/guide.md#two-clients).

</details>

<details>
<summary><b>CLI</b></summary>

```bash
talkies toggle          # fallback start/stop dictation toggle
talkies start | stop    # start dictation; stop, transcribe, and paste
talkies cancel          # stop without pasting; keep the transcript in history
talkies pause | resume  # pause a meeting, voice note or hands-free dictation, and go on
talkies mode NAME       # dictate next in a mode, such as Exact (no name lists them)
talkies cue [back]      # hands-free in a mode with cue words: the next one, or the one before
talkies undo            # paste the most recent cancelled dictation
talkies note            # start/stop a voice note
talkies meeting         # start/stop a meeting (microphone + speakers)
talkies context         # paste the meeting so far into the focused app (--copy, --print)
talkies ask claude      # open Claude (or chatgpt) with the meeting and a request (--preset)
talkies chat "question" # ask the meeting's chat (--meeting ID, --preset, --show, --clear)
talkies write-up        # write up the latest meeting (--template, --with local|claude|chatgpt)
talkies templates       # your write-up templates: list, show, add, edit, duplicate, delete
talkies folders         # list, create, rename, rule, delete; move IDs --to FOLDER
talkies private on      # keep the meeting being recorded (or one by id) away from assistants
talkies speakers        # the latest meeting's speakers (--name them-2=Maya, --again, --people)
talkies command         # Command Mode: say what to do with the selected text
talkies transform NAME  # rewrite the selected text with a transform (no name lists them)
talkies transcribe F    # audio or video files to text, SRT or VTT
talkies import          # another dictation app's words and transcripts (--apply, --undo)
talkies mcp             # MCP server for Claude Code, Codex, Claude Desktop
talkies dashboard       # open the window (--no-open prints the address)
talkies tray            # the top-bar icon on Linux (normally talkies-tray.service runs it)
talkies download-model  # download a speech model (auto, voices, or a model name)
talkies update          # look for a newer Talkies, and get it (--check)
talkies uninstall       # take Talkies out; recordings stay (--dry-run)
talkies status | history | doctor | restart
```

Every command: [CLI reference](docs/guide.md#cli-reference).

</details>

## Privacy

| Stays on your computer | Leaves only when you choose it |
| --- | --- |
| Audio of dictations, notes and meetings | **Downloads**, only when you ask: the speech models and the ones that tell voices apart or find answers by meaning, from Hugging Face, the Qwen3-ASR and MLX runtimes from PyPI, and the [native Nano](docs/nano-local-fast.md) runtime from GitHub on Linux and Mac source installations (**Download the speech model** on Home or in the Mac menu bar, a model chosen in Settings, `talkies download-model`, or `talkies setup`). Nothing of yours is sent, not even a Hugging Face sign-in |
| Transcripts, history, notes, write-ups | **Ask Claude / ChatGPT:** opens the assistant with the meeting; nothing is sent until you press Return |
| Voiceprints of the people you name | **Claude Code or Codex for meeting notes** (Settings): **Write up** sends the meeting's transcript, **Ask about your meetings** sends the matching excerpts, and a meeting's **chat** sends its transcript, your notes and your questions, through that CLI to Anthropic or OpenAI. Talkies asks you to confirm when you choose it, and again before the first chat with each CLI. Claude Code (in `~/.claude/projects`) and Codex (in `~/.codex/sessions` and its session list) keep each chat in their own history on this computer until you clear it |
| What Talkies reads on screen for spelling names, and the field it re-reads to learn from your fixes (used once, never stored) | **MCP:** what an assistant reads through it becomes part of that conversation, and so does what you say when one asks you a question by voice (off by default) |
| Command Mode, transforms, a mode's rewrite, Rewrite by app and Polished, with a local model (on `localhost`) | **Claude Code or Codex for editing text** (Settings › Rewriting): the text you ask it to edit (the selection and your spoken instruction in Command Mode, the selection or dictation for a transform, dictations into apps you set a rewrite for, dictations in a mode with a rewrite, and every dictation at the Polished level), with its instruction, goes through that CLI to Anthropic or OpenAI, as does what you said when you press Rewrite again in History. No audio, meetings or other history. Off by default; Talkies asks you to confirm |
| The record of what left this computer: where to, when and how many words, never the words | **Claude or Codex for another cleanup alongside** (Settings › Cleanup › Try another cleanup alongside, off by default): the text of every dictation that isn't private, after it is pasted, to Anthropic or OpenAI. Talkies asks you to confirm |
| Your templates and folders | **Send to** a webhook, Slack or Notion: only what you choose, when you press Send, or after a write-up you ask for, for a destination you set to do that (off by default) |
| Your calendar's events, read through Calendar (macOS) or GNOME Calendar (Linux) when you turn it on | **Calendar address** (Settings › Connections › Calendar, off by default): Talkies fetches the iCal address you enter; nothing is sent |
| | **Email** in Share opens a new message in your mail program with the notes in it. Talkies doesn't send it: you do. Never for a private one |
| | **Join** on a meeting's reminder opens its call link in your browser or its app |
| | **[Optional speech APIs](docs/compare-cloud.md)** in Terminal can transcribe or compare one external WAV. You choose Cloudflare, Groq or AssemblyAI EU for each file and provide your own credentials. The reference stays here. You may be charged and the provider may retain data |
| | **Updates** (Settings › General › Updates, or `talkies update`): asks GitHub which releases there are, when you press it, or once a day if you turn that on (off by default). Nothing about you is sent; GitHub sees your internet address, as any website does |

- **See what left.** Settings › Privacy lists every time your words were sent, handed to another
  app or read by an assistant: where, why, how many words and which meeting or dictation. Talkies
  writes the line first, and if it can't, it doesn't send. The record is kept until you clear it,
  or for a time you choose, and it says since when it counts. It can't see what an assistant does
  next. See the [guide](docs/guide.md#what-left-this-computer).
- **Never send anything**, in the same place, is one switch that stops all of the right-hand
  column, downloads too. Dictation works as before.
- **Private meetings and notes are never sent**, by any of the routes above.
- **Send-to addresses and keys** (a Slack webhook address and a Notion key let anyone holding
  them post) are kept in `~/.config/talkies/destinations.json`, readable by your account only
  (0600), not in the macOS Keychain. The window is told only where each one sends, and they are
  taken out of logs and error messages.
- **No telemetry, no account.** Transcribing never contacts the network
  (`transcription.offline`, on by default). When Talkies runs Claude Code or Codex, it turns off
  their usage reports and update checks.
- **The window's data is behind a key.** The dashboard binds to `127.0.0.1` only, and every API
  request needs a key made at each launch and stored readable by your account only. Other user
  accounts can't read your transcripts through it.
- **Your folders are private.** Talkies runs with umask 077 and, when the service starts, makes its
  folders 0700 and their files 0600, repairing what older versions left readable.
- **How long things are kept.** Saved dictation audio expires after 14 days by default; voice note
  and meeting audio is kept until you delete it. Settings › Privacy › Recordings changes both, with
  one choice for everything or a switch and a time for each. The words stay until you delete them,
  or, if you choose it there, dictations are deleted whole after a day, a week, a month or longer,
  except those in a folder.
  If transcription fails or returns no text, Talkies keeps the recording locally for retry even
  when normal audio retention is off. Delete the item to remove the recording.
- **Recover a recording.** Open History › Needs a look, listen, then press **Try again**.
  A successful retry updates the same item without pasting. A failed retry keeps the earlier text.
  The line over the list narrows it to sound without text, quiet audio, or errors. The quiet
  label means the peak was below −40 dBFS. Sound can include background noise. A capture with
  no audio frames has nothing to replay and is logged as `empty_capture`. History › No audio
  captured lists these attempts after 2.5 seconds, or sooner if they have typed notes or chat.
  Capture IDs in the daemon log link start and stop events to the saved duration, byte count,
  recognized and cleaned word counts and History ID when available. These diagnostics omit speech
  content. Failed recordings also report their signal levels when measurable.
- **Reading the screen.** Names are read from the window you dictate into through Accessibility
  (macOS) or AT-SPI (Linux). On a Mac, **Reads the screen when an app shows no text** (off by
  default) reads an app's window from its pixels with Apple's Vision when Accessibility gives
  nothing; it needs Screen Recording, and the picture is never kept.
- **Meetings record other people.** Ask for their consent first.

Where everything lives: [Files and folders](docs/guide.md#files-and-folders).

## Speech models

Dictation uses **Parakeet TDT 0.6B v3**: on a Mac on the GPU (MLX), on Linux on the processor in
8-bit weights (ONNX Runtime). On Linux with an NVIDIA GPU, English uses **Whisper** on that instead:
large-v3-turbo if the GPU has 6 GB of memory, otherwise small.en. A new install on a Mac may use
**Cohere Nano** for English dictation ([when, and why](docs/guide.md#english-dictation-on-mac-and-linux)). Parakeet v3 on public
recordings, against human transcripts:

| | Mac (M5, 16 GB) | Linux laptop, on the processor |
| --- | --- | --- |
| Word errors, 373 clips of technical sentences and dictation | 8.9% | 11.1% |
| Word errors, 500 clips of ordinary speech, 100 of them Indian English | 4.2% | 5.5% |
| Word errors, four AMI meetings (1.7 hours), where people talk over each other | 33.8% | 41.7% |
| Time for a clip under 15 s, median of 76 timings | 0.13 s | 0.41 s |
| 95 of 100 of them took at most | 0.15 s | 0.49 s |

The times are the model's alone: 19 clips, each timed four times. The Linux ones used eight threads,
where Talkies uses four unless you choose more. The sets, the rules and other models are in the
[speech recognizer research record](docs/research/on-device-asr/README.md).

<details>
<summary>Notes on these numbers, memory, and other languages</summary>

- Linux makes more mistakes than the Mac because of the 8-bit weights: with the full ones, on the
  same clips, it was level (8.7% and 3.9%). Those are 2.6 GB on disk, not 0.7, and took 2.7 GB of
  memory, not 1.
- With an NVIDIA GPU, English goes to Whisper on it because that is faster: on a laptop with an RTX
  4070, `small.en` took 0.17 s against v3's 0.34 s on the processor for 5 s of speech, and 1.1 s
  against 3.5 s for a minute. On 36 dictations by one speaker, the author, it differed as often from
  Wispr Flow's text of them (9.8% of the words against 9.9%). With 6 GB of memory on the GPU it is
  `large-v3-turbo`: on 476 public clips with human transcripts, there on the same GPU, it got 13.3%
  of the words wrong and `small.en` 15.5%, and on the 100 of them in Indian English 14.9% against
  21.3%. It takes about 0.14 s longer for 6 s of speech, and no longer for 20 s.
- On a Mac, v3 replaced v2 after the same 36 dictations: it differed from Wispr Flow's text in
  7.1% of the words, v2 in 9.3% and `small.en` in 9.8%, and v2 had cut one dictation to 8 of its 53
  words. That is agreement with another app, not a count of mistakes. On the public clips above, v2
  made fewer mistakes than v3 on the 373 (9.5% against 10.8%), about as many on the 500 (4.1%
  against 4.2%), and more on the Indian English among them (12.1% against 10.5%). That was before a
  fix to recordings over 25 s, which the table includes.
- v3 knows 25 European languages; v2 only English. Other European languages use v3 with or
  without a GPU, and other languages (or `language = ""`, any language) use Whisper `small`.
- For Hindi and Hinglish, Settings suggests Qwen3-ASR 0.6B. On a Mac, Whisper `small` made 98%
  word errors on the MUCS Hindi-English test set (80 clips) and Qwen3-ASR 54.5% (200 clips); on
  conversational Hinglish (CoSHE), 87% (10 clips) against 19.8% (40 clips). It is a download you
  choose: a Hindi setup from before keeps Whisper until you pick Qwen3-ASR.
- Over 48 short clips on a 10-core Mac, Whisper on the processor kept about eight cores busy and
  Parakeet v2 about two. Over 934 clips one after another, Parakeet v3 took at most 2.6 GB of memory
  on the Mac and 1 GB on Linux, and held 2 GB and 0.8 GB at the end. On the Mac it runs in the
  Talkies process; on Linux the speech model has a process of its own, which ends when the model
  has been idle for a while. None uses the CPU while idle.
- Meetings can use another model than dictation (Settings › Meetings › **Transcribe meetings
  with**): on Linux with a GPU, Whisper for quick dictation and Parakeet v3 for meetings. On three of the author's calls (52 minutes in all), Whisper `small.en` as recorded on
  Linux got 22.7% of the words wrong, and Parakeet v3 on the Mac 9.9%; these are scored against a
  consensus of recognizers, not human references, and v3 on Linux (ONNX) was not scored.
- An install from before v3 keeps dictating with v2 until v3 is downloaded; Home and the menu bar
  offer **Download the better speech model**, and Talkies moves to it between dictations without
  a restart.

</details>

Other measured results, each with its scope:

| What | Result | Measured on |
| --- | --- | --- |
| Dictionary spelling for Parakeet | word errors 6.8% → 5.8% (Parakeet v2) | 48 synthesized clips with 15 names and terms as the dictionary; over 2,453 real dictations in Wispr Flow it changed 11, each read and found right |
| Dictionary words checked against the sound (Mac) | listed words exactly right 54% → 70% | 160 sentences spoken by a Mac's voices, 40 words listed, Parakeet v3; 209 clips of people speaking were left as they were ([how](docs/benchmark.md#your-own-words)) |
| Names as shown on screen | restored 40 of 42 names, one wrong change | a synthetic test with one letter of a shown name changed; over 2,423 Wispr Flow dictations it changed one, of unclear benefit |
| Speaker separation, Nemotron (`speaker_separation = "auto"`) against the classic way, before Silero filled its gaps | diarization error 8.82% → 5.36% | six AMI meetings it was developed on (ES2004a–c, IS1009a–c); its settings were chosen on them |
| The same, on meetings not used for any choice | 10.93% → 9.01% | four other AMI meetings (TS3003a–d) |
| Silero listening in the gaps between Nemotron's turns (on) | missed speech 9.96% → 8.87%, diarization error 12.32% → 11.59%; 5.36% → 5.24% on the six above | four AMI meetings kept back for this check (EN2002a–d), run once; on them the classic way scores 23.35% |
| Transcribing your mic and the call separately (`behavior.separate_channels`, off) | words said over each other kept: 36% → 60%, at 1.58× the time | three excerpts of AMI meetings against human transcripts; over its 1.5× limit, so it stays off |
| File transcription | 30 minutes of speech in 32 s, at most 2.9 GB | one 30-minute M4A file, with Parakeet v2 on a 10-core Apple Silicon Mac |

Nemotron was trained on AMI's training and development sets, so AMI recordings may flatter it.
[Measure speech models on your own voice](docs/benchmark.md) or
[compare delivered transcripts across apps](docs/benchmark-products.md) using the same audio.

## Requirements and known limits

| | macOS | Linux |
| --- | --- | --- |
| System | macOS 14+ on Apple silicon (meetings' built-in system audio needs 14.2+). An Intel Mac can install from source, with libraries Talkies hasn't been tested with | Ubuntu or Debian with GNOME, on Xorg or Wayland (GNOME 46+; Wayland needs the `input` group for the hold key); PulseAudio or PipeWire |
| Memory and disk | About 2.6 GB free memory; 2.2 GB of disk for the models: Parakeet v3 (1.3 GB), Whisper `small.en` and the voice models; 0.9 GB more where Cohere Nano dictates | About 1.5 GB free memory; 2 GB of disk (3 GB with an NVIDIA GPU of 6 GB) |
| Speaker separation | Voice models about 30 MB, plus Nemotron about 400 MB (optional; skipped with `speaker_separation = "classic"`) | Same |
| GPU | Apple GPU through MLX | Optional NVIDIA GPU with cuBLAS for CUDA 12; falls back to the CPU without it |

Known limits:

- **Mobile is not supported. Wayland is GNOME only, and new:** the talk key reads the keyboards'
  device files (the `input` group), and pasting goes through GNOME's remote desktop portal,
  which asks once. On Sway, which has none, the words are put on the clipboard for you to paste
  (install `wl-clipboard`). KDE and Hyprland are untested. GNOME shortcuts have no key-up, so they
  act as toggles. See [docs/wayland.md](docs/wayland.md).
- **Meetings:** the microphone and output chosen when a meeting starts are the ones recorded.
  "You" and "Them" come from the louder channel while live; the labels people on the call get
  during it are replaced by a more careful pass after it. A reply of a word or two over someone
  else stays in their line. FaceTime calls are only offered, never recorded by themselves.
- **Calendar:** macOS reads Calendar's accounts through EventKit; Linux reads GNOME Calendar's
  through Evolution Data Server; both can use an iCal address or `.ics` file instead. The
  iCalendar reader covers common recurring rules and time zones, not all of them
  ([limits](docs/meetings.md#9-calendar-names-and-briefs-done)). The macOS permission prompt
  has not been tested in an installed app yet.
- **Cleanup in meetings:** meeting lines keep verbal tics, backtracking and spoken commands as
  said, but "um"/"uh" are dropped (if that switch is on) and your dictionary's spellings apply.
- **One text at a time:** you can dictate again while the last words are being transcribed; the
  texts are finished one after another, in the order you spoke them.
- **Settings:** every setting is in the window and applies without a restart. The recorder,
  sample rate and the speech model's compute settings (Settings › Advanced) apply between
  recordings, never during one: the next recording uses them, and the speech model reloads.
- **Screen reading from pixels (OCR) is Mac-only.** Linux reads windows through AT-SPI; apps
  that don't describe themselves there (some Electron apps without accessibility turned on) give
  no names.

## FAQ

<details>
<summary><b>Does anything I say go to the cloud?</b></summary>

Not unless you send it. Transcription is local. The exceptions are the ones you choose, listed in
[Privacy](#privacy): handing a meeting to Claude or ChatGPT, choosing Claude Code or Codex for
meeting notes, for editing text or for another cleanup alongside, sending notes to Slack, Notion or a
webhook, MCP and [optional speech APIs](docs/compare-cloud.md) for an external WAV.
Settings › Privacy shows each time it happened, and has one switch to stop all
of it.

</details>

<details>
<summary><b>I spoke and nothing appeared. Why?</b></summary>

Open **Help** (⌘K, "help"; on a Mac also in the Help menu). It looks at the microphone, the
permissions, the speech model and what became of your last dictation, and says which one it was and
what to do. Your words are in History unless it says otherwise. See
[Help](docs/guide.md#help-when-nothing-appears).

</details>

<details>
<summary><b>Does it work with AirPods or another Bluetooth headset?</b></summary>

You hear through the headset, and Talkies listens through the computer's own microphone, so that
music and calls keep their quality. To use the headset's microphone, choose it by name in Settings ›
Speech › Microphone. An install from before **Automatic** keeps the system's microphone until you
choose Automatic there ([how it chooses](docs/guide.md#which-microphone)).

</details>

<details>
<summary><b>Do I need a GPU?</b></summary>

No. Apple Silicon Macs use their GPU through MLX. On Linux, Parakeet runs on the CPU (on four
threads unless you choose more); an NVIDIA GPU with CUDA 12's cuBLAS is used for English with
Whisper when present.

</details>

<details>
<summary><b>Which languages?</b></summary>

English and 24 other European languages with Parakeet v3; Hindi, and Hindi mixed with English
(Hinglish), with Qwen3-ASR 0.6B; other languages with Whisper `small`. Pick one under
Settings › Speech › Language. Choosing Hindi offers Qwen3-ASR's download (about 3 GB with the PyTorch it
runs on); it writes Hindi words in Devanagari and English words in Latin letters. See
[Hindi and Hinglish](docs/guide.md#hindi-and-hinglish).

</details>

<details>
<summary><b>Can I keep using my Wispr Flow dictionary and history?</b></summary>

Yes: Settings › Connections › **Move from another app**, or `talkies import wispr`, reads a private copy of Wispr
Flow's local database. You see what would come over before anything changes, and can take it out
again. See [Coming from another app](docs/guide.md#coming-from-another-app).

</details>

<details>
<summary><b>Why isn't it in the Mac App Store?</b></summary>

The App Sandbox would block pasting into other apps and reading the focused field. See
[docs/distribution.md](docs/distribution.md#the-mac-app-store).

</details>

<details>
<summary><b>How do I uninstall?</b></summary>

See [Uninstall](docs/guide.md#uninstall).

</details>

## Contributing

```bash
uv sync --group dev
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

Start with [docs/architecture.md](docs/architecture.md) for how the pieces fit,
[docs/meetings.md](docs/meetings.md) for the meeting pipeline and its measurements,
[docs/design.md](docs/design.md) for the window's design, and
[docs/roadmap.md](docs/roadmap.md) for what's next. Claims about accuracy, speed or memory are
measured before they become defaults or appear here.

The [dictation editor research handbook](docs/research/dictation-editor/README.md) traces the
training decisions from a 40-paper review through the local experiments and their results.
The [speech recognizer research record](docs/research/on-device-asr/README.md) compares Parakeet v3 with Cohere Nano and explains the experimental Mac and Linux options. The [blind listening guide](docs/research/on-device-asr/search/LISTEN.md) covers local review and how to interpret its results. On a new install on a Mac with more than 8 GB of memory and uv, English dictation uses Cohere Nano 4-bit; Parakeet v3 does the rest.

## Licence

[MIT](LICENSE).
