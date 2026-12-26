# Client and project dictionaries

On Modes, open **Client and project dictionaries** to create a named list. Enter one spelling
per line, or `heard = written` (or `heard -> written`) for a replacement. Save it, then change a mode and select the
lists it should use. The normal Dictionary page remains your personal list. Its switch on each
mode controls whether those personal replacements are included.

Selected lists are applied in their displayed order after the personal list. If two lists have
the same spoken words, ignoring capitalization, the later list supplies the spelling. Lists
are shared definitions and can be selected in several modes. Clearing a named list removes its
words without changing the modes that select it. Saving a list under another name renames it, and
the modes that select it follow. Remove dictionary takes the list out of them, and Undo puts both
back. A new list can't take a name that is in use, and a list changed in another window since you
opened it isn't overwritten. An unselected list never contributes words.

When you correct a word in a dictation, Talkies offers to add it to the lists of its mode, by name,
and to the personal list only if the mode uses that one too. A word from a client's work reaches
the personal list, and with it every other dictation and meeting, only if you choose that.

The selection and words are fixed when dictation starts. Background chunks and the final
transcription receive that same set for backends that support acoustic vocabulary checking
(MLX Parakeet and the [local 4-bit Nano reader](nano-local-fast.md)), and cleanup applies the same replacements on every backend. Whisper keeps its
configured initial prompt. A change made
while speaking applies to the next dictation. Disabling dictionary spelling in a mode also
turns off its acoustic vocabulary hints. Names collected from the permitted project remain
controlled by the mode's project-name switch.

Notes, meetings and imported audio files use the personal dictionary. They do not inherit the
mode chosen for a dictation. Transcribing a dictation again uses its recorded mode and the
current definitions of that mode's named lists. A removed custom mode retains its selected
list names in History.

Take everything out includes named lists in Words and settings.json and the readable
Dictionary.md. Bring things in previews each list separately. A list differing from one already
on this computer is not preselected, so you can choose whether to replace it. Modes and their
list selections are also brought in, and find a list you have under the same name, whatever its
capitals. If you bring in a mode without its dictionary, the mode comes without that list and
Talkies says so.

For a file edited by hand, the equivalent settings are

```toml
[dictionaries]
Acme = { "plim see" = "Plimsy", "Kestrevo" = "Kestrevo" }

[modes."Acme work"]
level = "settings"
dictionaries = ["Acme"]
personal_dictionary = false
```

A dictionary supports up to 1,000 entries. The service validates names, entry sizes and duplicate
spoken forms before writing the file. Dictionary entries stay on this computer unless you
explicitly export or share the settings file.
