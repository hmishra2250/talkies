# Talkies

[![CI](https://github.com/hmishra2250/talkies/actions/workflows/ci.yml/badge.svg)](https://github.com/hmishra2250/talkies/actions/workflows/ci.yml)

Talkies is a dictation tool for Linux and macOS. Hold a key, speak, and let go: Talkies transcribes
what you said on your own computer with NVIDIA's Parakeet model (through
[`parakeet-mlx`](https://github.com/senstella/parakeet-mlx) on Apple Silicon and
[`onnx-asr`](https://github.com/istupakov/onnx-asr) on Linux), or Whisper (through
[`faster-whisper`](https://github.com/SYSTRAN/faster-whisper)), and pastes the text where your cursor
is. It can also record voice notes and meetings (your microphone plus whatever your speakers play),
transcribe them live, hand the conversation to Claude or ChatGPT mid-call, write up notes, and
save everything as Markdown files (see [Meetings](#meetings)). Audio and transcripts stay in your home directory, and after the
speech model is downloaded once, nothing is sent over the network. A small dashboard lets you search
your history, replay audio, correct transcripts, and measure how accurately different models hear
your voice. On Linux it runs on Ubuntu and Debian in an X11 session and opens in your browser; on
macOS, Talkies is a menu bar app with its own window (see [macOS](#macos)). It uses an NVIDIA GPU
when one is available and the CPU otherwise.

## Requirements (Linux)

- **An X11 session.** Talkies listens for the hold key with `xinput` and pastes with `xdotool`,
  which only work under X11. Ubuntu's default GNOME session is Wayland on most machines; choose
  **Ubuntu on Xorg** on the login screen. Wayland is not supported yet: there the hold key and
  pasting do not work.
- **Ubuntu or Debian with GNOME**, and PulseAudio or PipeWire for audio. The installer adds the other
  system packages it needs with `apt`.
- **Python 3.11 or newer.** The installer uses `uv`, which downloads a suitable Python if needed.
- **About 1.5 GB of free memory** and 2 GB of disk for the speech models (Parakeet v3 and Whisper
  `small.en`, the fallback).
- **GPU (optional).** Talkies works on the CPU without any extra setup. To use an NVIDIA GPU you also
  need cuBLAS for CUDA 12, which `faster-whisper` uses (an RTX laptop ran it without cuDNN). The
  installer does not add it. If it is missing, or the GPU fails while transcribing, Talkies
  falls back to the CPU on its own. With
  a working GPU, English dictation uses Whisper `small.en` on it: faster than Parakeet on the CPU,
  with about as many mistakes (see [Speech models](#speech-models)).

The main dictation flow is press-and-hold with a configurable key:

1. Open the dashboard's **Settings → Hotkey** panel and select **Capture key press** (or choose
   another key). Press the desired key when prompted, then select **Save**.
2. Hold the selected key and speak; release it to transcribe and paste.
3. Double-tap the selected key to lock recording hands-free, then tap it again to stop.

Right Ctrl is the default, but some laptops have no physical Right Ctrl.
The X11 key map alone cannot tell which keys are actually present. Detection observes a real key
press and can capture a Copilot key even when it sends a key combination.

The installed GNOME shortcut, **Ctrl+Super+Space**, remains as a fallback toggle: press once to
start, speak, then press again to stop and paste.

## Install (Linux)

On Ubuntu or Debian, clone the repository and run the installer:

```bash
git clone https://github.com/hmishra2250/talkies.git && cd talkies && ./install.sh
```

For an existing checkout, run:

```bash
./install.sh
```

The installer:

1. Installs missing Ubuntu/Debian audio and X11 packages with `apt` when necessary.
2. Installs `uv` when it is missing.
3. Installs Talkies as an isolated `uv tool`.
4. Downloads the speech models once (Parakeet, and Whisper `small.en` as the fallback).
5. Installs and starts the `talkies.service` systemd user service.
6. Starts the top-bar icon (`talkies-tray.service`), which also starts at every login.
7. Registers the GNOME fallback shortcut, then runs `talkies doctor`.

System packages may require your `sudo` password. The Talkies daemon runs as your normal user.

### The top bar

Talkies puts its icon at the right of the top bar, beside the other status icons: three
waveform bars and a text caret, the mark of the Mac's menu bar icon. The bars turn aqua while
Talkies records, dim while it transcribes, and the whole mark dims when the daemon isn't
running. Click it for the Mac's menu: the status line (with the time while recording),
**Start Dictation** (or **Stop and Paste**), **Record Voice Note**, **Record Meeting**,
**Cancel Recording**, **Paste Meeting So Far**, **Ask About This Meeting**, **Paste Last
Transcript**, **Copy Last Transcript**, **Open Talkies…** (the window), **Shortcuts…**, and
**Quit Talkies**, which also stops the background service until the next login.

The icon is a StatusNotifierItem. Ubuntu's GNOME shows those through its **Ubuntu
AppIndicators** extension, which is on by default; KDE Plasma and most other desktops show them
too. Plain GNOME without the AppIndicator extension, and other desktops without
StatusNotifierItem support, show no icon. Talkies works the same without it: use the shortcuts,
`talkies dashboard`, or Talkies in the app grid. The icon runs as its own user service, so it
stays when the daemon restarts; `systemctl --user disable --now talkies-tray` turns it off and
`talkies tray` runs it by hand.

## macOS

On a Mac, Talkies is a menu bar app, **Talkies.app**. The same Python core runs underneath; the app
adds a menu bar icon and a window that shows the dashboard, so nothing opens in a browser.

### Requirements

- **macOS 13 (Ventura) or newer**, Apple silicon or Intel.
- **Xcode Command Line Tools** (`xcode-select --install`): the installer compiles Talkies.app's small
  launcher with `clang`.
- **Homebrew** for `ffmpeg` (the installer runs `brew install ffmpeg` when it is missing).
- **About 1.5 GB of free memory** and 3 GB of disk for the speech models (Parakeet v3, 2.5 GB, and
  Whisper `small.en`, the fallback).

### Install

```bash
git clone https://github.com/hmishra2250/talkies.git && cd talkies && ./scripts/install-macos.sh
```

The installer installs Talkies as an isolated `uv tool`, downloads the speech models, builds
`~/Applications/Talkies.app`, adds a login item that opens it when you log in, and opens it. A
microphone icon appears in the menu bar, and the Talkies window opens. Run
`talkies build-app` to rebuild only the app (it prints the path), and `talkies install` to rebuild
it and re-register the login item.

The Talkies window is a small SwiftUI app (`src/talkies/native/window.swift`), compiled on your Mac
with the Xcode Command Line Tools against the installed macOS SDK, so on macOS 26 it has Liquid
Glass: the floating sidebar, the toolbar and its controls. The pages inside it are the same web
pages the Linux window shows. It lives in `~/.local/share/talkies/bin/Talkies Window.app`,
outside Talkies.app, so building it never changes the app's signature or its permissions. Without
the developer tools, or with `TALKIES_WEB_WINDOW=1`, Talkies opens its own web-view window instead.

### Permissions

macOS asks for three permissions, each naming **Talkies**:

| Permission | Why | When it is asked |
| --- | --- | --- |
| **Input Monitoring** | hearing the hold key anywhere | when Talkies starts |
| **Accessibility** | pasting with Command+V, and swallowing Fn, Esc and the shortcuts below | when Talkies starts |
| **Microphone** | recording | on your first recording |

The menu bar menu lists each permission with a check mark; choose a missing one to open the right
pane of System Settings → Privacy & Security. After granting Input Monitoring or Accessibility, run
`talkies restart` (or quit and reopen Talkies). `talkies doctor` reports what the running app has.

### Keys

The defaults match Wispr Flow:

| Keys | Action |
| --- | --- |
| Hold **fn** | Push to talk: speak, release to paste |
| **fn+Space** | Hands-free: keep talking without holding anything; press **fn** to finish |
| **Esc** while recording | Cancel: nothing is pasted, the transcript is kept in history |
| **fn+N** | Record a voice note: it is never pasted, and is saved under Voice notes; press **fn** (or **fn+N**) to save it |
| **Control+Command+V** | Paste the last transcript again |
| **Control+Command+C** | Copy the last transcript |

A lone fn press goes to Talkies, not to macOS, so the emoji picker or dictation set under
System Settings → Keyboard → "Press 🌐 key to" does not open while you dictate. If you prefer
another key, choose **Right Option** or **Right Command** (with double-tap for hands-free) under
**Settings → Hotkey** in the Talkies window.

### The menu bar

The icon shows a microphone while idle, a filled red microphone while recording, and a waveform
while transcribing. The menu has **Start Dictation** (or **Stop and Paste**), **Record Voice Note**,
**Record Meeting** (named after a call Talkies noticed, such as **Record Zoom Meeting**),
**Cancel Recording**, **Paste Meeting So Far** (⌃⌘M), **Ask About This Meeting** (Claude or
ChatGPT, with a request), **Paste Last Transcript** (⌃⌘V), **Copy Last Transcript** (⌃⌘C),
**Open Talkies…** (the window: history, meetings, corrections, dictionary, hotkey settings),
the permission status, **Open at Login**, and **Quit Talkies**, which also stops the background
service. `talkies dashboard` opens the same window from a
terminal.

### Meetings on macOS

On macOS 14.2 and later, Talkies records what your speakers play itself, with a small helper that
`talkies install` builds (it needs Xcode or the Command Line Tools: `xcode-select --install`).
macOS asks once to allow **System Audio Recording** for Talkies; nothing about your audio setup
changes. On older macOS, or without the developer tools, install a loopback driver such as
[BlackHole](https://existential.audio/blackhole/) (`brew install blackhole-2ch`), create a
Multi-Output Device in Audio MIDI Setup that sends sound to both your speakers and BlackHole, and
select it as the output. `talkies doctor` says which one meetings use.

### Files and logs

Settings, history and recordings use the same paths as on Linux (`~/.config/talkies/`,
`~/.local/state/talkies/`, `~/.local/share/talkies/`). Logs are in `~/Library/Logs/talkies/`
(`app.log` and `daemon.log`). To uninstall, quit Talkies, then delete `~/Applications/Talkies.app`
and `~/Library/LaunchAgents/dev.talkies.login.plist`, and run `uv tool uninstall talkies-local`.

## Use

```bash
talkies toggle          # fallback start/stop dictation toggle
talkies start           # start dictation
talkies stop            # stop, transcribe, and paste/save
talkies cancel          # stop without pasting; keep the transcript in history
talkies undo            # paste the most recent cancelled dictation
talkies note            # start/stop a voice note; save Markdown + audio (Ctrl+Super+N on GNOME)
talkies meeting         # start/stop mic + default speaker capture
talkies context         # paste the meeting so far into the focused app (--copy, --print)
talkies ask claude      # open Claude (or chatgpt) with the meeting and a request (--preset)
talkies write-up        # write up the latest meeting (--template, --with local|claude|chatgpt)
talkies private on      # keep the meeting being recorded (or one by id) away from assistants
talkies speakers        # the latest meeting's speakers (--name them-2=Priya, --again, --people)
talkies mcp             # MCP server for Claude Desktop / Claude Code (see docs/mcp.md)
talkies dashboard       # open the localhost dashboard (--page shortcuts, …)
talkies tray            # the top-bar icon on Linux (normally talkies-tray.service runs it)
talkies status
talkies history
talkies doctor
```

The dashboard is served by the daemon on `http://127.0.0.1:8765/`. It shows words today and this
week, average words per minute, transcript counts, searchable history, retained audio playback,
status filters, correction editing, clipboard delivery, an editable replacement dictionary, and
hotkey capture and selection.
Use `talkies dashboard --no-open` to print the URL without opening a browser.

Voice notes are written to `~/.local/share/talkies/notes/`. Meeting transcripts are written to
`~/.local/share/talkies/meetings/`. History is stored at
`~/.local/state/talkies/history.sqlite3`.

## Command Mode

Select some text, run `talkies command` (bind it to a shortcut), say what to do with it ("make
this more formal", "turn this into bullet points", "translate to Spanish") and run it again: the
selection is replaced by the result. With nothing selected, the answer is typed where the cursor
is ("write a polite no to this invitation"). It needs a local model server, the one that writes
meeting notes: [Ollama](https://ollama.com) or LM Studio with any chat model (set
`behavior.notes_model` to pick one), so the text never leaves the computer. The recording is not
kept; History keeps the instruction and the result.

## Transcribe files

`talkies transcribe` turns audio or video files (WAV, MP3, M4A, MP4, MOV, MKV, WebM: anything
ffmpeg reads) into text or subtitles with the same local model, without the network:

```bash
talkies transcribe interview.m4a                 # text on stdout
talkies transcribe talk.mp4 -o talk.srt          # SRT subtitles (or .vtt, .json, .txt)
talkies transcribe *.mp3 -f vtt                  # several: writes each FILE.vtt beside it
talkies transcribe call.wav --model whisper:small.en
```

Text gets a new paragraph after a pause of two seconds. Subtitle cues are at most 6 seconds and
84 characters (two lines of 42), split at sentence ends, then commas, then evenly by words.
Fillers, replacements and dictionary spellings apply as in meetings; nothing else is reformatted.
On a 10-core Apple Silicon Mac with Parakeet, 30 minutes of speech took 32 s and at most 2.9 GB;
in a 3-minute test every cue fell inside the sentence it belongs to, starting within 0.2 s of it.
It runs in its own process, so dictation keeps working while a long file is transcribed.

## Coming from Wispr Flow

`talkies import-wispr` reads Wispr Flow's local database (read-only, without locking it; nothing
is sent anywhere) and brings over your dictionary: words become vocabulary and replacements stay
replacements. Add `--history` to copy your past dictations into History and Insights, so your
words, pace, time saved, top apps and streaks carry on where they were:

```bash
talkies import-wispr --history --dry-run   # what would change
talkies import-wispr --history
```

Each dictation keeps its time, app, length and the text Wispr delivered (your edit, if you made
one). Audio stays in Wispr. Run it again later and only new dictations are added. 2,423
dictations took 0.04 s.

## Cancel, undo, and corrections

`talkies cancel` stops the active recording, transcribes it, marks the item as `cancelled`, and
does not paste it. `talkies undo` restores the last cancelled dictation by pasting it into the
current target.

Corrections are made in the dashboard: select a history item, choose **Fix a Word**, and save.
When you fixed a name or term that sounds like what was heard ("Kriya" to Priya, "use effect"
to useEffect, "github" to GitHub), Talkies offers to add it to the dictionary, so it comes out
right next time. Nothing is added without a click. Everyday words ("their" to "they're"),
days and dates, numbers, case and punctuation, rewrites, and words the dictionary already fixes
are not suggested: run over 883 of Wispr Flow's own style edits it suggested one entry, and over
the benchmark's misheard terms it suggested only the right words.

The dashboard's **Copy for paste** action puts saved text on the clipboard; paste it into the
desired application. **Mark cancelled** and **Restore** change an item's history status. The
`talkies undo` command directly pastes the most recent cancelled dictation into the focused app.

**Compare Models** in History runs a kept recording through another installed speech model
(Parakeet v3, Whisper small.en, large-v3-turbo... whatever `talkies download-model` has fetched)
and shows its text beside what was written, differences marked. **Use This Version** saves it;
otherwise nothing changes. The second model loads beside the first, on its own thread, so
dictation keeps working, and it is let go after a minute and a half unused.

Corrected transcripts with retained audio can become benchmark pairs:

```bash
talkies export-benchmark ~/.local/share/talkies/benchmark/manifest.json
talkies benchmark ~/.local/share/talkies/benchmark/manifest.json --model small.en --output ~/.local/share/talkies/benchmark/report.json
```

`talkies benchmark` uses already-downloaded models by default. Add `--online` only when you want it
to download a missing model.

## Meetings

Talkies records meetings without a bot joining the call, and transcribes them on your computer
while they happen. Ask everyone's consent before you record them.

- **Recording.** Choose **Record Meeting** in the menu bar or on the Meetings page, or run
  `talkies meeting`. Your microphone is the left channel and the other side the right, so the
  transcript says who spoke: "You" or "Them". When Zoom, Teams, Meet in a browser or another
  call app starts using the microphone, Talkies offers to record it
  (`behavior.meeting_detection = "auto"` records it and stops when the call ends; `"off"`).
- **Who said what.** After a meeting, Talkies tells apart the people on the call by voice, on
  this computer, and labels their lines **Speaker 1**, **Speaker 2** and so on in History, the
  meeting's note and what Ask and write-ups hand to an assistant. It takes about a minute in
  the background after a typical meeting; one voice on the call stays "Them". Type a name for
  each in the meeting's **Speakers** list in History (or `talkies speakers --name
  them-2=Priya`), and every line, the note and the assistant's copy use it; giving two speakers
  the same name makes them one person. **Tell Apart Again** keeps the names. People you name
  are then recognised by voice in later meetings: a clear match is named for you ("Recognised
  by voice"), a likely one is offered ("It's Priya"). Voiceprints never leave this computer;
  Settings lists the people Talkies knows and can forget a voice (`talkies speakers
  --people`, `--forget Priya`; `behavior.remember_voices = false` turns it off). Turn it off with
  `behavior.separate_speakers = false` or the **Tell speakers apart** switch in Settings. The
  voice models (about 30 MB) come with `talkies download-model` during install.
- **Live transcript and notes.** The window's Meetings page shows the transcript as it arrives
  and a **My notes** box. Your notes are saved with the meeting.
- **Ask Claude or ChatGPT mid-call.** ⌃⌘M (Ctrl+Super+M on GNOME) pastes the meeting so far into
  the app you're in, such as a chat box. **Ask About This Meeting** in the menu bar, the Ask
  buttons in the window, or `talkies ask` open Claude or ChatGPT with the conversation and a
  request: catch me up, suggest a reply, explain terms, decisions and actions, or draft a
  follow-up. Claude Desktop gets it prefilled; otherwise it is on the clipboard. Nothing is sent
  until you press Return.
- **Write-ups.** **Write up** in History or on the Meetings page (or `talkies write-up`) turns
  the transcript and your notes into a summary, decisions and action items, from a template
  (general, standup, 1:1, interview, customer call). A model on your computer writes it when one
  is running (Ollama, LM Studio or llama-server, only ever on `localhost`); otherwise hand it to
  Claude or ChatGPT. The write-up is saved at the top of the meeting's Markdown note.
- **Private meetings.** Mark a meeting private (the switch in the window, or `talkies private`)
  and Talkies never hands it to an assistant: not through Ask, the paste shortcut, a Claude or
  ChatGPT write-up, or MCP.
- **AI assistants (MCP).** `talkies mcp` lets Claude Desktop, Claude Code and other MCP clients
  read the live meeting and your history, and offers prompts such as "Catch me up". See
  [docs/mcp.md](docs/mcp.md).

More detail, and what is planned: [docs/meetings.md](docs/meetings.md).

## Configure

Change the hold key in dashboard Settings; it applies immediately and is saved to
`~/.config/talkies/config.toml`. For other settings, edit that file and restart the service:

```bash
talkies restart    # systemctl --user restart talkies.service on Linux; the app's service on macOS
```

Useful defaults:

| Setting | Default | Meaning |
| --- | --- | --- |
| `behavior.hold_key` | `"Control_R"` (Linux), `"Fn"` (macOS) | X11 key name, captured keycode, or key combination for press-and-hold dictation |
| `behavior.hold_hotkey` | `true` | Enables the `xinput` hold listener when `DISPLAY` is set |
| `behavior.keep_dictation_audio` | `true` | Keeps dictation audio for correction, replay, and benchmarks |
| `behavior.dictation_audio_retention_days` | `14` | Prunes retained dictation audio after 14 days |
| `behavior.remove_fillers` | `true` | Drops um, uh, er and hmm (Whisper's own words stay in history as the raw text) |
| `behavior.backtrack` | `true` | "Scratch that" and "never mind" take back the last sentence; "at 2, actually 3" keeps only the correction (not in meetings) |
| `behavior.press_enter_command` | `true` | Ending a dictation with "press enter" pastes it and then presses Return |
| `behavior.remove_verbal_tics` | `true` | Leave out "you know", "I mean", filler "like", a stray "yeah" and words said twice, in dictations and notes (meetings stay verbatim). "like" stays where it means something: "feels like", "I like", "tools like Codex", "like 500". Measured against Wispr Flow's cleanup of 2,453 dictations: 94% of the words removed were ones it removed too |
| `behavior.spell_vocabulary` | `true` | Dictionary and glossary words are spelled your way when the transcript nearly has them |
| `behavior.context_awareness` | `true` | Names and terms in the app you dictate into (the text around the cursor, the window's title and what it shows, read through Accessibility on macOS when you start) are spelled as shown: "Kriya" becomes Priya when Priya is on screen, "git hub" GitHub. Read in the background, used for that dictation only, never stored or sent. Over 2,423 Wispr Flow dictations with the screen as Flow saw it, it changed one, and whether that change helped is unclear. In a synthetic test, where one letter of a name shown on screen was changed in the transcript, it restored 40 of 42 names and made one wrong change |
| `behavior.spoken_lists` | `true` | "First, milk. Second, eggs." (or "number one…", "one, … two, …") becomes a numbered list, and "bullet point …" a bulleted one |
| `behavior.mute_while_dictating` | `false` | Mutes the speakers while you dictate or record a note (not meetings), and unmutes them after, unless they were already muted |
| `behavior.sound_cues` | `false` | A short tone when a dictation or note starts (before the speakers are muted) and stops |
| `behavior.live_words` | `false` | The pill shows the words heard so far while you dictate; never logged or saved |
| `behavior.max_dictation_minutes` | `10` | A dictation stops and is transcribed after this long, with a countdown in its last 30 s, so a stuck key can't record forever (`0`: no limit; notes and meetings have none) |
| `behavior.meeting_detection` | `"notify"` | When a call starts: `"notify"` offers to record it, `"auto"` records it, `"off"` |
| `behavior.live_transcription` | `true` | Transcribes meetings and voice notes while they record |
| `behavior.notes_model_url` | `""` | A local OpenAI-compatible server for write-ups; empty finds Ollama, LM Studio or llama-server |
| `behavior.notes_model` | `""` | The model on that server; empty uses its first |
| `transcription.model` | `"auto"` | Parakeet TDT 0.6B v3 for English and 24 other European languages where it is installed (an install that still has v2 keeps it for English until v3 is downloaded), Whisper `small.en` for English with a working NVIDIA GPU, otherwise Whisper; or any faster-whisper model (`"whisper:small.en"`, `"large-v3-turbo"`), or `"parakeet-tdt-0.6b-v2"` |
| `transcription.beam_size` | `1` | Default dictation decoding beam size |
| `transcription.model_idle_timeout_seconds` | `1800` | Keeps the model loaded this long after the last dictation (about 1 GB of memory); `0` keeps it always |
| `transcription.cpu_threads` | `0` | CPU threads for transcription; `0` picks 4–8 by core count |

If the microphone delivers silence (muted, or the wrong input device) for 2.5 seconds, the pill
says "Microphone is silent" and a notification says where to look; it clears as soon as sound
arrives.

Dictations take a style from the app they go into (Settings › Style by app, or `[styles]`):
messages (Slack, WhatsApp, Messages, Discord, Teams) are casual by default, without a final
full stop, as people write in chat; email, code (terminals and editors) and everything else are
written as said. The styles are "as-said", "formal" (capitalised, ending in a full stop),
"casual" and "lowercase". An app can have its own: `"Slack" = "lowercase"` under `[styles]`.
Browsers count as "everything else", whatever the page. Snippets keep their own case.

The switches in Settings (pasting, removing fillers, corrections, "press enter", muting the
speakers, sound cues, keeping dictation audio) apply at once and are saved to `config.toml`.

Set names and product vocabulary in `[replacements]`. Say "new line" or "new paragraph" to control
layout, and punctuation by name where you want it: "comma", "period" (or "full stop"), "question
mark", "exclamation point", "colon", "semicolon", "open quote" / "close quote", "open paren" /
"close paren", "dot dot dot". "The trial period" and "a comma splice" stay words. End a dictation
with "press enter" (or "hit return") to paste it and press Return, for example to send a chat
message. Say "scratch that" to take back the sentence you just said, or correct yourself as you
go: "meet Tuesday, no, Wednesday" is written "meet Wednesday". Set `behavior.paste = false` for clipboard-only operation.

Say a list and it is written as one: "I need three things. First, milk. Second, eggs. Third,
bread." becomes a heading and a numbered list, and "Agenda, bullet point budget, bullet point
hiring" a bulleted one. The list starts at "first" (or "number one", or "one,") and the markers
must come in order; without punctuation around them it takes three items, so "I came first and
she came second" stays a sentence, as do "first of all" and "at first".

Snippets write saved text when you say a phrase: "my calendar link" becomes the link, "sign off"
your signature, line breaks included. Add them on the Dictionary page or in `[snippets]`:

```toml
[snippets]
"my calendar link" = "https://cal.com/you"
"sign off" = "Best,\nSam"
```

Case and punctuation in what you say don't matter, the longest phrase wins, and a dictation that
is only the phrase becomes only the text. Snippets apply to dictations and notes, not meetings.

To try another model, download it once and then change `transcription.model`:

```bash
talkies download-model distil-large-v3
```

### Speech models

The defaults were chosen from the measurements below: 36 dictations by one speaker, the author
(20 minutes, median 24 s), and synthesized clips of 5, 15 and 60 seconds. The references are
Wispr Flow's own transcripts of those dictations, not human corrections, so the word errors
measure agreement with Wispr. They are counted after fillers ("um", "uh") are taken out, as
Talkies does by default. Each model ran in a fresh process. One speaker and 36 clips is a small
sample: treat differences of a point or two as unsettled.

On the Mac, v3 disagreed least with the references, 7.05% against v2's 9.34%, but v2 was a little
faster. Much of that gap is one 23-second clip that v2 truncated (below); without it, v3 is at
7.15% and v2 at 7.89%. On Linux with a GPU, `small.en` is the fastest, but `large-v3-turbo`
made fewer errors.

On an Apple Silicon Mac (M5, 16 GB):

| Model | Word errors | Time, dictation under 15 s | Median dictation | Load |
| --- | --- | --- | --- | --- |
| Parakeet TDT 0.6B v3, GPU (MLX): **default** | **7.1%** | 0.16 s | 0.36 s | 1.2 s |
| Parakeet TDT 0.6B v2, GPU (MLX): the default before | 9.3% | 0.14 s | 0.31 s | 0.7 s |
| Whisper small.en, CPU (int8) | 9.8% | 0.98 s | 1.33 s | 0.6 s |

v2 also cut one 23-second dictation to 8 of its 53 words, and writes numbers in words ("forty-eight")
where v3 writes digits. v3 knows 25 European languages; v2 only English.

On a Linux laptop (RTX 4070 Laptop GPU, 28 threads), times for the 5, 15 and 60 s clips:

| Model | Word errors | 5 s | 15 s | 60 s |
| --- | --- | --- | --- | --- |
| Whisper small.en, GPU (CUDA): **default for English with a GPU** | 9.8% | 0.17 s | 0.31 s | 1.06 s |
| Whisper large-v3-turbo, GPU (CUDA) | 9.0% | 0.36 s | 0.45 s | 1.46 s |
| Parakeet TDT 0.6B v3, CPU (ONNX int8): **default without a GPU** | 9.9% | 0.34 s | 0.83 s | 3.53 s |
| Whisper small.en, CPU (int8) | 10.5% | 1.22 s | 1.43 s | 3.53 s |

Parakeet runs on the CPU on Linux (ONNX Runtime's CPU build, 8-bit weights). The same v3 made
7.1% word errors on the Mac and 9.9% here. What causes the gap was not measured: the runtime
(MLX against ONNX Runtime), the platform and the precision of the weights all differ. Other
European languages use v3 with or without a GPU, and other languages (or `language = ""`, any
language) use Whisper `small`.

Whisper on the CPU keeps about eight cores busy while it transcribes; Parakeet on the CPU about
two. Parakeet on the Mac holds about 1.3 GB idle and 2 GB at its peak; on the CPU (ONNX int8) about
1 GB. Each runs in the Talkies process (the recording pill is a second, 40 MB process), and none
uses the CPU while idle.

Parakeet takes no vocabulary prompt, so Talkies spells your words afterwards: the words in your
dictionary (a word on its own, or what a phrase is written as) and a "Glossary: ..." prompt such
as `talkies import-wispr` writes. Spacing and case are fixed wherever they occur ("PostgresQL",
"use effect" and "type script" become PostgreSQL, useEffect and TypeScript), except a word heard
all in lowercase, which may be a command. A name close to one of yours ("Jithub", "Kriya") is
fixed only when it is written as a name mid-sentence. On a benchmark of 48 synthesized clips this
took Parakeet v2's word errors from 6.8% to 5.8%; over 2,453 real dictations it changed 11
transcripts, all for the better. If Parakeet is not installed or not downloaded, Talkies uses
Whisper `small.en`. Set `transcription.model = "whisper:small.en"` to use Whisper anyway.

An install from before v3 keeps dictating with v2 until v3 is downloaded: the Home page and the
menu bar offer **Download the better speech model**, and Talkies moves to v3 once it is on disk
(from the window or `talkies download-model`), between dictations and without a restart.

## Privacy and files

- Dictation, note, and meeting audio stay under `~/.local/share/talkies/`.
- Dictation audio is retained for 14 days by default, then pruned from history rows.
- Cancelled dictations are saved in history so they can be undone or corrected.
- The dashboard only binds to localhost and rejects non-local hosts.
- Transcribing never contacts the network (`transcription.offline`, on by default). The one
  exception is downloading the speech model, and only when you ask for it: **Download the speech
  model** on the window's Home page (or in the Mac menu bar), `talkies download-model`, or
  `talkies setup`. Until it is downloaded, a dictation says "Download the speech model first"
  and opens the window at that step. Once the download finishes, Talkies uses the model at once,
  without a restart.
- No telemetry or cloud API exists in the application. A meeting goes to Claude or ChatGPT only
  when you ask, and a local write-up model must be on `localhost`.

## Privacy

Talkies is built for a computer that only you log in to. Three things to know:

- **The dashboard has no login.** Any program or user account on the same computer can open
  `http://127.0.0.1:8765/`, read every transcript, play retained audio, and stop the service. Run
  Talkies only on a computer where you are the only user.
- **The data folders are not locked down.** Audio, notes, meeting transcripts, and the history
  database are created with your default file permissions, so other accounts may be able to read
  them; only the control socket is always private to your account. Restrict the folders yourself:
  `chmod 700 ~/.local/share/talkies ~/.local/state/talkies ~/.config/talkies`.
- **Note and meeting audio is never pruned.** The 14-day retention applies only to dictation audio.
  To keep only the text, set `behavior.keep_note_audio = false` and
  `behavior.keep_meeting_audio = false`, or delete old files from `~/.local/share/talkies/`
  yourself. Meeting mode records other people's voices, so ask for their consent first.

## Limitations

- Talkies is verified on Linux/X11 and macOS 13+. Wayland and mobile are roadmap targets, not
  supported platforms.
- On Linux, the hold key listener uses `xinput test-xi2 --root` and `xmodmap`, so it needs an X11
  session.
- GNOME custom shortcuts do not expose key-up events; use **Ctrl+Super+Space** as a toggle
  fallback rather than a hold shortcut.
- Dictation is transcribed in pause-aligned chunks while you speak, so a long dictation is ready
  about a second after you stop (measured with recorded audio played in, not end to end from a
  real key release to the paste). With `behavior.live_words` (Settings, "Shows words as you
  speak"; off by default) the pill shows the last few words heard, about once a second; what
  is pasted is still the final transcription.
- Meeting mode captures the default microphone and default sink monitor selected at start time.
- "You" and "Them" come from the louder channel. The Settings switch "Transcribes your mic and the call
  separately" (`behavior.separate_channels`) transcribes your microphone and the call each by itself instead: more of two people
  talking at once is kept, but it takes about 1.6x the time. People in the room with you, on your
  microphone, are told apart from you after the meeting ("In the room") once Talkies knows
  your voice, which it learns from your kept dictation audio; without that they stay "You".
  The people on the call are told apart after the meeting, not while it is live. A line is split where the speaker changes (Parakeet times each word), but
  a reply of a word or two over someone else stays in their line. FaceTime calls aren't
  detected yet; record them from the menu bar.
- The daemon processes one stop/transcribe operation at a time.

## Development

```bash
uv sync --group dev
uv run pytest
uv run ruff check .
```

See [`docs/architecture.md`](docs/architecture.md) for component boundaries and the long-term
roadmap.
