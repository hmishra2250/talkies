# Talkies on Wayland

Ubuntu 24.04 logs in to GNOME on Wayland by default. Talkies used to need "Ubuntu on Xorg",
because its three Linux edges were X11 tools: `xinput` heard the hold key, `xclip` and
`xdotool` pasted, and `xdotool` and `xprop` named the app in front. Wayland keeps every app
from seeing another app's keys and windows, so none of those work for native Wayland apps.
This page covers what Talkies does instead, why, and what has been tested.

X11 sessions are unchanged: they still use xinput, xclip and xdotool.

## Which session

`wayland.session_type()` decides once, from the environment GNOME gives the user service:

1. `XDG_SESSION_TYPE=x11` means X11 (when `DISPLAY` is set).
2. `XDG_SESSION_TYPE=wayland`, or a `WAYLAND_DISPLAY` without it, means Wayland.
3. A `DISPLAY` alone means X11.

`talkies doctor` prints the session it found, then the checks for that session and what to do
about each one that fails.

## The hold key: the keyboards' device files

GNOME 46 has no GlobalShortcuts portal (it arrives in GNOME 48), and a Wayland compositor tells
no app about keys pressed in another one. The kernel still does: `/dev/input/event*` carry every
key press, and Ubuntu lets the `input` group read them. Voxtype, hyprwhspr and other dictation
apps listen this way.

`evdev_keys.EvdevHotkeyListener` uses the same hold-key state machine as the X11 listener
(hold, double-tap to lock, capture a new key in Settings). It:

- finds keyboards in `/proc/bus/input/devices` (devices with the `kbd` handler) and reads their
  `struct input_event` records with `struct`, so no new package is needed;
- only reads. It never grabs a keyboard, so every key still reaches the app in front;
- looks for new keyboards every 2 seconds and lets go of unplugged ones (their held keys count
  as released);
- counts a key held on two keyboards as one press;
- names only the keys of the hold-key binding. Every other key, modifiers and anything that
  types included, reaches the state machine as an unnamed "other key", and isn't kept: its press
  is enough to tell Ctrl+C from a lone Ctrl, and its release says nothing. Nothing is logged.
  While Settings captures a new key (which the user starts), the key pressed is named so it can
  be saved;
- re-reads which keys are down (`EVIOCGKEY`) when the kernel reports lost events
  (`SYN_DROPPED`), so a lost release can't leave the hold key, and the microphone, on;
- turns kernel key codes into X key names with Xwayland's key map (`xmodmap`) when there is
  one, otherwise with a built-in table for a standard layout. Bindings saved as `keycode:N`
  keep working: an X keycode is the kernel code plus 8.

If the user isn't in the `input` group, no keyboard can be read, so the hold key stays off. The
GNOME shortcut Ctrl+Super+Space (`talkies toggle`) still starts and stops a dictation.
`talkies doctor`, the log and Settings (Shortcuts, Talk key) all give the one-time fix:

```bash
sudo usermod -aG input $USER    # then log out and back in
```

systemd keeps a user's services for ten seconds after logout, so a quicker login gets them back
with the old groups, and the key stays off. Restarting the computer always takes up the new one.

Joining the group lets every program the user runs read every keyboard. That is the price of
a hold key on GNOME 46. The GlobalShortcuts portal in GNOME 48 can replace it later.

## Pasting: the RemoteDesktop portal, with its clipboard

wtype needs the virtual-keyboard protocol, which GNOME doesn't have. ydotool and dotool need
`/dev/uinput`, which is root-only. `wl-copy` isn't installed by default, and on GNOME it flashes
a window to get the focus. So Talkies uses what GNOME offers on the session bus:

- **Keys:** `org.freedesktop.portal.RemoteDesktop`, asking only for the keyboard
  (`types = 1`). It sends Ctrl+V as keysyms (`NotifyKeyboardKeysym`), or Ctrl+Shift+V in a
  terminal. GNOME maps each keysym to a key of the current layout, so Ctrl+V should work in
  other layouts too (only a US layout was tested).
- **Clipboard:** `org.freedesktop.portal.Clipboard` in the same session. Talkies calls
  `RequestClipboard` before `SelectDevices`, offers the text with `SetSelection`, and writes it
  to whichever app asks (`SelectionTransfer`, `SelectionWrite`). The previous clipboard is
  read with `SelectionRead` first, each type it offers (its text, and up to 12 others such as
  HTML, one image, a file list), and offered again once the paste has landed, as on X11, unless
  the clipboard no longer holds the pasted text alone (something else was copied meanwhile,
  even the same words with formatting, or by another app: the portal says when Talkies no longer
  owns the clipboard). Text in a declared charset (`text/plain;charset=iso-8859-1`) is decoded
  in it. A clipboard that holds something none of which can be read stops the paste, and is
  left as it was. A password manager's `x-kde-passwordManagerHint` is kept with the rest.
  Several types at once are unit-tested only (on Xorg they were tried live: text with HTML).
- **Asking once:** `SelectDevices` passes `persist_mode = 2` (until revoked). When the user
  keeps **Remember This Selection** on, each `Start` returns a new restore token, which Talkies keeps in `~/.local/state/talkies/wayland-portal-token`
  (mode 0600) and passes back next time. GNOME then starts the session without asking.
- **When it asks:** the daemon opens the session when it starts, so GNOME's dialog doesn't
  interrupt a dictation. In the dialog the user turns on **Allow Remote Interaction** (and
  keeps **Allow Clipboard Access** and **Remember This Selection** on), then chooses
  **Share**.
- **If the user refuses** (Cancel), or stops the session from GNOME: Talkies doesn't ask again
  until it restarts. Each dictation then copies the text and says "The text is on the
  clipboard: paste it with Ctrl+V".
- **On a desktop without this portal** (Sway, Hyprland), nothing can be pasted: the text is put on
  the clipboard with `wl-copy` when it is installed, and Talkies and `talkies doctor` say so.
- **Without the portal's clipboard** (an older portal, or clipboard access turned off),
  Talkies copies with `xclip` through Xwayland. Mutter connects Xwayland's clipboard to
  Wayland's.

Gio and Atspi come from PyGObject, which Talkies' own Python doesn't have. So this runs in
`wayland_helper.py` under the system Python (python3-gi), in the same way as the window
(`gnome_window.py`) and the top-bar icon (`linux_tray.py`). The daemon starts it on first use,
talks to it in JSON lines (`wayland.py`), and starts it again if it exits. The text passes
through the helper and is never logged.

Details that came out of testing (in `wayland_helper.py`):

- GNOME adds the session's virtual keyboard a moment after `Start` answers. The Ctrl of the
  first Ctrl+key was sometimes lost (1 time in 15). Talkies now waits 0.3 s and taps Ctrl once,
  which does nothing on its own. After that change it was lost 0 times in 45.
- Mutter reads every new selection at once, to keep it after its owner quits. A transfer
  request for a selection that was already replaced is not answered with data: the portal
  (1.18.4) crashed on the error that came back. Talkies also waits up to 0.3 s for GNOME's copy
  before it offers the next selection.
- If the portal restarts, its session goes with it. Talkies then starts a new session from the
  restore token, without a dialog, and tries the action once more.
- GNOME 46 sends `SelectionOwnerChanged`'s `mime_types` as a list wrapped in a tuple.
- Reading or writing a clipboard pipe gives up after 2 s. A clipboard that wasn't read whole is
  not put back: half an image would replace the real one.
- Requests carry ids, and the helper serves the app-in-front question on a queue of its own:
  a dictation that starts while GNOME's first-time dialog is open isn't held up by it.

## The app in front: AT-SPI

Per-app styles, terminal pastes, "press enter" and the focus-change checks all need to know
which app is in front. GNOME Shell's Introspect API is closed to other apps. The accessibility
bus is open: every GTK and Qt app (and Firefox and Chrome when accessibility is on) registers
there. The helper asks AT-SPI for the app whose window has the `ACTIVE` state. It checks the
app that was in front last time first, and allows 250 ms per call, so a hung app can't stall a
dictation. If AT-SPI finds nothing, `xdotool getactivewindow` through Xwayland names an X app.
The target is recorded as `wayland:<pid>:<name>` (an X window id for Xwayland apps).
`injector.window_app_name` reads the name back out, and `wayland.target_pid` the pid.

When neither finds the app, Talkies pastes into whatever has the focus, as you would by hand.
foot, kitty, Alacritty and WezTerm never register with AT-SPI. When no app is named and one of
them is open, Talkies presses Ctrl+Shift+V, which terminals, browsers and Electron apps all paste
with. As it can't tell which app it is, while such a terminal is open:

- in VS Code, a Markdown file's preview opens instead, and JetBrains' IDEs probably open their "Paste
  from History" (not tried). The words stay on the clipboard if nobody
  takes them;
- line breaks go into the terminal as they are, where GNOME Terminal gets spaces. A shell with
  bracketed paste (bash 5.1, zsh, fish) waits for Return; an older one runs the first line;
- the pill's Undo presses nothing and says "Press Ctrl+Z": in a terminal that suspends the program;
- Command Mode, transforms and Read aloud copy the selection with Ctrl+Insert, as Ctrl+C would
  interrupt a terminal's program. In such a terminal it copies nothing, and bash may show `5~`.

An app that pastes asks the portal for the text. When none has within about two seconds of the
paste key, nothing was pasted: the text stays on the clipboard, and Talkies says so. Return
("press enter") is only pressed once an app has asked. When something else reads each copy as it is
made, as a virtual machine's shared clipboard does, that can't be told, and Talkies takes the text
as pasted.
If the app was known when the dictation started and can't be named at the end, Talkies treats
it as another app: it pastes but doesn't press Return, and a command (which replaces a
selection) leaves its result on the clipboard.

This module only finds which app is in front. Reading the text on screen for context is
`linux_context.py`'s job.

## The rest of the app

| Part | On Wayland |
| --- | --- |
| Overlay pill | GTK 3 with `GDK_BACKEND=x11` (the Tk fallback likewise), so it runs through Xwayland (`DISPLAY` is set in GNOME's Wayland session): an X11 popup may place itself and stay on top, which a Wayland surface may not. GDK reads each monitor's work area from Mutter's `_GTK_WORKAREAS_D<n>`; without it the pill leaves 32 px for the top bar. Xwayland only knows where the pointer is while it is over an X11 window, so a new pill may open on the monitor where the pointer last was over one. Not yet seen on a Wayland login |
| Top-bar icon | StatusNotifierItem over D-Bus: no X11 involved |
| Window | GTK 4 and libadwaita, a native Wayland app |
| Meetings audio | PulseAudio/PipeWire through `pactl` and ffmpeg: no X11 involved |

## What was tested, and where

| What | How | Result |
| --- | --- | --- |
| X11 behaviour | the whole unit test suite (1,200+ tests) | passes, with no change to the X11 tests |
| Keys through the portal into a GTK 4 text field | a headless GNOME Shell 46 (`gnome-shell --headless --wayland --no-x11`) on its own D-Bus, with xdg-desktop-portal 1.18.4 and xdg-desktop-portal-gnome 46.2. The dialog was answered through AT-SPI by a test script | text arrived |
| Talkies' own injector: paste, restore the previous clipboard, read a selection, undo | the same headless session | each worked |
| Asking once | the same session: the helper started 40+ times with the restore token | no dialog after the first grant, clipboard still shared |
| The app in front | the same session | named the GTK app; `None` while the overview was open |
| Reading the keyboards | on the test machine's real keyboards (user in `input`) | all 8 keyboards opened and read, and the listener stopped cleanly. No real key press was sent: `/dev/uinput` is root-only |
| Hold key state machine on device events | unit tests (fake device files) | start, stop, Ctrl+C ignored, keycode bindings, hot-plug, two keyboards |

In December 2026, whole dictations were tried in a container: GNOME Shell 46 as above, a virtual
microphone, and Right Ctrl held on a virtual keyboard (`/dev/uinput`). The words arrived once, and
the clipboard came back, in a GTK 4 window, GNOME Terminal, foot and kitty. With no text field in
front, the words stayed on the clipboard and Return wasn't pressed. What was copied before Talkies
started isn't put back after its first paste: the portal only tells of copies made since. On Sway
1.9, also headless, they were put there with `wl-copy`.

`scripts/hears-and-types.sh` repeats the main part of that in a clean Ubuntu 24.04, with the real
service and speech model: a dictation into a GTK window and one into a terminal (foot on Wayland,
xterm on Xorg), and what was copied before is back each time. GitHub is to run it each Monday and
when the code that pastes changes (`.github/workflows/dictation.yml`). On Wayland it starts
dictating with `talkies toggle`, not with a key.

**Not yet tested on a real Wayland login:**

- holding a physical key on Wayland;
- Xwayland apps, browsers and VS Code; Alacritty and WezTerm; other keyboard layouts than US;
- the Tk pill's position (top centre under the top bar), and dragging it;
- whether GNOME shows a remote-desktop icon in the top bar while the portal session is open.

Xwayland couldn't be started in the headless session on the test machine: it hung there.

### Checklist for a real Wayland login

Log out, choose **Ubuntu** (not "Ubuntu on Xorg") at the login screen's gear button, log in, then:

1. `echo $XDG_SESSION_TYPE` prints `wayland`; `talkies doctor` starts with "Session: Wayland".
2. If doctor says the keyboards aren't readable: `sudo usermod -aG input $USER`, log out and in.
3. `talkies restart`. GNOME asks "Allow remote interaction": turn it on, keep clipboard access
   and "Remember this selection" on, choose **Share**.
4. Open Text Editor, click in it, hold Right Ctrl, say "testing Wayland", release. The pill shows
   while recording; the text appears in Text Editor.
5. Copy something first (a word), dictate again, then press Ctrl+V yourself: the copied word
   comes back (the clipboard was restored).
6. Dictate into GNOME Terminal (Ctrl+Shift+V is used) and into Firefox or Chrome (an Xwayland
   or Wayland app).
7. `talkies restart` twice: GNOME doesn't ask again. Pasting still works.
8. Note whether a remote-desktop icon shows in the top bar. If it does, choosing Stop there
   should leave Talkies copying only, until `talkies restart`.
9. The Shortcuts page, **Detect key…**: press F12, and the page shows it.
