# Share words between computers

Talkies can exchange words through a JSON file in a folder you choose, including a folder kept
in sync by an existing file service. One computer publishes the list. Other computers follow it
and review changes before adding them to their personal dictionaries. Talkies does not need an
account or a server for this.

## Publish a list

```
talkies shared-words publish ~/Shared/Talkies-words.json
```

The file must be new and its folder must already exist. This publishes every word in your
personal dictionary, and says how many that is. To share only some, name them, or publish one
client dictionary (**Modes › Client and project dictionaries**) and none of your personal words

```
talkies shared-words publish ~/Shared/Atlas-words.json --dictionary Atlas
talkies shared-words publish ~/Shared/Some-words.json --words 'plim see' 'atlas kit'
```

Give `--words` the entries as the dictionary lists them, with the words as they are heard. With
`--dictionary` it chooses from that one. Add `--include-snippets` to include your current snippets too. Read
the file before giving anyone access to it, since its words and snippets are readable there.
Recordings and settings, including saved connector credentials, calendar addresses and model
instructions, stay out of this file. A word or snippet can itself contain sensitive text or a
link, so check the exported contents before sharing them. Only you can read the file at first. Open it
to others yourself; later updates keep the permissions you gave it.

While Talkies runs, a background check every 30 seconds publishes edits to the keys chosen at
connection time. Entries you add later stay on your computer, in a client dictionary too. Removing a word locally leaves
its shared copy in place. To publish a different selection, disconnect and create another file.
There is one publisher per file. Talkies checks the revision on reading and again just before replacement. If it detects an
external edit, publishing pauses and `status` reports it. It pauses as well while **Never send
anything** is on, and `publish` is refused then. What it writes is listed under
[What left this computer](guide.md#what-left-this-computer). A file service cannot guarantee an
atomic revision check across devices. Keep one writer and use a folder with version history
in case another writer changes the file at the same instant.

Renaming a client dictionary keeps publishing that dictionary. Removing it disconnects its
publisher and leaves the shared file as it was; the window names the file. Recreating the
dictionary, including Undo, does not reconnect it, and Undo says so. Publish again explicitly to share its words. To go on in the same file, so that
nobody has to follow another one, delete that file first.

## Follow the list

On another computer, after your file service has copied the file there, run

```
talkies shared-words follow ~/Shared/Talkies-words.json
talkies shared-words status
```

The status includes each proposed change, its local and shared spellings, whether it conflicts
with a personal edit, and a `revision`. The background check reads and validates updates without
changing your dictionary. Approve the revision after reviewing its changes

```
talkies shared-words apply REVISION
```

This adds new entries and updates entries whose previous imported spelling you have kept.
Personal conflicts stay as they are. Approve an individual conflict with its exact kind and key

```
talkies shared-words apply REVISION --use-shared 'words:plim see'
```

For a snippet, use `snippets:KEY` instead. Snippets can insert several lines, so review the entire
text before approving it. A file with control characters or ones that turn the direction of the
text is refused, so what you review is what you get. Changing the file invalidates an earlier approval. The next `status`
shows the new revision. Removing entries from the shared file never deletes them from a reader.
Words applied on a reader are saved in its configuration and remain available offline.

```
talkies shared-words disconnect
```

Disconnecting stops future updates and keeps your words. A write already in progress may finish. It leaves the shared file for its other
readers. Only one shared file can be connected on each computer at a time. The connection's path
and role are stored in `shared-words.json` under Talkies' local state folder. What a reader
approves goes into its personal dictionary, whichever dictionary it was published from.

## Limits

Talkies supplies the publishing, validation and reviewed import. Your existing file service
supplies transport and access controls. This is a single-publisher workflow with explicit
approval on readers. It does not provide simultaneous multi-writer merging, administrator
accounts, automatic approval, secret storage or revocation of words already imported.

Publisher checks run in their own background thread, so a slow shared volume does not delay
recording startup. Commands that explicitly read or approve the shared file wait for that file.
If a sync service creates its own conflict copies, resolve those in the file service first.
