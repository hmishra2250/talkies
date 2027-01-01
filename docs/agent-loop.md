# Talking with a coding agent hands-free

A coding agent works for minutes, then stops: it wants permission, has a question, or is done.
You are elsewhere. The loop we want: Talkies tells you, you say your answer, and it reaches the
session that asked. This page says what works today, what each agent allows, and what was left
out. Read in December 2026 for Claude Code 2.1, Codex 0.177 and Cursor.

Two rules hold for every step. **Nothing is submitted unless you spoke or pressed a key for it**,
and **Talkies never approves a permission prompt**.

## Hear that it waits, then dictate

`talkies agent-waiting` shows a notification: "Claude Code needs your permission", with the
folder's name. It shows nothing of what the agent wrote or wants to run. It is off until you add
it to your agent as a hook, and only you can: neither `talkies mcp install` nor the plugin does it.
Use the full path from `command -v talkies` if the agent can't find the command.

**Claude Code**, in `~/.claude/settings.json`. It tells you when a permission prompt has waited
about 6 seconds, a question from a tool as long, and a finished turn about 60 seconds:

```json
{
  "hooks": {
    "Notification": [
      {
        "matcher": "permission_prompt|idle_prompt|elicitation_dialog",
        "hooks": [{ "type": "command", "command": "talkies agent-waiting", "async": true }]
      }
    ]
  }
}
```

**Codex**, at the top of `~/.codex/config.toml` (before any `[section]`). It tells you
after every turn. It has no event for approvals; Codex's `PermissionRequest` hook does, and can
run the same command:

```toml
notify = ["talkies", "agent-waiting"]
```

**Cursor**, in `~/.cursor/hooks.json`. It tells you when the agent stops; Cursor has no event for
a waiting approval:

```json
{ "version": 1, "hooks": { "stop": [{ "command": "talkies agent-waiting" }] } }
```

Then go to the terminal, hold the talk key and answer. End with "press enter" to send it.
Look at the terminal first when it needs your permission: there, Return means yes to whatever is
selected.

Claude Code and Codex can also notify by themselves in some terminals (`preferredNotifChannel`,
`tui.notifications`). If yours already does, you don't need this.

## Go there, and back

With that hook in place Talkies also keeps count. A hook you added before needs no change.

- **How many wait** is the small number beside the menu bar icon, with a line for each in the menu:
  "webshop, Claude Code, has a question, 4 min". When none waits there is neither. (Ubuntu's menu has
  the lines, and no number.)
- **⌃⌘J** brings the terminal of the one that has waited longest to the front, and the pill says
  which it is. Again goes to the next one, and after the last one back to where you were. A click on
  a line in the menu goes to that one. While none waits the key is the app's you are in (Xcode
  has it for Jump to Definition). Choose another letter, or none, in Settings › Keys. On Ubuntu, give
  `talkies next-agent` a shortcut in GNOME's keyboard settings. This needs **Ubuntu on Xorg**: on
  Wayland one app can't bring another to the front, so the menu only shows who waits.
- **You're taken back** once Return has been pressed for you, after "press enter": to the window
  and field you left. Not if you have gone somewhere else yourself, nor when you typed the answer.

What Talkies can bring forward depends on where the agent runs:

| Where | What comes to the front |
| --- | --- |
| tmux | Its window and pane, in the terminal that shows the session, or the one you used last |
| Terminal, iTerm2 | The window and the tab. macOS asks once whether Talkies may control the app, the first time you go there; Talkies uses it to pick a tab, and to see which one was open |
| Ghostty, kitty, WezTerm, Warp, an editor's terminal and others | The app as you left it. The pill says that the tab can't be picked |
| tmux with no window that shows the session | Nothing. The pill says so |

An agent is off the count a few seconds after you answer it, or it ends. Talkies looks once a second
at three things, and asks the agent nothing: whether its process is running and has its terminal's
keyboard; whether it writes to the terminal, as one at work does all the time and one that waits
doesn't; and, for Claude Code, whether the session's file has a new message (only what kind of line
it is; the words aren't read). On Ubuntu, which notes a terminal's times only every 8 seconds, an
agent other than Claude Code can take about 25 seconds. One that has only finished is let go after an
hour. An agent without a terminal, such as Cursor's own panel, isn't counted: nothing would say when
it goes on.

Talkies doesn't trust what the hook tells it: it takes the agent's kind, why it waits and the
folder's name, and finds the process and its terminal itself. None of it goes through a shell.

## Answer a question by voice

With **Settings › Connections › Lets AI assistants ask you a question by voice** on (off by default),
a connected assistant can ask you something and get your spoken answer back
([connect one](mcp.md#setup)). You can stay in another window.

1. The agent asks one short question, with its `ask_user_by_voice` tool. The first time, most
   agents ask whether it may use the tool.
2. The pill shows it: "Rename the column, or keep both?", with who asks and from which folder,
   "Claude Code asks (webshop)". The microphone stays off.
3. Hold the talk key and answer. The pill says "Answering Claude Code". To say no, press Esc on a
   Mac, or click **Decline** on either system. (On Linux, Talkies can't keep Esc from the app in
   front, so Esc stays the app's.)
4. The agent may give two to four answers to choose from, numbered on the card. On a Mac, press the
   digit; on either system click one, or hold the talk key and say its number or its words. A digit
   counts only when you haven't just been typing, so the "2" in the middle of a line stays yours.
   You can always say something else instead.
5. What you said is the tool's result, in the session that asked. Nothing is pasted, no Return is
   pressed, and the window in front is left alone.

Good to know:

- **An answer is not a permission.** The agent is told so with every answer, and still asks before
  it runs anything. Talkies has no way to approve a prompt by voice: a misheard "yes" could do harm.
  Nor does it take "yes" for one of the options: the agent gets the "yes".
- **Your own work comes first.** A question waits while you dictate, and is turned away while a
  meeting or voice note records. If you press the talk key within a second of a question
  appearing, it is a dictation as usual, since you were probably about to dictate.
- **It gives up quietly.** After 110 seconds in Claude Code and 50 in the others, the agent is told
  there was no answer, and the question goes. Codex drops any tool after 60 seconds. If you are
  speaking when the time is up, it waits a few seconds more. A cancelled or empty recording is "no
  answer" too.
- **One question at a time**, up to 200 characters. The question is the agent's text, perhaps
  influenced by a page it read, so it is always shown with the agent's name and is never read
  aloud.
- **Every word counts.** "Press enter" and spoken edits such as "scratch that" stay in the answer
  as you said them, and no local model rewrites it.
- **Where it goes.** The answer becomes part of your conversation with that agent, so it goes to
  its provider. It is kept in History like a dictation.

## Why not type into the session

Without that tool, the answer goes to whichever window has the cursor. With three sessions open,
you must find the right one. Pasting into a terminal that isn't in front, or typing keys into it
from a script, could put your words, and a Return, in the wrong place. We won't do that.

| Way back into the session | Claude Code | Codex | Cursor | Verdict |
| --- | --- | --- | --- | --- |
| Paste at the cursor | yes | yes | yes | Works; you choose the window |
| **A tool that asks you, and returns what you said** | yes | yes, within 60 s | yes | **Works, once turned on** |
| MCP elicitation (a form in the client) | yes | yes | yes | You dictate into the form; no gain over pasting |
| Channel (a message pushed into the session) | research preview, off unless started with a flag | no | no | Later, if it leaves preview |
| Stop hook that submits a follow-up | yes | yes | yes | No: it holds up every turn to listen |

The tool works only while the agent is in the middle of a turn. Once it has finished, nothing can
bring your words to it but the window it is in: that is what the notification is for.
