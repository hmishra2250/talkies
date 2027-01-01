# Control Talkies from Talon or desktop shortcuts

The optional [Talon files](../integrations/talon) connect an existing Talon installation to
Talkies controls. You can start or finish dictation, pause or resume a recording, cancel it, undo a paste,
pick Exact or Everyday for the next dictation, and move between cue headings by voice.

[Talon's requirements](https://talonvoice.com/docs/reference/official.html) are macOS, Windows or
Linux with an X11 session. It doesn't support Wayland, which Ubuntu starts by default. There, log in
with **Ubuntu on Xorg**, or use the [desktop shortcuts](#linux-desktop-shortcuts) below.

Install Talkies and check that `talkies status` works in your desktop session. Install Talon
separately, then copy `integrations/talon/talkies.py` and `talkies.talon` into a new `talkies`
folder inside Talon's user directory. Find your Talkies executable with `command -v talkies`.
Talon's environment may have a different PATH from your terminal.

Create a separate file called `talkies-path.talon` in that folder, using your actual absolute
executable path:

```talon
-
settings():
    user.talkies_executable = "/home/yourname/.local/bin/talkies"
```

The same configuration works on a Mac with its actual executable path. Talon reloads its user
files as they change. The commands use the prefix “talkies” and are active in Talon's command
mode. Say “talkies exact next”, then “talkies start dictation”. Finish with “talkies finish
dictation”. “Talkies clear next mode” takes back a mode you picked for the next recording.

Talkies hears audio independently of Talon. A spoken finish or pause command can be included
in the audio being recorded, depending on recognition timing. Review the resulting text, or
use the physical stop/pause shortcut if you want to avoid capturing control phrases. Try this
in an empty text document before using it in an email, terminal or coding agent.

Commands run only the fixed argument lists in the sample, without a shell. They do not start
meetings, send a message, delete a saved recording or change the system microphone. The
configured executable is explicitly chosen by you. Calls run off Talon's UI thread, and a
second command is refused while the first is still finishing. Errors show a short notification without
including transcript text. Check Talkies after a timeout before issuing another command.

Talkies' own recording permissions, mode selection and delivery rules still apply. Finishing a
dictation delivers it to the target field as usual. Cancel has Talkies' usual recoverable
recording behavior. Talon needs its own microphone/accessibility setup. These files add voice
access to Talkies controls. For general desktop navigation, pointer actions and editing existing
text, use Talon's own commands alongside Talkies.

## Linux desktop shortcuts

You can bind the same commands using your desktop's keyboard shortcut settings without a new
Talkies keyboard listener. Use the executable's absolute path in the command field. For example:

| Shortcut command | Result |
| --- | --- |
| `/home/yourname/.local/bin/talkies toggle` | Start or finish dictation |
| `/home/yourname/.local/bin/talkies pause` | Pause a recording |
| `/home/yourname/.local/bin/talkies resume` | Resume it |
| `/home/yourname/.local/bin/talkies mode Exact` | Pick Exact for the next dictation |
| `/home/yourname/.local/bin/talkies undo-paste` | Undo the dictation just pasted, within 10 seconds and in the same app, as Undo on the pill does |

Let go of the keys of the `undo-paste` shortcut at once. In a Wayland session Talkies waits up to a
second for Ctrl, Shift, Alt and Super to come up before it presses Ctrl+Z, and presses nothing if one
is still held. Without access to the keyboards (the `input` group) it waits a fixed 0.4 seconds
instead. This has not been tried on a live Wayland desktop. Wayland doesn't name every app in front,
such as browsers: when neither the app that got the paste nor the one in front has a name,
Talkies can't check that they are the same.

`talkies undo` is another command: it pastes the last dictation you cancelled.

A desktop shortcut usually provides a press event only, so bind `toggle` for start/finish.
Changing this binding does not extend audio capture, paste or permissions support. The supported
Wayland setup remains GNOME; KDE, Sway and Hyprland need separate platform validation. Existing
X11 support still uses xinput, xclip and xdotool. See [the Wayland guide](wayland.md) for the
supported setup and permission prompts.

The adapter and fixed commands are tested with fake Talon and subprocess objects. Live Talon
recognition and desktop bindings have not been tested in this change. The syntax follows the
[Talon action and setting documentation](https://talonvoice.com/docs/reference/guide.extending.html)
and [voice command documentation](https://talonvoice.com/docs/reference/guide.language.html).
