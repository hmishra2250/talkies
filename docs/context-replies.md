# Draft a reply using a reference

`talkies reply` combines what you want to say with an explicit conversation or reference. The
result is printed for you to read and copy yourself. This command is useful when a short
instruction such as “Friday works, ask whether 2 pm is okay” depends on the conversation.

```sh
talkies reply 'Friday works, ask whether 2 pm is okay' --reference thread.txt
cat thread.txt | talkies reply 'Decline politely and suggest next week' --reference -
```

The reference must be UTF-8 text. It can contain up to 16,000 characters. The instruction can
contain up to 4,000 characters. To use spoken instructions, dictate the instruction into your
terminal command or copy it from Talkies history. The thread and instruction are passed as
separate fields to the local model. Requests inside the thread are treated as quoted material.

Start a local writing model in Ollama, LM Studio or llama.cpp. The command uses the local URL and
model selected for meeting notes, or discovers an available local model. It always uses local
model discovery and transport, regardless of the selected cloud editing provider. Cloud model
names and discovered Ollama cloud aliases are refused. The existing local transport checks
server ownership, refuses redirects and bypasses system proxies.

The command prints the draft on standard output and a review reminder on standard error. It
starts no recording, does not insert or copy text, and does not save a history item, reference or
draft. The reference file stays unchanged. Your shell or local model server may retain text
according to its own settings. Output redirection explicitly saves the draft if you choose it.

```sh
talkies reply 'Friday works' --reference thread.txt > draft.txt
```

Read the result before sharing it. Local model drafts can make factual errors. If the server
reports that the result was truncated, Talkies refuses that draft and asks for a shorter
reference. Drafting does not require the Talkies daemon or speech model setup.
