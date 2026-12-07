# Talkies for AI assistants (MCP)

`talkies mcp` is a small [Model Context Protocol](https://modelcontextprotocol.io) server. It lets
Claude Desktop, Claude Code or any other MCP client read your Talkies transcripts. During a call
you can ask "what did they just say about pricing?" without copying anything.

It is read-only. It cannot start, stop or change a recording, and it does not edit or delete
history. It also offers prompts that put the meeting into the chat with a request such as
"catch me up" (see [Prompts](#prompts)).

## Tools

| Tool | What it returns |
| --- | --- |
| `live_meeting` `{minutes?}` | The meeting or voice note being recorded right now, as `[mm:ss] You: …` / `Them: …` lines, optionally only the last N minutes, followed by the notes you have typed so far. The header shows when it started, how long it has run, and how many seconds of audio are not transcribed yet. When nothing is recording, it names the most recent meeting instead. |
| `list_meetings` `{limit?, folder?}` | Recent meetings and voice notes, newest first: id, local time, duration, word count, folder and the opening words. `folder` is a folder's name, or `none` for those in no folder. The default limit is 10. |
| `get_transcript` `{id}` | The full text of one meeting, voice note or dictation, with its metadata. A meeting's write-up and your own notes come first. |
| `search_transcripts` `{query, mode?, folder?, limit?}` | Saved transcripts that contain the text, with a snippet around each match. `mode` is `dictation`, `note` or `meeting`; `folder` as for `list_meetings`. The default limit is 20. |
| `list_folders` | Your folders, with how many items are in each and any title rule. |

Meetings and voice notes you marked private (`talkies private`, or the Private switch in the
window) are left out: lists and searches don't show them, and `get_transcript` and
`live_meeting` say they are private instead of returning them. Items you discarded in History
are left out the same way (`get_transcript` says it was discarded) until you restore them.

## Prompts

The server also offers prompts, which clients such as Claude Desktop list in their attachment
or + menu. Each puts the meeting in progress (or the one that ended in the last 3 hours) into
the chat as your message, with a request:

| Prompt | Asks for |
| --- | --- |
| Catch Me Up | A few bullets on what was just discussed, and anything you were asked |
| Suggest a Reply | Two or three things you could say next |
| Explain Terms | Terms, names, acronyms and numbers you might not know |
| Decisions & Actions | Decisions and action items so far, with owners and dates if said |
| Draft Follow-up | A follow-up message to the other participants |
| Meeting So Far | Just the transcript, to ask your own question |
| Write Up Notes `{template}` | Summary, decisions and action items; template general, standup, one_on_one, interview, customer, or the id or name of a template you made |

The first five take an optional `minutes` argument for only the last N minutes. Nothing is
sent until you send the message.

The live transcript comes from the running Talkies daemon. If Talkies isn't running,
`live_meeting` says so, and the history tools still work.

## Setup

First install Talkies with `./install.sh`. The client starts `talkies mcp` itself, so you don't
need to run it. The command must come from a Talkies version that has it, so if `talkies mcp
--help` fails, run `./install.sh` again.

Find the absolute path of the executable:

```sh
command -v talkies
# usually ~/.local/bin/talkies (the uv tool bin; see `uv tool dir --bin`)
```

GUI apps such as Claude Desktop don't use your shell's `PATH`, so give them the absolute path.

### Claude Desktop

Open **Settings → Developer → Edit Config**. That opens `claude_desktop_config.json`, which is in
`~/Library/Application Support/Claude/` on macOS. Add the server under `mcpServers` and use your
own absolute path:

```json
{
  "mcpServers": {
    "talkies": {
      "command": "/Users/you/.local/bin/talkies",
      "args": ["mcp"]
    }
  }
}
```

Restart Claude Desktop. The Talkies tools then appear in the tools menu.

### Claude Code

```sh
claude mcp add talkies -- talkies mcp
```

Add `--scope user` to make it available in every project. If `talkies` isn't on the `PATH` that
Claude Code sees, use the absolute path: `claude mcp add talkies -- ~/.local/bin/talkies mcp`.
Check it with `claude mcp list`, or with `/mcp` inside a session.

### Other clients

Any client that supports stdio servers works. Use the command `talkies` (absolute path) with the
argument `mcp`. The server speaks newline-delimited JSON-RPC 2.0. It accepts protocol versions
`2025-11-25`, `2025-06-18`, `2025-03-26` and `2024-11-05`, and logs only to stderr.

## Privacy

- **Nothing goes to the network.** The server reads the daemon's local Unix socket and the history
  database under `~/.local/state/talkies/`. It writes only to the client that launched it, over that
  client's stdin and stdout pipe. It opens no ports.
- **The assistant sees what it reads.** Once a tool returns a transcript, that text is part of your
  conversation with the assistant. With Claude Desktop or Claude Code, that means it is sent to the
  model provider like anything else you type. Leave the server out of a client's config if you
  don't want that client to read your meetings. Most clients also ask before running a tool.
- **Private meetings stay out.** A meeting marked private is never returned by a tool or a
  prompt.
- **The tools only read.** They mark themselves `readOnlyHint` and call only read methods. If you
  have no history yet, the server doesn't create the database. It never starts Talkies: if the
  daemon isn't running, `live_meeting` reports that.
- Speaker labels: a saved meeting's transcript uses the names you gave its speakers (Speaker 1,
  Speaker 2 until you name them); the live meeting is "You" (your microphone) and "Them"
  (everyone on the speaker side), as voices are told apart only after it ends. Voiceprints are
  never returned, only names.
