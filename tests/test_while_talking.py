"""Copying while you talk (while_talking.py): which copy belongs to which "this", what is left
alone in doubt, and what is never taken from the clipboard. No real clipboard is read here."""

from __future__ import annotations

import json
import threading
import types

import pytest
from test_service import FakeCloudProvider, service

from talkies import finishing, macos_pasteboard, transforms, while_talking
from talkies.daemon import Daemon
from talkies.while_talking import Copied, Said

TEXT = "public.utf8-plain-text"
ASKED = "Why does this return null when this is set?"


def said(text: str, *starts: float) -> Said:
    """Words said half a second apart, or at ``starts``."""

    words = text.split()
    return Said(words, list(starts) or [0.5 * index for index in range(len(words))])


def copy(at: float, text: str = "x", app: str = "Safari", name: str = "") -> Copied:
    return Copied(0, text, at, app, name)


# ---- which "this" ------------------------------------------------------------------------------


def test_each_copy_goes_where_this_was_said() -> None:
    text, found = while_talking.place(ASKED, [copy(1.2), copy(3.3)], said(ASKED))
    assert text == "Why does [1] return null when [2] is set?"
    assert [one.placed for one in found] == [True, True]


@pytest.mark.parametrize(
    ("at", "belongs"),
    [
        (10.0 - while_talking.BEFORE - 0.01, False),
        (10.0 - while_talking.BEFORE, True),
        (10.0, True),
        (10.0 + while_talking.AFTER, True),
        (10.0 + while_talking.AFTER + 0.01, False),
    ],
)
def test_a_copy_belongs_only_to_a_word_said_near_it(at: float, belongs: bool) -> None:
    text, found = while_talking.place("fix this", [copy(at)], said("fix this", 9.5, 10.0))
    assert text == ("fix [1]" if belongs else "fix this")
    assert found[0].placed is belongs


def test_between_two_pointing_words_the_sentence_is_left_alone() -> None:
    words = said("is this like this", 0.0, 1.0, 1.5, 2.0)
    text, found = while_talking.place("is this like this", [copy(1.5)], words)
    assert text == "is this like this"
    assert not found[0].placed
    # Clearly nearer to one of them, it is that one's.
    assert while_talking.place("is this like this", [copy(1.1)], words)[0] == "is [1] like this"


def test_two_copies_at_one_word_are_both_kept() -> None:
    words = said("compare these for me", 0.0, 0.5, 1.0, 1.5)
    text, found = while_talking.place("Compare these for me.", [copy(0.6), copy(1.9)], words)
    assert text == "Compare [1] [2] for me."
    assert all(one.placed for one in found)


def test_close_together_each_word_gets_its_own_copy() -> None:
    words = said("move this here", 0.0, 0.4, 0.8)
    assert while_talking.place("Move this here.", [copy(0.5), copy(2.4)], words)[0] == (
        "Move [1] [2]."
    )


def test_a_later_copy_never_goes_to_an_earlier_word() -> None:
    assert while_talking.match([1.0, 1.1], [0.9, 3.0]) == [0, 0]
    assert while_talking.match([3.0, 3.1], [1.5, 3.05]) == [1, 1]
    assert while_talking.match([], [1.0]) == []
    assert while_talking.match([1.0], []) == [-1]


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("I think that the cache is stale", None),
        ("the function that returns null", None),
        ("so that it works", None),
        ("this morning it broke", None),
        ("here is the plan", None),
        ("here's the error", None),
        ("make it like that", "make it like [1]"),
        ("That's wrong, isn't it?", "[1]'s wrong, isn't it?"),
        ("fix that.", "fix [1]."),
        ("put it (here)", "put it ([1])"),
        ("यह क्या है?", "[1] क्या है?"),
        ("why is this function slow", "why is this function [1] slow"),
        ("why is this error message, again", "why is this error message [1], again"),
    ],
)
def test_only_a_word_that_points_is_replaced(before: str, after: str | None) -> None:
    words = before.split()
    index = next(i for i, word in enumerate(words) if while_talking._TOKEN.match(word)
                 and while_talking._plain(word).removesuffix("'s")
                 in {"this", "that", "here", "यह"})  # fmt: skip
    found = [copy(0.5 * index)]
    assert while_talking.place(before, found, said(before))[0] == (after or before)


def test_the_words_the_cleanup_took_out_take_their_copy_with_them() -> None:
    # "Fix this, scratch that, open this": the first was taken back, and the copy made at it is
    # not the second one's.
    heard = said("fix this scratch that open this", 0.0, 0.5, 1.5, 2.0, 4.0, 4.5)
    text, found = while_talking.place("Open this.", [copy(0.6), copy(4.6)], heard)
    assert text == "Open [2]."
    assert [one.placed for one in found] == [False, True]
    # Which of two is left can't be told: neither is touched.
    heard = said("this no this", 0.0, 1.0, 3.0)
    assert while_talking.place("This.", [copy(3.1)], heard)[0] == "This."


def test_hindi_written_in_latin_letters_still_has_its_word() -> None:
    heard = said("यह क्यों नहीं चलता")
    assert while_talking.place("yeh kyon nahin chalta", [copy(0.2)], heard)[0] == (
        "[1] kyon nahin chalta"
    )


# ---- without word times ------------------------------------------------------------------------


def _levels(*parts: tuple[float, bool]):
    import numpy as np

    return np.concatenate(
        [np.full(round(length * 100), 0.1 if loud else 0.0001) for length, loud in parts]
    )


def test_without_word_times_they_are_worked_out_over_the_sound() -> None:
    # Three seconds of silence between the two halves take no letters.
    found = while_talking.worked_out(
        "fix this now please", _levels((1, True), (3, False), (1, True)), 0.01
    )
    assert found is not None and found.guessed
    assert found.starts[1] < 1.0 < 4.0 < found.starts[3]


def test_a_guess_needs_the_other_words_to_be_far_off() -> None:
    words = said("does this need this")
    guessed = Said(words.words, [0.0, 0.5, 1.2, 1.7], guessed=True)
    assert while_talking.place("does this need this", [copy(0.5)], guessed)[0] == (
        "does this need this"
    )
    alone = Said(["fix", "this"], [0.0, 0.5], guessed=True)
    assert while_talking.place("fix this", [copy(0.9)], alone)[0] == "fix [1]"


def test_a_long_talk_without_word_times_is_not_guessed_at() -> None:
    levels = _levels((while_talking.GUESSED_SECONDS + 1, True))
    assert while_talking.worked_out("fix this", levels, 0.01) is None
    assert while_talking.place("fix this", [copy(0.5)], None)[0] == "fix this"


# ---- what follows ------------------------------------------------------------------------------


def _taken(text: str, **more) -> Copied:
    return while_talking._cut(copy(1.0, text, **more))


def test_the_copies_follow_under_their_numbers() -> None:
    found = [
        _taken("    return self._cache\n        .get(key)\n", app="Code", name="client.py"),
        _taken("  Use cached results "),
    ]
    assert while_talking.written(found) == (
        "\n\n[1] client.py, Code:\n    return self._cache\n        .get(key)"
        "\n\n[2] Safari: Use cached results"
    )


def test_a_long_copy_is_cut_and_both_the_text_and_its_chip_say_so() -> None:
    one = _taken("\n".join(f"line {n}" for n in range(212)))
    assert one.text.endswith("line 39") and one.lines == 212
    assert "[1] Safari, first 40 of 212 lines:\nline 0\n" in while_talking.written([one])
    assert while_talking.shown([one])["chips"] == [
        {"key": 0, "number": 1, "text": "Safari", "detail": "first 40 lines"}
    ]
    endless = _taken("x" * 50_000)
    assert len(endless.text) == while_talking.MAX_CHARS
    assert while_talking.written([endless]).startswith("\n\n[1] Safari, the first part:\nxx")
    assert _taken("\n".join("y" * 1000 for _ in range(20))).text.count("\n") == 6  # whole lines


def test_the_copies_can_be_taken_back_out_of_the_text() -> None:
    found = [
        _taken("a\n\nb", app="Code", name="client.py"),
        _taken("\n".join("line" for _ in range(99))),
        _taken("one line", app=""),
        _taken("z" * 9000, app="Notes"),
    ]
    found = [while_talking.replace(one, key=number) for number, one in enumerate(found)]
    text, kept = "Look at [1]." + while_talking.written(found), while_talking.record(found)
    assert while_talking.split(text, kept) == ("Look at [1].", while_talking.written(found))
    assert while_talking.restored(text, kept) == found
    assert while_talking.split("changed by hand", kept) == ("changed by hand", "")
    assert while_talking.restored("changed by hand", kept) == []
    assert while_talking.split("no copies", None) == ("no copies", "")


@pytest.mark.parametrize(
    ("title", "name"),
    [
        ("client.py — talkies", "client.py"),
        ("● client.py - talkies - Visual Studio Code", "client.py"),
        ("Re: your salary - Mail", ""),
        ("python3.12", ""),
        ("", ""),
    ],
)
def test_only_a_file_is_named_from_a_window_title(title: str, name: str) -> None:
    assert while_talking.file_named(title) == name


# ---- the clipboard -----------------------------------------------------------------------------


class Item:
    def __init__(self, kinds: dict[str, str]) -> None:
        self.kinds = kinds

    def types(self) -> list[str]:
        return list(self.kinds)

    def stringForType_(self, kind: str) -> str | None:  # noqa: N802
        return self.kinds.get(kind)


class Board:
    """A pasteboard, which counts how often its contents were read."""

    def __init__(self) -> None:
        self.count, self.reads, self.items = 7, 0, [Item({TEXT: "from before"})]

    def changeCount(self) -> int:  # noqa: N802
        return self.count

    def pasteboardItems(self) -> list[Item]:  # noqa: N802
        self.reads += 1
        return self.items

    def stringForType_(self, kind: str) -> str | None:  # noqa: N802
        return next((item.kinds[kind] for item in self.items if kind in item.kinds), None)

    def put(self, **kinds: str) -> None:
        self.items = [
            Item({TEXT if kind == "text" else kind: value for kind, value in kinds.items()})
        ]
        self.count += 1


@pytest.fixture
def board(monkeypatch) -> Board:
    made = Board()
    monkeypatch.setattr(macos_pasteboard, "_general", lambda: made)
    monkeypatch.setattr(macos_pasteboard, "before_own", [])
    return made


class Watched:
    """Copies looked at by hand, without a thread."""

    def __init__(self, monkeypatch) -> None:
        self.now: float | None = 1.0
        self.front = ("Safari", "")
        self.told: list[list[str]] = []
        monkeypatch.setattr(while_talking.Copies, "_watch", lambda _self: None)
        self.copies = while_talking.Copies(
            lambda: self.now,
            lambda found: self.told.append([one.text for one in found]),
            front=lambda: self.front,
        )
        self.copies.start()

    def texts(self) -> list[str]:
        self.copies.look()
        return [one.text for one in self.copies.found]


def test_only_what_is_copied_from_now_on_is_read(board, monkeypatch) -> None:
    watched = Watched(monkeypatch)
    assert watched.texts() == [] and board.reads == 0  # there before: not even looked at
    board.put(text="return null")
    assert watched.texts() == ["return null"] and board.reads == 1
    assert watched.texts() == ["return null"] and board.reads == 1
    assert watched.told == [["return null"]]
    watched.copies.stop()
    board.put(text="after the key came up")
    assert watched.texts() == ["return null"] and board.reads == 1
    assert macos_pasteboard.before_own == []


@pytest.mark.parametrize(
    "mark",
    [*macos_pasteboard.MARKERS, "com.agilebits.onepassword", "com.apple.is-remote-clipboard"],
)
def test_what_is_marked_as_secret_or_passing_is_never_taken(board, monkeypatch, mark) -> None:
    watched = Watched(monkeypatch)
    board.put(**{"text": "hunter2", mark: ""})
    assert watched.texts() == []


def test_a_password_manager_and_talkies_own_window_are_left_out(board, monkeypatch) -> None:
    watched = Watched(monkeypatch)
    for app in ("Passwords", "KeePassXC", "Talkies"):
        watched.front = (app, "")
        board.put(text=f"from {app}")
        assert watched.texts() == []


def test_a_picture_alone_is_left_out(board, monkeypatch) -> None:
    watched = Watched(monkeypatch)
    board.put(**{"public.png": "…"})
    assert watched.texts() == [] and watched.told == []


def test_talkies_own_changes_are_not_copies(board, monkeypatch) -> None:
    # A dictation begun while the one before it is pasted: that passes through the clipboard, and
    # what the user had there goes back, unmarked.
    watched = Watched(monkeypatch)
    with macos_pasteboard.own():
        board.put(text="the user's own, put back")
    assert watched.texts() == [] and board.reads == 0
    board.put(text="copied just before the next paste")
    with macos_pasteboard.own(), macos_pasteboard.own():
        board.put(text="a dictation")
    assert watched.texts() == ["copied just before the next paste"]


def test_paused_the_clipboard_is_the_users_own(board, monkeypatch) -> None:
    watched = Watched(monkeypatch)
    watched.now = None
    board.put(text="looked something up")
    assert watched.texts() == [] and board.reads == 0
    watched.now = 2.0
    assert watched.texts() == []


def test_a_chip_clicked_away_takes_its_copy_and_the_others_move_up(board, monkeypatch) -> None:
    watched = Watched(monkeypatch)
    for number, text in enumerate(("one", "two", "three")):
        watched.now = 5.0 * number
        board.put(text=text)
        watched.copies.look()
    first = watched.copies.found[0].key
    assert watched.copies.drop(first) and not watched.copies.drop(first)
    assert watched.told[-1] == ["two", "three"]
    chips = while_talking.shown(watched.copies.found)["chips"]
    assert [(chip["key"], chip["number"]) for chip in chips] == [(1, 1), (2, 2)]


def test_the_same_thing_copied_twice_at_once_is_one_copy(board, monkeypatch) -> None:
    watched = Watched(monkeypatch)
    board.put(text="again")
    watched.copies.look()
    watched.now = 1.5
    board.put(text="again")
    assert watched.texts() == ["again"]
    watched.now = 9.0
    board.put(text="again")
    assert watched.texts() == ["again", "again"]
    for number in range(20):
        watched.now = 10.0 + 3 * number
        board.put(text=f"thing {number}")
        watched.copies.look()
    assert len(watched.copies.found) == while_talking.MOST


# ---- a whole dictation -------------------------------------------------------------------------


class Timed:
    """A model with word times, which counts how often it was asked for them."""

    loaded, backend, asked = True, "mlx", 0

    def __init__(self, text: str) -> None:
        self.text = text

    def transcribe(self, _path):
        return self.text, {"model": "fake"}

    def transcribe_words(self, _samples, **_options):
        self.asked += 1
        words = self.text.split()
        return [(0.0, 9.0, self.text, [0.5 * index for index in range(len(words))])]


@pytest.fixture
def dictate(tmp_path, monkeypatch, board):
    """A dictation of ``text`` with copies at the seconds given: the service, and its answer."""

    import numpy as np

    monkeypatch.setattr(while_talking.Copies, "_watch", lambda _self: None)
    monkeypatch.setattr("talkies.platform.IS_MACOS", True)
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.copy_while_talking = True
    monkeypatch.setattr(while_talking, "_in_front", lambda: ("Safari", ""))
    sound = (np.random.default_rng(1).normal(0, 0.1, 16000 * 6) * 32767).astype("<i2").tobytes()
    header = types.SimpleNamespace(size=len(sound))

    def run(text: str, *copies: tuple[float, str], command: str = "stop", **start):
        instance.transcriber = Timed(text)
        instance.handle({"command": "start", "mode": "dictation", **start})
        active = instance.active
        import wave

        with wave.open(str(active.path), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(16000)
            out.writeframes(sound[: header.size])
        for at, copied in copies:
            if active.copies is not None:
                active.copies._clock = lambda at=at: at
            board.put(text=copied)
            if active.copies is not None:
                active.copies.look()
        return instance.handle({"command": command})

    run.service = instance
    return run


def test_a_click_on_a_chip_counts_while_the_dictation_before_is_finished(
    dictate, board, monkeypatch
) -> None:
    instance = dictate.service
    instance.handle({"command": "start", "mode": "dictation"})
    copies = instance.active.copies
    board.put(text="secret plan")
    copies.look()
    done = threading.Event()
    handle = instance.handle

    def told(request: dict) -> dict:
        try:
            return handle(request)
        finally:
            done.set()

    monkeypatch.setattr(instance, "handle", told)
    chip = while_talking.shown(copies.found)["chips"][0]
    daemon = types.SimpleNamespace(service=instance)
    with instance._operation_lock:  # held by whatever is still being finished
        Daemon._pill_action(daemon, f"{while_talking.DROP}:{chip['key']}")
        assert done.wait(5)
        assert copies.found == []
    assert handle({"command": while_talking.DROP, "copy": "nothing"}) == {"ok": False}
    handle({"command": "cancel"})
    assert handle({"command": while_talking.DROP, "copy": "0"}) == {"ok": False}


def _row(instance, answer) -> tuple[dict, dict]:
    row = instance.store.get(answer["transcript_id"])
    return row, json.loads(row["metadata_json"])


WHOLE = (
    "Why does [1] return null when [2] is set?\n\n"
    "[1] Safari: self._cache.get(key)\n\n[2] Safari: Use cached results"
)


def test_a_dictation_with_copies_is_pasted_with_them_and_kept_so(dictate) -> None:
    answer = dictate(ASKED, (1.2, "self._cache.get(key)"), (3.2, "Use cached results"))
    instance = dictate.service
    assert answer["status"] == "pasted"
    assert instance.injector.value == WHOLE
    row, metadata = _row(instance, answer)
    assert row["text"] == WHOLE and row["raw_text"] == ASKED
    assert [one["placed"] for one in metadata["copied"]] == [True, True]
    assert "self._cache" not in json.dumps(metadata)  # the text has it, once
    assert instance.store.own_words()[0]["text"] == WHOLE.partition("\n")[0]


def test_nobody_else_pays_for_the_word_times(dictate, board) -> None:
    dictate(ASKED)
    assert dictate.service.transcriber.asked == 0 and board.reads == 0


def test_off_the_clipboard_is_not_even_counted(dictate, monkeypatch) -> None:
    dictate.service.config.behavior.copy_while_talking = False
    monkeypatch.setattr(macos_pasteboard, "mark", lambda: pytest.fail("looked at"))
    answer = dictate(ASKED, (1.2, "self._cache.get(key)"))
    assert answer["text"] == ASKED


def test_a_copy_with_no_word_near_it_is_only_listed(dictate) -> None:
    answer = dictate("Have a look at the cache.", (1.0, "self._cache"))
    assert answer["text"] == "Have a look at the cache.\n\n[1] Safari: self._cache"


def test_only_the_words_said_count(dictate, monkeypatch) -> None:
    told = []
    monkeypatch.setattr("talkies.daemon.notify", lambda *said, **_: told.append(said))
    dictate("Fix this now", (0.6, "one two three four five six"))
    assert ("Dictation pasted", "3 words, 1 copy") in told


def test_a_rewrite_never_sees_what_was_copied_and_has_to_keep_the_numbers(
    dictate, monkeypatch
) -> None:
    instance = dictate.service
    given: list[str] = []
    answers = iter(["Why does [1] return null if [2] is set?", "Why does it return null?"])

    def ask(_local, system, prompt, **_options):
        given.append(system + prompt)
        return next(answers)

    monkeypatch.setattr("talkies.daemon.find_model", lambda *_a, **_k: types.SimpleNamespace(
        model="m", server="here"))  # fmt: skip
    monkeypatch.setattr("talkies.daemon.chat", ask)
    instance.config.behavior.check_edits = False
    instance.config.named_transforms = {"Shorter": "Make this shorter."}
    copies = (1.2, "self._cache.get(key)"), (3.2, "Use cached results")
    answer = dictate(ASKED, *copies, transform="Shorter")
    assert answer["text"].startswith("Why does [1] return null if [2] is set?\n\n[1] Safari: self")
    assert "Keep [1], [2]" in given[0]
    # The number lost: the words as said, with both.
    answer = dictate(ASKED, *copies, transform="Shorter")
    assert answer["text"] == WHOLE
    assert answer["metadata"]["transform"]["fallback"] == transforms.NUMBERS_LOST
    assert not any("_cache" in prompt or "cached" in prompt for prompt in given)


def test_the_copies_stay_under_whichever_version_history_is_asked_for(dictate, monkeypatch) -> None:
    instance = dictate.service
    given: list[str] = []
    answers = iter(
        [
            "Why does [1] return null if [2] is set?",
            "Why is [1] null when [2] is set?",
            "Why is it null?",
        ]
    )
    monkeypatch.setattr("talkies.daemon.find_model", lambda *_a, **_k: types.SimpleNamespace(
        model="m", server="here"))  # fmt: skip
    monkeypatch.setattr(
        "talkies.daemon.chat",
        lambda _local, system, prompt, **_o: given.append(system + prompt) or next(answers),
    )
    instance.config.behavior.check_edits = False
    instance.config.named_transforms = {"Shorter": "Make this shorter."}
    copies = (1.2, "self._cache.get(key)"), (3.2, "Use cached results")
    ident = dictate(ASKED, *copies, transform="Shorter")["transcript_id"]
    under = WHOLE.partition("\n\n")[2]
    text = lambda: str(instance.store.get(ident)["text"])  # noqa: E731
    assert instance.transform_transcript(ident, "undo")["text"] == text() == WHOLE
    instance.transform_transcript(ident, "retry")
    assert text() == f"Why is [1] null when [2] is set?\n\n{under}"
    # Rewritten without its numbers: nothing changes.
    assert not instance.transform_transcript(ident, "retry")["ok"]
    assert text() == f"Why is [1] null when [2] is set?\n\n{under}"
    assert len(given) == 3 and not any("_cache" in prompt for prompt in given)


def test_a_company_gets_the_sentence_and_not_the_copies(dictate, monkeypatch) -> None:
    instance = dictate.service
    cloud = FakeCloudProvider()
    cloud.complete = lambda _system, prompt, **_o: (
        cloud.prompts.append(prompt) or ("Why does [1] return null when [2] is set?")
    )
    monkeypatch.setattr(instance, "_cloud_choice", lambda: (True, cloud))
    instance.config.named_transforms = {"Tidy": "Fix the grammar."}
    copies = (1.2, "self._cache.get(key)"), (3.2, "Use cached results")
    assert dictate(ASKED, *copies, transform="Tidy")["text"] == WHOLE
    assert len(cloud.prompts) == 1 and "_cache" not in cloud.prompts[0]


def test_the_shadow_cleanup_gets_only_what_was_said(dictate, monkeypatch) -> None:
    given = []
    monkeypatch.setattr(dictate.service.shadow, "submit", lambda *said, **_: given.append(said))
    dictate(ASKED, (1.2, "secret plan"), (3.2, "more"))
    assert "secret plan" not in str(given)


def test_transcribed_again_the_copies_find_their_words_again(dictate) -> None:
    answer = dictate(ASKED, (1.2, "self._cache.get(key)"), (3.2, "Use cached results"))
    instance = dictate.service
    instance.transcriber = Timed("Why did this return null when this was set?")
    again = instance.retry_transcript(answer["transcript_id"])
    assert again["text"] == WHOLE.replace("does", "did").replace("is set", "was set")
    _row_, metadata = _row(instance, answer)
    assert [one["placed"] for one in metadata["copied"]] == [True, True]


def test_a_spoken_edit_leaves_the_copies_alone(dictate, monkeypatch) -> None:
    instance = dictate.service
    replaced = []
    instance.injector.replace_typed = lambda old, new, **_: replaced.append(new) or "keys"
    monkeypatch.setattr("talkies.unheard.missing", lambda *_a: False)
    instance.config.behavior.spoken_edits = True
    dictate("Send this on Tuesday", (0.6, "Tuesday is a holiday"))
    answer = dictate("Change Tuesday to Wednesday")
    assert answer["status"] == "edited", answer
    assert replaced == ["Send [1] on Wednesday\n\n[1] Safari: Tuesday is a holiday"]
    row = instance.store.recent(1)[0]
    assert row["text"] == replaced[0]
    back = instance.transform_transcript(row["id"], "undo_edit")
    assert back["text"] == "Send [1] on Tuesday\n\n[1] Safari: Tuesday is a holiday"


def test_a_fix_to_what_was_copied_is_not_learnt(dictate, monkeypatch) -> None:
    instance = dictate.service
    monkeypatch.setattr(
        "talkies.daemon.learn_corrections",
        lambda *_a, **_k: [{"heard": "cache", "written": "cash"}, {"heard": "fix", "written": "x"}],
    )
    row = instance.store.save(
        mode="dictation",
        text="fix [1]\n\n[1] Safari: cache",
        audio_path=None,
        note_path=None,
        metadata={},
        status="pasted",
    )
    added = instance._learn_from_edit(
        "fix [1]\n\n[1] Safari: cache", "…", row, None, said="fix [1]"
    )
    assert [pair["heard"] for pair in added] == ["fix"]


def test_fitted_to_the_cursor_only_the_sentence_changes(dictate, monkeypatch) -> None:
    instance = dictate.service
    instance.config.behavior.fit_cursor = True
    instance.injector.around_cursor = lambda _target: ("so ", " and more")
    dictate("Make this now.", (0.6, "Ends here."))
    assert instance.injector.value.endswith("\n\n[1] Safari: Ends here.")
    assert instance.injector.value.startswith("make [1] now.")


def test_an_exact_mode_keeps_its_words(dictate) -> None:
    instance = dictate.service
    answer = dictate(ASKED, (1.2, "a"), dictation_mode="Exact")
    assert answer["text"].startswith(ASKED) and answer["text"].endswith("[1] Safari: a")
    assert instance.transcriber.asked == 0


def test_the_stages_keep_the_words_said_apart(dictate) -> None:
    words = finishing.Words("raw", {}, "Fix [1]", copies=(copy(1.0, "Fix"),))
    assert while_talking.follow(words).said == "Fix [1]"
    assert finishing.Words("raw", {}, "Fix").said == "Fix"
