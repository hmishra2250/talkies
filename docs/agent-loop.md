# Talking with a coding agent hands-free

A coding agent works for minutes, then stops: it wants permission, has a question, or is done.
You are elsewhere. The loop we want: Talkies tells you, you say your answer, and it reaches the
session that asked. This page says what works today, what each agent allows, and what to build
next. Read in December 2026 for Claude Code 2.1, Codex 0.177 and Cursor.

Two rules hold for every step. **Nothing is submitted unless you spoke or pressed a key for it**,
and **Talkies never approves a permission prompt**.

## Today: hear that it waits, then dictate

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

Then click into the terminal, hold the talk key and answer. End with "press enter" to send it.
Look at the terminal first when it needs your permission: there, Return means yes to whatever is
selected.

Claude Code and Codex can also notify by themselves in some terminals (`preferredNotifChannel`,
`tui.notifications`). If yours already does, you don't need this.

## What is missing

The answer goes to whichever window has the cursor. With three sessions open, you must find the
right one. Pasting into a terminal that isn't in front, or typing keys into it from a script, could
put your words, and a Return, in the wrong place. We won't do that.

| Way back into the session | Claude Code | Codex | Cursor | Verdict |
| --- | --- | --- | --- | --- |
| Paste at the cursor | yes | yes | yes | Works now; you choose the window |
| **A tool that asks you, and returns what you said** | yes | yes, 60 s unless `tool_timeout_sec` is raised | yes | **Next** |
| MCP elicitation (a form in the client) | yes | yes | yes | You dictate into the form; no gain over pasting |
| Channel (a message pushed into the session) | research preview, off unless started with a flag | no | no | Later, if it leaves preview |
| Stop hook that submits a follow-up | yes | yes | yes | No: it holds up every turn to listen |

## Next: `ask_user`, an answer by voice

An MCP tool, offered only with a new setting on (off by default), like the tools that make changes:

1. The agent calls `ask_user` with one question, 200 characters at most.
2. The pill shows it with who asks: "Claude Code asks: stream it, or use the queue?" The microphone
   stays off.
3. You hold the talk key and answer, or press Esc to decline. The pill shows that this recording
   goes to the agent, not to the cursor.
4. The text is the tool's result, in the session that asked. Nothing is pasted or focused, so it
   can't land in the wrong window.

What it must get right:

- The question is an agent's text, perhaps written by a page it read. It is shown as plain text
  with the agent's name, never as Talkies speaking, and never read aloud by default.
- Dictation comes first: if you are dictating or in a meeting, the question waits, and a talk key
  held within a second of the question appearing is still a dictation.
- One question at a time. After 50 seconds the tool returns "no answer yet", inside Codex's limit,
  and the agent may ask again or go on without you.
- An answer is not a permission. The client still asks before it runs anything.
- The answer becomes part of the conversation with that agent, so it goes to its provider. The
  setting says so.

It needs a new recording mode in the daemon and a state in the pill, so it is not a small change,
and it isn't built. `talkies agent-waiting` is.
