# Architecture

## Runtime Path

```text
Ctrl+Super+Space -> talkies CLI -> Unix socket -> resident daemon
Configured hold key -> daemon xinput listener (X11) or /dev/input listener (Wayland) -> service

Talkies service
  -> ffmpeg/PulseAudio capture
  -> faster-whisper/CTranslate2
  -> SQLite history + retained audio + Markdown notes
  -> xclip + xdotool injection (X11), or the RemoteDesktop portal via wayland_helper.py (Wayland)
  -> localhost dashboard + overlay events
```

The CLI remains cheap enough for the GNOME fallback shortcut. The daemon owns recording state,
starts the X11 hold-key listener, starts the localhost dashboard, serves a `0600` Unix socket under
the Talkies runtime directory, and warms the speech model when recording starts.

Between the recorder's start and the microphone's first sound, `hearing.py` says what is true: the
pill reads "Listening", and the start sound plays, only when a sample that isn't zero is in the file.
`edges.py` watches the file for that, and for the end of the last word once the key is let go. No
microphone is opened before a recording asks for it.

What happens once the key is let go is in `finishing.py`, one stage after another: stop the recorder
(`stop_capture()`), then transcribe, clean, rewrite, save, paste, say so. `finish()` lists the rest in
order, with every way a recording can end early. A `CleanupProfile` (`cleanup.py`) holds every choice about the words, and
`choose_route()` alone decides where the text goes. `recording.py` has the state one recording
carries; `daemon.py` starts and watches it, and keeps the recorder, models, history and injector the
stages use.

Two locks in `daemon.py` let the next recording begin before the last one is pasted:

- `_capture_lock` is held while the recorder starts or stops, and for every change of `active`. The
  requests that start or end a recording need only this one.
- `_operation_lock` is held while a recording is finished, and by nearly every other request
  (settings, retry, undo, edits), which is refused with "Talkies is busy" when it is taken.
  `_take_operation()` refuses them too while a recording is being ended or waits for its turn: words
  already spoken never go to a model chosen after them. A setting that only stops something from
  leaving (`_only_keeps_here()`) takes neither lock and is never refused. It is saved first and what
  is being sent is stopped after; a CLI's run first makes itself known and then looks at the setting
  again before it is given the words, so one of the two always sees the other.

When both are needed the operation lock comes first: whoever holds the capture lock may try the
operation lock, never wait for it. `turns.py` has the one worker that finishes recordings, in the
order they were spoken. `_finishing` lists those recorded and not yet pasted and saved. What a
recording needs from Settings, and its speech model, are taken when the key is let go; a model is
replaced or closed only when nothing is recorded or in that list. `_between_recordings()` answers
that, and only tries both locks, since its callers may hold a model's lock that a starting recording
waits for. A request about one recording (its time limit, a call that ended, a note, "private") names
it, because another may have begun meanwhile. The pill belongs to the recording
under way, so everything else that wants to say something goes through `_say()`. `handle()` answers
the end of a recording once it is done; `begin()` is for callers that must not wait for that: the
keys, the time limit, call detection, the pill's Cancel, and the socket, whose loop has the next
request to read.

Making a meeting private and sending it somewhere take turns on `_privacy_lock`, which a send holds
while its request goes out: up to 20 seconds on a network that has gone away. Nothing the talk key
or a paste waits for may take it. A recording's row is written under `_saving_lock` instead
(`_put_in_history()`), which "private" takes too, inside the other, and no send ever holds.

Speech recognition runs offline after download. Native Nano uses an isolated Python
worker with a verified transcribe.cpp library. Its model and runtime have separate
integrity checks. The adaptive idle policy (`-1`) checks system memory at most once
every five seconds while idle. macOS warning or critical pressure and Linux
`MemAvailable` at or below 10% of `MemTotal` shorten the timeout to five minutes.
Missing pressure readings use 30 minutes. Fixed durations and Never skip the probe.

After
`transcription.model_idle_timeout_seconds` seconds of idle time the model's memory is given back
(`release_idle_model()`): a new, unloaded transcriber takes its place under both locks, and the old
one is closed after it, so a key pressed meanwhile starts recording at once. The daemon never replaces
or restarts its own process for this: it is the one listening for the talk key. Closing happens on a
thread of its own (`_close_apart()`), as it does for a model that another has replaced: the caller may
hold a lock the key waits for, or be the thread that answers commands.

Where MLX runs the model (Apple silicon), closing it returns nearly all of its memory. Elsewhere it
runs in a child process (`engine_process.py`), which ends with it: CUDA keeps half of its memory for
as long as the process that used it lives, and ONNX Runtime stops every Python thread, the key
listener's included, while it loads a model. `key_watch.py` logs any stretch in which nothing
listened for the key, or in which the whole process stood still.

A child that hangs is not waited for without end: loading has 180 s, and a transcription 60 s and ten
times the length of its audio. One that goes over is killed and the audio goes to a new child, once.
A model that MLX runs has no such limit.

## Platform Adapters

One Python core (`daemon.py`, `audio.py`, `transcriber.py`, `store.py`, `dashboard.py`, the web UI)
runs on both platforms. Only the edges differ, selected with `platform.IS_MACOS`:

| Concern | Linux | macOS |
| --- | --- | --- |
| Hold key, side button | `XInputHotkeyListener` (`xinput test-xi2`; `x11_keys.py` asks the X server what is still held and takes the button); on Wayland `EvdevHotkeyListener` (`evdev_keys.py`) | `MacHotkeyListener`: Quartz event tap (`macos.py`; `mac_keys.py` for real key state and permissions) |
| Capture | ffmpeg + PulseAudio/PipeWire, sink monitor for meetings | ffmpeg + AVFoundation, BlackHole-style loopback for meetings |
| Paste | `xclip` + `xdotool`; on Wayland the RemoteDesktop and Clipboard portals (`wayland.py`, `wayland_helper.py`) | `pbcopy` + a posted Command+V CGEvent |
| Microphone ranking | `pactl` sources: bus, form factor, class, port availability | `system_profiler SPAudioDataType` transports, then names (`audio.rank_microphones`) |
| Screen context, fixes in the app | AT-SPI in a system-Python helper (`linux_context.py`) | Accessibility (`context.py`), Vision OCR fallback in `talkies-ocr` (`ocr.py`) |
| Overlay | GTK 3 popup drawn with Cairo and Pango under the system Python (`gtk_pill.py`, geometry in `linux_pill.py`), fed JSON lines on its standard input; a Tk window in a child process where GTK 3 is missing | non-activating `NSPanel` in a spawned process (`macos_overlay.py`) |
| Service | systemd user unit `talkies.service` | Talkies.app supervises the daemon (below) |
| Dashboard | browser tab on `http://127.0.0.1:8765/` | the same page in the app's `WKWebView` window |

## macOS App Shell

```text
login item dev.talkies.login (/usr/bin/open -g -a Talkies.app)
  -> Talkies.app/Contents/MacOS/Talkies     tiny C launcher, the responsible process
       posix_spawn -> python -m talkies app  menu bar (NSStatusItem) + WKWebView window
            Popen -> python -m talkies daemon  socket, hotkey tap, dashboard, overlay
```

- **Why a launcher.** macOS attributes Microphone, Accessibility and Input Monitoring to the
  *responsible* process: the app LaunchServices launched, inherited by everything it spawns. The
  bundle's main executable is a compiled launcher (`macos_bundle.py` generates the C source, builds it
  with `clang` and ad-hoc signs the bundle as `dev.talkies.app`) that `posix_spawn`s the Python app as
  a child instead of exec'ing it. Prompts and the Privacy & Security lists therefore say "Talkies",
  not the Python binary. The interpreter path (the uv tool venv's `bin/python`, so its site-packages
  load) is compiled in. The launcher forwards SIGTERM/SIGINT/SIGHUP, exits with the child's status,
  and signals its process group when the child exits so a crashed app cannot leave a daemon behind.
- **Supervision.** `macos_app.DaemonSupervisor` starts the daemon as a child, restarts it with
  exponential backoff (reset after 30 s of healthy uptime), and stops it on Quit. A daemon that
  already answers on the socket (the pre-app LaunchAgent, or `talkies daemon` in a terminal) is
  adopted, never duplicated; one left by a crashed app instance (recorded in `app-daemon.pid`) is
  stopped first. A daemon that finds another one running exits; the app tries again after a
  growing pause (up to 60 s), so it takes over once the other has ended.
- **Status.** A background thread polls `status` every 0.5 s with a 1.5 s timeout; a timeout means
  "busy" (the single-threaded socket loop is at work on another request), a refused connection means "gone". Menu
  actions (start/stop/cancel) are sent on worker threads, so a seconds-long transcription never
  blocks the main thread. An `NSTimer` on the main thread redraws the SF Symbol icon (`mic`,
  `mic.fill`, `waveform`, `mic.slash`).
- **Window.** "Open Talkies…" switches the activation policy to Regular (Dock, Command-Tab), shows an
  `NSWindow` whose `WKWebView` loads the daemon's dashboard URL, and returns to Accessory on close.
  Navigation off localhost opens in the default browser. A main menu provides Edit (Command-C/V/A)
  and Window (Command-W) shortcuts inside the web view.
- **Single instance and IPC.** The app holds an `flock` on `<runtime>/app.lock`. `talkies dashboard`
  posts the `dev.talkies.app.showWindow` distributed notification when the app is running, and
  otherwise runs `open -a Talkies.app --args --show-window`. `talkies restart` asks the daemon to shut
  down and lets the app start a fresh one; a daemon that is recording or busy, or doesn't answer,
  is left as it is, and the command fails. An update that quits the app asks a daemon the app didn't start to end
  too (`install.quit_running_app`), and replaces nothing while one is left.
- **Install.** `install.install_app()` builds `~/Applications/Talkies.app` (skipped when the bundle's
  fingerprint is unchanged, because ad-hoc signed apps keep their permissions only while their code
  signature stays the same), writes the `dev.talkies.login` LaunchAgent, boots out and removes the
  older `dev.talkies.daemon` agent, and opens the app. While that agent's daemon is recording or busy
  it is left alone, the app isn't opened, and the command fails: run it again afterwards.

## Current Linux Features

- **Hold dictation:** `XInputHotkeyListener` watches X11 key press/release events through
  `xinput test-xi2 --root`. The default `behavior.hold_key` is `Control_R`, but the dashboard can
  capture a real physical key or key combination (including Copilot variants), apply it live, and
  persist it without changing unrelated configuration.
- **Double-tap lock:** a quick double tap of the hold key starts dictation without continuing to
  hold the key. Pressing the hold key again stops and pastes.
- **Fallback toggle:** the installer registers the GNOME custom shortcut `Ctrl+Super+Space`, which
  runs `talkies toggle`.
- **Top-bar icon:** `talkies tray` (the user unit `talkies-tray.service`, bound to
  `talkies.service` and to `graphical-session.target`) serves an `org.kde.StatusNotifierItem` and
  its `com.canonical.dbusmenu` menu over the session bus with Gio, registered with
  `org.kde.StatusNotifierWatcher` (Ubuntu's AppIndicator extension, KDE). It runs under the
  system Python, which has PyGObject, and imports only standard-library modules of the
  package: the menu and status text are the Mac's (`macos_app.menu_state`, `menu_items`,
  `AppCore`), and it asks the daemon for its status over the socket (`client.py`) twice a
  second. It leaves when the service stops, and systemd starts a new one with the replacement
  service, through the unit's `WantedBy=talkies.service` link (`install_tray`). It is a unit of its own rather than a thread of the
  daemon because the daemon's Python has no PyGObject. Without a watcher (plain GNOME) it waits
  for one and shows nothing.
- **Cancel and undo:** `talkies cancel` saves the active recording as `cancelled` without pasting.
  `talkies undo` pastes the most recent cancelled transcript, or a specific cancelled transcript id.
- **Dashboard:** the daemon starts `http://127.0.0.1:8765/` with stats, history search, status
  filters, retained audio playback, correction editing, clipboard delivery, hotkey capture and
  settings, and an editable dictionary. Every `/api/` request carries a key made at each
  launch (`X-Talkies-Token`), which the daemon writes 0600 to `~/.local/state/talkies/dashboard-token`.
  The windows read it and give it to the page in the address's fragment (`#t=…`), never sent to
  a server; writes also need the page's own Origin and a JSON body. The unauthenticated
  `/api/health` says only the build and, for a window's nonce, an HMAC of the nonce and the
  server's own port under the key, so a window shows only this user's Talkies (a listener on
  another port that relays the check can't pass). The Mac window takes the port from
  `dashboard-port`, written 0600 next to the key, never from its talkies-window:// link. The Unix socket refuses any peer that isn't its owner.
- **History:** `TranscriptStore` stores transcript text, raw text, status, duration, app name,
  retained audio path, note path, and edit timestamp in SQLite. Beside them it keeps two derived
  columns (schema 2): `search_text`, the text and raw text folded as search compares them
  (`fold.py`: NFKC, case folded, accents off), which History, `talkies history --search`, the MCP
  server and Ask search; and `word_count` for dictations and notes, which the stats the window
  polls and Insights add up in SQL without reading any text. Both are filled for existing history
  when the store opens and for new or changed rows when next needed (100 rows to a write
  transaction, so a transcript being saved never waits long); a plain-SQL trigger empties
  them whenever `text` or `raw_text` changes, so a row changed by an older Talkies is redone. A
  read-only reader (the MCP server) folds and counts unfilled rows as it reads them.
  What is deleted or replaced is written over in the file (`PRAGMA secure_delete`, asked for by each
  connection), since SQLite otherwise only lets go of it. There is no write-ahead log, and one that
  another program turned on is turned off when the store opens; the journal goes as each change
  ends. What versions before this one had let go of is cleared once (`remains.py`): SQLite writes
  the file anew (`VACUUM`) once nothing has been recorded, transcribed or written up for ten
  minutes, with no call on, on mains power and with room on the disk and in memory. A recording that
  begins breaks it off, except while the new file is copied over the old one, and it is tried again
  another day, or in an hour if another program had the history open; `meta` in the database says
  when it was done. A dictation that ends during the copying is pasted after two seconds and saved
  when it is over (`store.wait_for_clearing`, 10 seconds at most). When Talkies ends, the copying
  has three seconds to be done; cut off, it is undone by SQLite's journal when the history is next
  opened, as after a crash. What SQLite makes for a moment, that new file or a long list being put
  in order, stays in memory (`PRAGMA temp_store`): its own way is a file in the system's temporary
  folder, which may be on a disk that isn't encrypted.
- **Benchmarks:** dashboard corrections set `edited_at`; `talkies export-benchmark` writes corrected
  retained-audio pairs, and `talkies benchmark` compares local models with word error rate, elapsed
  time, and process peak RSS.

## Modes

| Mode | Input | Output | Audio retention |
| --- | --- | --- | --- |
| `dictation` | Default microphone | History, optional paste into active window | Kept for 14 days by default |
| `note` | Default microphone | Markdown note + history | Kept by default |
| `meeting` | Default microphone + default sink monitor | Markdown meeting transcript + history | Kept by default |

## Failure Boundaries

- Audio startup checks that `ffmpeg` remains alive before reporting recording state.
- Failed transcriptions are saved with status `failed`, and the raw audio path is kept.
- Cancelled dictations are transcribed and saved before returning control to the user.
- Clipboard restoration is delayed until the target application has consumed the paste, keeps
  every format (macOS: each pasteboard item and type; X11: several types through a GTK 4 helper,
  `linux_clipboard.py`; Wayland: the portal), and is skipped if something else was copied
  meanwhile (macOS: the pasteboard's change count, which pbcopy must move by exactly one or
  nothing is pasted; X11: the clipboard's text and targets, checked again by the GTK helper just
  before it takes the clipboard; Wayland: every type, and whether the portal session still owns
  it). A clipboard that can't be read stops the paste instead of being treated as empty. Every
  `xclip` call has a timeout.
- An edit of a selection (a transform, Command Mode) records the window, field and selected
  range where it started (Accessibility on macOS, AT-SPI on Linux) and pastes only if they are
  unchanged when the model answers; otherwise its result stays on the clipboard. Every copy of
  the selection and every paste is bracketed: the destination is read right before the key and
  again right after, and both must match the start (after a paste, the window and field only:
  the paste moves the range). A copy that fails this is never sent to a model (Command Mode
  stops; a transform says so). At a bare cursor, a transform is refused and Command Mode types
  at the cursor.
- The clipboard is put back only over a state Talkies can prove is its own, read immediately
  before writing: on X11 the same targets and text (the GTK helper rereads them itself just
  before it takes the clipboard); on Wayland every type; on macOS the change count. An unknown
  state (nothing, an image, a failed read) counts as someone else's. A snapshot that can't read
  a text type, or whose owner times out, stops the paste.
- One recording is transcribed and pasted at a time, in the order spoken, while the next may already
  be recording. On X11 and Wayland a paste waits until a modifier used as the talk key is up:
  `xdotool --clearmodifiers` would let go of it for the recording it holds.
- Everything that can leave the computer goes through `outbound.py`: it checks "Never send
  anything", writes a line in `left.sqlite3` (`ledger.py`) and only then lets the connection, the
  cloud CLI's prompt, the link or the MCP answer go. A line that can't be written means nothing
  is sent (a rewrite falls back to the words as spoken; loading a model falls back to the copy on
  disk). An audit hook in the service, the CLI, the MCP server and the helpers that see audio
  refuses connections past this computer that no open line covers (Python's own sockets; compiled
  code can't be watched this way), and `tests/test_outbound_only.py` fails when a module gains a
  way out that doesn't go through it. The speech model's own process (`engine_process.py`) goes
  further: once its model is on disk it may not connect at all (`outbound.stay_here`). A line names its recording by when it started, before there
  is a row in History, so it stands when the save fails (`outbound.saved`, `outbound.lost`). The
  record is its own file, not a table in History, so that neither a lock on it nor damage to it
  can hold up saving a dictation. Lines go only when the user says so (`ledger.clear`, from the
  window's own page and nothing else; `ledger.prune`, after `left_retention_days`), and the date
  the record counts from moves forward in the same transaction, so no sentence built on it covers
  a time whose lines are gone.
- A damaged file never keeps the service from starting. `settings_file.py` reads what can be read of
  `config.toml` and `load_config` puts the rest on the safe side (nothing sent, nothing deleted);
  `history_rescue.py` sets a broken history aside, by SQLite's own codes for damage and no other
  error, and copies what it can into a new one. Both are in the status as `troubles`. A start that
  fails for another reason leaves it in `why-not.json` (`why_not.py`) for the menu and `talkies
  status`. `talkies doctor` (`support.py`) copies no log line into its report: only what Talkies'
  own code says of an error, as the rest may hold somebody's words.
- One service at a time (`one_service.py`): `talkies daemon` takes a lock in the state folder before
  it opens anything, and holds it until its process has ended. A second one waits. If the first still
  answers requests after 10 s, it says that Talkies is already running and exits with 0, so that
  systemd and launchd don't start it again. If the first doesn't answer (it is shutting down, with a
  recording to finish), it waits up to 60 s and then exits with 1, so that they do.
- Transcribing a saved recording again and transcribing a file are outside the operation lock, so
  that dictation goes on while they run: both ask the speech model for one piece of at most 25 s at
  a time, never two between them, and for none while a dictation is under way or its words wait to
  be pasted (`model_turns.py`). One recording is transcribed again at a time, and its new text isn't
  saved if the item was corrected or discarded meanwhile. The text it replaces is kept in the
  item's metadata, to put back (`earlier_text.py`); the choice of mode and who may be sent the
  words for its rewrite are in `again.py`.
- The dashboard binds only to localhost and rejects non-local hosts; write requests require
  same-origin localhost access.

## Verified Limits

- The implementation is verified on Linux/X11 and macOS 14+. GNOME Wayland is new: pasting was
  tested in a headless GNOME 46 session; see [wayland.md](wayland.md). iOS and Android are not
  supported.
- On X11 the hold-key listener depends on `xinput` and `xmodmap`; on Wayland it reads
  `/dev/input`, which needs the `input` group.
- GNOME custom shortcuts are toggle-only because they do not expose key-release events.
- Dictations, notes and meetings are transcribed in pause-aligned chunks while they record, so
  a stop only waits for the last chunk; a recording whose live transcription failed is
  transcribed whole at the end.
- With `behavior.dictation_text = "whole"` (the default) or `"pauses"` (`whole.py`), a
  dictation is transcribed as one recording, not joined from its chunks: at the stop, when
  that is expected to add under 0.3 s judging by the last few passes on this computer, and with
  `"pauses"` at each pause while it is spoken. A pass under way when the key comes up has to end
  before anything else is transcribed, so a key let go in mid-sentence can wait a little longer.
  On a computer that hears 24 s in at most 0.3 s more than 12 s, a dictation's chunks are 24 s
  long, so one up to that length is heard once, in one go.
- `scripts/release_to_paste.py` measures from the key's release to the text in a field, on
  Linux/X11, with the real daemon on a private screen, clipboard and microphone, and how much
  of the audio the recording kept. It refuses to measure on battery or a hot processor. Its
  docstring says what a real key press adds. There is no such measurement for macOS, which has
  one screen and one clipboard, the user's own.
- The meeting recorder uses the default input/output devices selected when recording starts.
- The daemon handles one recording stop/transcribe operation at a time.

## Roadmap

1. Stabilize the Linux/X11 experience: hold-key tuning, overlay polish, dashboard editing, and
   benchmark reports based on the user's corrected audio.
2. Add a real streaming pipeline: voice activity segmentation, partial transcript assembly, and
   bounded latency after releasing the hold key.
3. Improve recognition with measured evidence: corrected-audio benchmarks first, then vocabulary
   biasing, then model changes or fine-tuning only when the benchmark supports the change.
4. Wayland: done on GNOME (evdev hold key, portal paste); next, the GlobalShortcuts portal
   (GNOME 48) in place of the `input` group, and KDE and wlroots desktops.
5. macOS: done for the hotkey, capture, paste, overlay and app shell; next are a Developer ID
   signature (so permissions survive rebuilds) and notarized distribution.
6. Explore mobile support as a separate native shell around the same privacy model, benchmark
   format, and correction loop.
