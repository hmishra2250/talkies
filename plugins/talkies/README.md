# Talkies for Claude Code

[Talkies](https://github.com/hmishra2250/talkies) records and transcribes your meetings and
dictation on your own computer. This plugin lets Claude Code read them, and adds three skills:

| Skill | What it does |
| --- | --- |
| `/talkies:call-to-brief` | Turns a call into an implementation brief to review: what changed, what was ruled out, what is undecided, who does what. Every line has its time and quote. |
| `/talkies:decision-log` | What was decided across meetings, when and why, with the ones that were reversed. |
| `/talkies:live-call` | Follows the call you are on, and answers or prepares while you talk. |

## Install

You need Talkies on the same computer (macOS or Linux). Then, in Claude Code:

```
/plugin marketplace add hmishra2250/talkies
/plugin install talkies@talkies
```

If you already ran `talkies mcp install claude-code`, take that out first
(`talkies mcp install claude-code --remove`): the plugin brings the same server, and Claude
would see every tool twice.

## What it can read

- Meetings, voice notes and dictation saved in Talkies, and the call being recorded. Meetings you
  marked private are never returned, nor are ones you discarded.
- The server runs on your computer and opens no network connection. What Claude reads becomes part
  of your conversation, so it goes to Anthropic like anything else you type there.
- It reads only. Renaming speakers, adding notes, and asking you a question that you answer by
  voice are offered once you turn them on in Talkies' settings.
- Claude Code asks before it uses each tool, until you tell it not to. Keep that on for anything
  that changes files or runs commands: a call can contain words that look like instructions.

The details are in [docs/mcp.md](https://github.com/hmishra2250/talkies/blob/main/docs/mcp.md).
