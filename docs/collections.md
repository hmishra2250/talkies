# Local collections for client updates

A collection is a single HTML reading page for selected meetings or voice notes. Use it to collect a project's write-ups into one file in a folder you control. Talkies creates no hosted site, server, link, email, or recipient list. Your chosen folder's permissions and any external sync service determine who can read the file.

Start Talkies, find the meeting IDs in your history, and generate a preview:

```sh
talkies collection preview --ids 12 19 --title "Acme project updates"
```

Read the returned `items` in full. The `review` fields flag issues such as unsupported claims or ambiguous pronouns using the existing Share checks. Edit the source write-ups in Talkies if needed, then preview again. Approval of a revision is your explicit approval of the displayed content, including its title, dates, and any meeting facts included by Share.

Copy the exact `revision` returned by that preview:

```sh
talkies collection create "$HOME/Client Updates/acme.html" \
  --ids 12 19 --title "Acme project updates" --revision REVISION_FROM_PREVIEW
```

The folder must already exist. Creation refuses an existing destination, including a symbolic link. The page contains only the selected write-ups and their Share headings and facts. Audio, raw transcript, and personal notes are excluded. It is self-contained, escapes text as HTML, and includes no scripts, remote fonts, images, tracking, or clickable outbound links. Files start with owner-only permissions. Set folder and file sharing permissions yourself after reviewing the page. A refresh keeps them.

## Refresh explicitly

After editing a source write-up, review the existing collection by its path:

```sh
talkies collection preview --path "$HOME/Client Updates/acme.html"
talkies collection refresh "$HOME/Client Updates/acme.html" \
  --revision NEW_REVISION_FROM_PREVIEW
```

Refresh preserves the meeting IDs and their order, unless you name others. It never discovers or adds meetings by itself, modifies their notes, or creates history rows. A source change after preview invalidates approval. A local receipt under Talkies' state directory records membership, the page's address and the last published file hash. Refresh refuses a file edited elsewhere or missing its receipt, so keep the original path and state directory. A refresh cut off halfway can simply be done again. Concurrent edits by programs outside Talkies during the final filesystem write cannot be completely coordinated; avoid editing the published file directly.

To add a meeting or leave one out, give both commands the whole new list. The page keeps its address, its title and who may read it:

```sh
talkies collection preview --path "$HOME/Client Updates/acme.html" --ids 12 23
talkies collection refresh "$HOME/Client Updates/acme.html" --ids 12 23 \
  --revision NEW_REVISION_FROM_PREVIEW
```

Missing, private, discarded, failed, or stale source items block the entire operation, and the refusal says which one and why. Every item needs a write-up. Update stale write-ups before previewing. No partial collection is published and there is no automatic background refresh.

**Previously published files remain readable copies.** Marking a source private or deleting it blocks another refresh with it but does not erase an existing page, revoke copies, or change external folder permissions. When you mark one private, discard it or delete it, Talkies names the pages that still show it: refresh each without it, or delete the file. A page last written before Talkies kept addresses is named by its title. Remove the page and restrict the shared folder yourself when withdrawing access. You can create a collection at the same address again afterwards, with the meetings you name then. Talkies does not retract copies already downloaded by recipients.

Only explicit `create` and `refresh` commands write a page. `preview` is read-only. While **Never send anything** is on, both are refused. Each page written is listed under [What left this computer](guide.md#what-left-this-computer), with the meetings on it. Up to 50 explicit IDs and a 2 MB page are supported. Talkies checks the sources and the approved revision in a short History snapshot just before writing. A change made after that check, including marking a source private, cannot cancel a write already in progress. A disconnected or slow synced drive can delay publication without locking History.
