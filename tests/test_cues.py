"""Cue words (cues.py): where the text is cut, that no word is lost or under the wrong heading,
what is pasted, and that a dictation without cues has nothing of it."""

from __future__ import annotations

import json
import queue
import random
import wave
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
from test_macos import drain_all
from test_service import service
from test_web_app import NODE, run_page

from talkies import cues, heard, macos, modes, transforms, while_talking
from talkies.cues import Cut, Move
from talkies.overlay import _normalise_state, pill_content
from talkies.shortfall import CaptureClock
from talkies.wavparts import JOIN_SECONDS, end_part

AGENT = modes.CUE_LISTS["For an agent"]
GOAL, SEE, LEAVE, DONE = AGENT
RATE = 16000


def spoken(*parts: tuple[float, str], each: float = 0.4) -> list[dict]:
    """Lines as the model gives them, each from its second on, a word every ``each`` seconds."""

    lines = []
    for start, text in parts:
        times = [round(start + each * n, 2) for n in range(len(text.split()))]
        lines.append({"start": start, "end": times[-1] + each, "text": text, "words": times})
    return lines


def cut(lines: list[dict], *moves: tuple[float, int], text: str = "") -> list[tuple[int, str]]:
    text = text or " ".join(line["text"] for line in lines)
    found = cues.by_words(text, lines, cues.settled([Move(at, to) for at, to in moves]))
    return [(cue, words) for cue, words, _start, _end in found]


# ---- the moment of the key against the words' times --------------------------------------------

LINES = spoken((0.0, "Fix the login page."), (3.0, "It hangs on Safari."), (6.0, "Not the tests."))


def test_pressed_in_the_pauses_each_line_is_its_cues() -> None:
    assert cut(LINES, (2.2, 1), (5.4, 2)) == [
        (0, "Fix the login page."),
        (1, "It hangs on Safari."),
        (2, "Not the tests."),
    ]


@pytest.mark.parametrize("at", [1.25, 1.4, 1.6, 2.5, 3.0, 3.1, 3.4])
def test_the_word_being_said_ends_a_part_and_one_begun_after_a_pause_begins_it(at) -> None:
    # From the middle of "page." to just after "It" was begun.
    assert cut(LINES[:2], (at, 1)) == [(0, "Fix the login page."), (1, "It hangs on Safari.")]


# Synthetic speech as Parakeet timed it: after a pause a word has begun up to 0.4 s too early, and
# before one the last word up to 0.3 s too late. (the pauses in the sound, the words and times)
HEARD = [
    (
        [(2.99, 3.88), (6.3, 7.2), (8.9, 9.79)],
        "Fix@0.00 the@0.32 login@0.48 page@0.88 so@1.20 that@1.36 it@1.52 keeps@1.68 people@2.16 "
        "signed@2.48 in.@3.04 It@3.52 hangs@3.84 on@4.16 Safari@4.48 after@5.20 the@5.44 "
        "second@5.60 click.@6.08 Leave@6.96 the@7.36 tests@7.60 and@7.92 the@8.08 menu@8.24 "
        "alone.@8.72 It@9.52 is@9.76 done@9.92 when@10.24 all@10.48 of@10.64 them@10.88 "
        "pass.@11.20",
    ),
    (
        [(2.96, 3.39), (5.72, 6.2), (7.88, 8.3)],
        "Fix@0.00 the@0.32 login@0.48 page@0.88 so@1.20 that@1.36 it@1.52 keeps@1.68 people@2.16 "
        "signed@2.40 in.@2.80 It@3.20 hangs@3.36 on@3.68 Safari@4.00 after@4.72 the@4.96 "
        "second@5.12 click.@5.52 Leave@6.08 the@6.40 tests@6.64 and@6.88 the@7.04 menu@7.20 "
        "alone.@7.52 It@8.16 is@8.32 done@8.48 when@8.80 all@8.96 of@9.12 them@9.36 pass.@9.68",
    ),
]


@pytest.mark.parametrize(("pauses", "timed"), HEARD)
@pytest.mark.parametrize("off", [-0.35, -0.1, 0.05, "middle", "end", 0.2, 0.4])
def test_a_press_in_a_pause_or_beside_it_cuts_at_the_pause_whatever_the_models_times(
    pauses, timed, off
) -> None:
    words, times = zip(*(one.split("@") for one in timed.split()), strict=True)
    lines = [{"text": " ".join(words), "end": 12.0, "words": [float(at) for at in times]}]

    def press(start: float, end: float) -> float:
        if off == "middle":
            return (start + end) / 2
        if off == "end":
            return end
        return start + off if off < 0.1 else end + off

    cuts = cues.settled([Move(press(*one), n) for n, one in enumerate(pauses, 1)])
    found = cues.by_words(lines[0]["text"], lines, cuts, pauses)
    assert [one[1] for one in found] == [
        "Fix the login page so that it keeps people signed in.",
        "It hangs on Safari after the second click.",
        "Leave the tests and the menu alone.",
        "It is done when all of them pass.",
    ]


def test_in_the_middle_of_talk_without_a_pause_the_key_alone_says_where() -> None:
    line = spoken((0.0, "one two three four five six seven eight"))
    assert cut(line, (1.5, 1)) == [(0, "one two three four"), (1, "five six seven eight")]
    # A last short word, said and over before the key, stays where it was said.
    lines = spoken((0.0, "It crashes."), (1.6, "Always."), (3.4, "Leave the tests."))
    assert cut(lines, (2.0, 1)) == [(0, "It crashes. Always."), (1, "Leave the tests.")]


def test_two_presses_at_once_skip_a_cue_and_no_word_falls_between_them() -> None:
    line = spoken((0.0, "Fix the login page. Leave the tests alone."))
    for first in (1.3, 1.45, 1.6):
        found = cut(line, (first, 1), (first + 0.45, 2))
        assert [cue for cue, _words in found] == [0, 2]
        assert " ".join(words for _cue, words in found) == line[0]["text"]
    # On and straight back again is no move at all.
    assert cues.settled([Move(3.0, 1), Move(3.4, 0)]) == []
    # Time to say something between them: a cue of its own, however short.
    lines = spoken((0.0, "Shipped it."), (2.0, "Nothing."), (4.0, "The tests."))
    assert [words for _cue, words in cut(lines, (1.6, 1), (3.0, 2))] == [
        "Shipped it.",
        "Nothing.",
        "The tests.",
    ]


def test_back_to_a_cue_adds_to_it_and_the_list_keeps_its_order() -> None:
    moves = cues.settled([Move(2.2, 1), Move(5.4, 0)])
    raw = " ".join(line["text"] for line in LINES)
    text, parts = cues.parted(raw, LINES, None, None, AGENT, moves)
    assert text == raw
    assert [(one.name, one.raw, one.latest) for one in parts] == [
        (GOAL, "Fix the login page. Not the tests.", True),
        (SEE, "It hangs on Safari.", False),
    ]


def test_a_long_dictation_joined_from_pieces_is_cut_across_them() -> None:
    # The second piece went on with the sentence of the first: joined, its full stop is gone. A cut
    # just there gives each side back what was heard.
    lines = spoken((0.0, "Move the"), (0.9, "button."), (12.4, "because it hides. Not the menu."))
    joined = "Move the button because it hides. Not the menu."
    assert cut(lines, (13.5, 1), text=joined) == [
        (0, "Move the button because it hides."),
        (1, "Not the menu."),
    ]
    assert cut(lines, (12.0, 1), text=joined) == [
        (0, "Move the button."),
        (1, "because it hides. Not the menu."),
    ]


def test_whatever_the_moves_every_word_is_in_one_part_in_the_order_said() -> None:
    rng = random.Random(7)
    for _ in range(400):
        lines, at = [], rng.uniform(0, 2)
        for number in range(rng.randint(1, 6)):
            words = [f"w{number}x{n}" for n in range(rng.randint(1, 9))]
            times = []
            for _word in words:
                times.append(round(at, 2))
                at += rng.choice([0.15, 0.3, 0.5, 1.4])
            lines.append({"end": at, "text": " ".join(words), "words": times})
            at += rng.choice([0.0, 0.4, 3.0])
        presses = sorted(rng.uniform(0, at + 1) for _ in range(rng.randint(0, 7)))
        cueing = cues.Cueing(AGENT, iter(presses).__next__)
        for _press in presses:
            if not cueing.move(by := rng.choice([1, 1, 1, -1])):
                cueing.move(-by)
        raw = " ".join(line["text"] for line in lines)
        found = cues.by_words(raw, lines, cues.settled(cueing.moves))
        assert " ".join(one[1] for one in found) == raw


def test_a_line_without_word_times_is_never_guessed_at() -> None:
    lines = [*LINES[:2], {"start": 6.0, "end": 7.0, "text": "Not the tests."}]
    assert cues.by_words("x", lines, [Cut(2.2, 2.2, 1)]) is None
    lines[2]["words"] = [6.0]
    assert cues.by_words("x", lines, [Cut(2.2, 2.2, 1)]) is None


# ---- "next", said by itself ----------------------------------------------------------------------


def test_the_word_that_was_said_for_talkies_is_left_out_and_no_other() -> None:
    lines = spoken((0.0, "Fix the next page."), (3.0, "Next."), (4.5, "Next to it, a gap."))
    cueing = cues.Cueing(AGENT, lambda: 0.0)
    assert cueing.say_next(3.0, 3.4)
    raw = " ".join(line["text"] for line in lines)
    found = cues.by_words(raw, lines, cues.settled(cueing.moves))
    assert [one[1] for one in found] == ["Fix the next page.", "Next to it, a gap."]
    # The whole was heard without it: then nothing is taken out.
    del lines[1]
    found = cues.by_words("", lines, cues.settled(cueing.moves))
    assert [one[1] for one in found] == ["Fix the next page.", "Next to it, a gap."]


def test_said_and_pressed_at_once_is_one_move_and_at_the_end_it_is_a_word() -> None:
    now = [3.3]
    cueing = cues.Cueing(("Done", "Next", "Stuck"), lambda: now[0])
    cueing.move(1)
    assert not cueing.say_next(3.0, 3.4)
    assert cueing.present == 1 and len(cueing.moves) == 1
    assert cueing.say_next(9.0, 9.4) and cueing.present == 2
    assert not cueing.say_next(15.0, 15.4) and len(cueing.moves) == 2


def sound(*parts: tuple[float, bool]) -> np.ndarray:
    rng = np.random.default_rng(3)
    made = [rng.normal(0, 0.1 if loud else 0.0003, round(s * RATE)) for s, loud in parts]
    return np.concatenate(made).astype(np.float32)


@pytest.mark.parametrize(
    ("parts", "found"),
    [
        (((2.0, True), (0.7, False), (0.4, True), (0.7, False)), (2.7, 3.1)),
        (((0.7, False), (0.4, True), (0.7, False)), (0.7, 1.1)),
        (((2.0, True), (0.3, False), (0.4, True), (0.7, False)), None),  # it goes on
        (((2.0, True), (0.7, False), (0.4, True), (0.4, False)), None),  # and so may this
        (((0.7, False), (1.4, True), (0.7, False)), None),  # more than a word
        (((0.7, False), (0.05, True), (0.7, False)), None),  # a key
        (((2.0, False),), None),
    ],
)
def test_only_a_short_sound_with_quiet_on_both_sides_is_listened_to(parts, found) -> None:
    alone = cues.alone(heard.levels(sound(*parts), RATE), heard.FRAME)
    assert alone == (pytest.approx(found, abs=0.03) if found else None)


# ---- where in the file ---------------------------------------------------------------------------


def write(path, samples) -> None:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())


def test_a_press_is_a_place_in_the_file_also_after_a_pause(tmp_path) -> None:
    path, now = tmp_path / "a.wav", [100.0]
    clock = CaptureClock(path, sample_rate=RATE, channels=1, now=lambda: now[0])
    clock._watch = lambda _part: None
    clock.start()
    now[0] = 102.0  # a headset takes its time: nothing is in the file yet
    assert clock.place() == 0.0
    write(path, sound((0.5, True)))
    now[0] = 102.5
    assert clock.place() == pytest.approx(0.5, abs=0.02)
    now[0] = 105.5  # the file is a buffer behind; the clock isn't
    assert clock.place() == pytest.approx(3.5, abs=0.02)
    write(path, sound((4.0, True)))
    now[0] = 106.0
    clock.pause()
    end_part(path, silence=JOIN_SECONDS)
    now[0] = 400.0
    clock.resume()
    assert clock.place() == pytest.approx(5.0, abs=0.02)  # its second part begins here
    held = path.read_bytes()
    path.write_bytes(held + bytes(2 * RATE // 2))
    now[0] = 402.0
    assert clock.place() == pytest.approx(5.5, abs=0.02)
    now[0] = 403.0
    assert clock.place() == pytest.approx(6.5, abs=0.02)


# ---- a model without word times ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("at", "low", "high"),
    [
        (2.5, 2.4, 2.6),  # in the pause
        (1.8, 2.0, 2.2),  # as the last word was being said
        (3.3, 2.8, 3.0),  # a moment late
        (4.5, 4.2, 4.8),  # no quiet anywhere near
    ],
)
def test_the_recording_is_cut_in_the_quiet_nearest_the_key(at, low, high) -> None:
    levels = heard.levels(sound((2.0, True), (1.0, False), (3.0, True)), RATE)
    assert low <= cues.quiet_near(levels, heard.FRAME, at) <= high


class Whisper:
    """A model that says no more than how long what it was given lasts."""

    loaded, backend = True, "cpu"

    def __init__(self, text: str = "") -> None:
        self.text, self.given = text, []

    def transcribe(self, _path):
        return self.text, {"model": "fake"}

    def transcribe_samples(self, samples):
        self.given.append(round(len(samples) / RATE, 1))
        return [(0.0, 1.0, f"said {round(len(samples) / RATE)} seconds")]


def test_without_word_times_each_part_is_heard_by_itself(tmp_path) -> None:
    path, engine = tmp_path / "a.wav", Whisper()
    write(path, sound((2.0, True), (1.0, False), (3.0, True), (1.0, False)))
    moves = [Move(2.5, 1), Move(6.6, 2)]
    raw, parts = cues.parted("a b c", (), path, engine, AGENT, cues.settled(moves))
    assert [(one.name, one.raw) for one in parts] == [
        (GOAL, "said 2 seconds"),
        (SEE, "said 4 seconds"),
    ]  # and the quiet after the last is given to no model
    assert engine.given == [2.5, 4.1]
    assert raw == "said 2 seconds said 4 seconds"


def test_with_words_missing_once_it_was_cut_it_is_left_whole(tmp_path) -> None:
    path = tmp_path / "a.wav"
    write(path, sound((2.0, True), (1.0, False), (3.0, True)))
    raw = "ten words were heard when it was given whole before"
    assert cues.parted(raw, (), path, Whisper(), AGENT, [Cut(2.5, 2.5, 1)]) is None
    broken = SimpleNamespace(transcribe_samples=None)
    assert cues.parted("a", (), path, broken, AGENT, [Cut(2.5, 2.5, 1)]) is None


# ---- a whole dictation ---------------------------------------------------------------------------


class Timed:
    """A model with word times: ``lines`` as spoken() makes them."""

    loaded, backend = True, "mlx"

    def __init__(self, lines: list[dict]) -> None:
        self.lines = lines

    def transcribe(self, _path):
        return " ".join(line["text"] for line in self.lines), {"model": "fake"}

    def transcribe_words(self, _samples, **_options):
        return [(line["start"], line["end"], line["text"], line["words"]) for line in self.lines]


@pytest.fixture
def dictate(tmp_path, monkeypatch):
    """A hands-free dictation in a mode with the agent's cues: the lines, and when the key was
    pressed, to which cue."""

    instance = service(tmp_path, monkeypatch)
    instance.config.modes = {"Brief": {"cues": list(AGENT)}}
    instance.config.behavior.default_mode = "Brief"
    published: list[dict] = []
    monkeypatch.setattr("talkies.daemon.publish", published.append)

    def run(lines, *moves: tuple[float, int], app: str = "Ghostty", engine=None, **start):
        instance.transcriber = engine or Timed(lines)
        monkeypatch.setattr("talkies.daemon.window_app_name", lambda _target: app)
        request = {"command": "start", "mode": "dictation", "hands_free": True, **start}
        assert instance.handle(request)["ok"]
        active = instance.active
        write(active.path, sound((9.0, True)))
        if active.cues is not None:
            active.cues._moves = [Move(at, to) for at, to in moves]
        answer = instance.handle({"command": "stop"})
        row = instance.store.get(answer["transcript_id"])
        return answer["text"], row, json.loads(row["metadata_json"])

    run.service, run.published = instance, published
    return run


HEADED = f"## {GOAL}\nFix the login page.\n\n## {SEE}\nIt hangs on Safari."


def test_each_cue_is_a_heading_over_its_words_and_the_empty_ones_are_left_out(dictate) -> None:
    text, row, kept = dictate(LINES, (2.2, 1), (5.4, 3))
    assert text == f"{HEADED}\n\n## {DONE}\nNot the tests."
    assert row["text"] == text and row["raw_text"] == " ".join(line["text"] for line in LINES)
    assert dictate.service.injector.value == text
    assert [part["heading"] for part in kept["cues"]["parts"]] == [
        f"## {name}" for name in (GOAL, SEE, DONE)
    ]


@pytest.mark.parametrize("moves", [(), ((0.0, 1),), ((8.9, 1),), ((3.0, 1), (3.2, 0))])
def test_with_one_or_none_used_it_is_an_ordinary_dictation(dictate, moves) -> None:
    text, _row, kept = dictate(LINES, *moves)
    assert text == "Fix the login page. It hangs on Safari. Not the tests."
    assert "cues" not in kept


@pytest.mark.parametrize("app", ["Slack", "Mail", "Safari"])
def test_in_chat_and_mail_a_heading_is_a_plain_line(dictate, app) -> None:
    text, _row, _kept = dictate(LINES[:2], (2.2, 1), app=app)
    assert text.startswith(f"{GOAL}:\nFix the login page") and f"\n\n{SEE}:\nIt hangs" in text
    assert "#" not in text


def test_each_part_is_cleaned_by_itself(dictate) -> None:
    lines = spoken((0.0, "um fix it"), (3.0, "it's the menu scratch that it's the page"))
    text, _row, _kept = dictate(lines, (2.2, 1))
    assert "um" not in text.split() and "menu" not in text
    assert text.lower().startswith(f"## {GOAL}\nfix it".lower())


def test_all_taken_back_nothing_is_pasted(dictate) -> None:
    lines = spoken((0.0, "um"), (3.0, "It hangs."))
    text, _row, kept = dictate(lines, (2.2, 1))
    assert text == "It hangs." and "cues" not in kept  # one was left empty by the cleanup


def test_press_enter_is_taken_from_what_was_said_last(dictate) -> None:
    dictate.service.config.behavior.press_enter_command = True
    lines = spoken((0.0, "Fix the page."), (3.0, "It hangs."), (6.0, "And the menu. Press enter."))
    text, _row, kept = dictate(lines, (2.2, 1), (5.4, 0))
    assert text == f"## {GOAL}\nFix the page. And the menu.\n\n## {SEE}\nIt hangs."
    assert kept["submitted"]


def test_a_rewrite_gets_one_part_at_a_time_and_all_or_none_are_used(dictate, monkeypatch) -> None:
    given: list[str] = []

    def rewrite(text, app, instruction, **_options):
        given.append(text)
        fails = "Safari" in text and dictate.fails
        record = {"instruction": instruction, "seconds": 0.5, "model": "m", "original": text}
        if fails:
            return transforms.Rewrite(text, {**record, "fallback": "Too slow"}, "Too slow")
        return transforms.Rewrite(text.upper(), record)

    monkeypatch.setattr("talkies.daemon.rewrite", rewrite)
    dictate.service.config.modes["Brief"]["instruction"] = "Fix the grammar"
    dictate.fails = False
    text, _row, kept = dictate(LINES[:2], (2.2, 1))
    assert given == ["Fix the login page.", "It hangs on Safari."]
    assert text == f"## {GOAL}\nFIX THE LOGIN PAGE.\n\n## {SEE}\nIT HANGS ON SAFARI."
    assert kept["transform"]["original"] == HEADED and kept["transform"]["seconds"] == 1.0
    dictate.fails = True
    text, _row, kept = dictate(LINES[:2], (2.2, 1))
    assert text == HEADED and kept["transform"]["fallback"] == "Too slow"
    # Something new is written from all of it, headings and all.
    given.clear()
    dictate.service.config.modes["Brief"]["writes"] = "new"
    dictate(LINES[:2], (2.2, 1))
    assert given == [HEADED]


def test_without_cues_a_dictation_has_nothing_of_it(dictate, monkeypatch) -> None:
    dictate.service.config.modes = {}
    monkeypatch.setattr(cues.Listener, "start", lambda _self: pytest.fail("nobody asked"))
    text, _row, kept = dictate(LINES)
    assert text == "Fix the login page. It hangs on Safari. Not the tests."
    assert "cues" not in kept
    assert not any("next" in state for state in dictate.published)


def test_transcribed_again_it_keeps_its_headings(dictate) -> None:
    _text, row, _kept = dictate(LINES[:2], (2.2, 1))
    better = spoken((0.0, "Fix the log-in page."), (3.0, "It hangs on Safari."))
    dictate.service.transcriber = Timed(better)
    dictate.service.retry_transcript(row["id"])
    now = dictate.service.store.get(row["id"])
    assert now["text"] == HEADED.replace("login", "log-in")
    assert len(json.loads(now["metadata_json"])["cues"]["parts"]) == 2


def test_looked_over_each_cue_is_a_block(dictate) -> None:
    text, row, kept = dictate(LINES, (2.2, 1), (5.4, 3))
    found = cues.in_blocks(text, kept, kept.get("segments"))
    assert "\n\n".join(one.text for one in found) == text
    assert [cues.title(one.title) for one in found] == [GOAL, SEE, DONE]
    assert [(one.start, one.end) for one in found][1] == (3.0, 6.0)
    view = dictate.service.look.view(row["id"])
    starts = [view["sentences"][number] for number in view["blocks"]]
    assert [one["text"][: one["title"]] for one in starts] == [GOAL, SEE, DONE]
    # Changed by hand since: as any other text.
    assert cues.in_blocks("Something else.", kept, None)[0].text == "Something else."


def test_a_part_keeps_its_heading_when_its_first_sentence_is_left_out(dictate) -> None:
    lines = spoken((0.0, "Fix the login page. It is slow."), (4.0, "It hangs on Safari."))
    _text, row, _kept = dictate(lines, (3.4, 1))
    look = dictate.service.look
    view = look.view(row["id"])
    assert [one["text"] for one in view["sentences"]] == [
        f"{GOAL}\nFix the login page.",
        "It is slow.",
        f"{SEE}\nIt hangs on Safari.",
    ]
    done = look.paste(
        {"transcript_id": row["id"], "stamp": view["stamp"], "order": [[1], [2]], "copy": True}
    )
    assert done["ok"]
    assert dictate.service.injector.value == (
        f"## {GOAL}\nIt is slow.\n\n## {SEE}\nIt hangs on Safari."
    )


# ---- the key and the pill ------------------------------------------------------------------------

TAB, KEY_A, COMMAND, SHIFT = 48, 0, macos._COMMAND_FLAG, macos._SHIFT_FLAG


def test_tab_goes_on_and_back_only_while_the_cues_are_up() -> None:
    actions: list[str] = []
    listener = macos.MacHotkeyListener(actions.append)
    now, up = [100.0], [True]
    listener._moment = lambda: now[0]
    listener.cued = lambda: up[0]

    def press(code: int, flags: int = 0, *, again: bool = False) -> bool:
        kept = listener._on_event(macos._KEY_DOWN, code, flags, again)
        assert listener._on_event(macos._KEY_UP, code, flags, False) is kept
        drain_all(listener)
        return kept

    assert press(TAB) and press(TAB, SHIFT)
    assert actions == ["cue_next", "cue_back"]
    assert not press(TAB, COMMAND) and not press(TAB, macos._CONTROL_FLAG)
    assert not press(TAB, again=True)
    now[0] += 5
    assert not press(KEY_A) and not press(TAB)  # part of what is being typed
    now[0] += 5
    up[0] = False
    assert not press(TAB)
    now[0] += 5
    up[0], listener._tap_listen_only = True, True
    assert not press(TAB)
    assert actions == ["cue_next", "cue_back"]


def test_the_pill_has_the_present_cue_and_the_next(dictate, monkeypatch) -> None:
    monkeypatch.setattr(cues, "IS_MACOS", True)
    instance = dictate.service
    assert not cues.takes(instance)
    assert not instance.handle({"command": "cue_next"})["ok"]
    instance.handle({"command": "start", "mode": "dictation"})
    assert "next" not in instance._recording_state() and not cues.takes(instance)  # a key is held
    instance.handle({"command": "hands_free"})
    state = instance._recording_state()
    assert (state["message"], state["next"]) == (GOAL, f"⇥ {SEE}")
    content = pill_content(_normalise_state(state))
    assert (content.text, content.detail, content.clock) == (GOAL, f"⇥ {SEE}", False)
    assert instance.handle({"command": "cue_next"}) == {"ok": True, "cue": SEE}
    assert dictate.published[-1]["message"] == SEE
    for _ in range(5):
        instance.handle({"command": "cue_next"})
    assert (dictate.published[-1]["message"], dictate.published[-1]["next"]) == (DONE, "")
    assert instance.handle({"command": "cue_back"}) == {"ok": True, "cue": LEAVE}
    instance.active.warning = "Microphone is silent"
    assert instance._recording_state()["message"] == "Microphone is silent"
    instance.active.warning = None
    instance.active.pauses.begin(3.0)
    assert not cues.takes(instance)
    instance.handle({"command": "cancel"})


# ---- the lists -----------------------------------------------------------------------------------


def test_cue_words_as_typed() -> None:
    assert modes.cue_words(" Goal:, What I  see\n## Done when,goal,, ") == (GOAL, SEE, DONE)
    assert modes.cue_words("") == modes.cue_words(None) == modes.cue_words([]) == ()
    for wrong in ("Goal", "a,b,c,d,e,f,g", f"Goal, {'long ' * 6}", [1, 2]):
        with pytest.raises(ValueError):
            modes.cue_words(wrong)
    for ready in modes.CUE_LISTS.values():
        assert modes.cue_words(", ".join(ready)) == ready


def test_a_mode_keeps_its_cues_and_a_wrong_line_is_told_of() -> None:
    tables, mode = modes.changed({}, "Brief", {"cues": "Goal\nDone when"}, adding=True)
    assert mode.cues == (GOAL, DONE) and tables["Brief"]["cues"] == [GOAL, DONE]
    assert modes.from_table("Brief", tables["Brief"]) == mode
    tables, mode = modes.changed(tables, "Brief", {"cues": ""})
    assert mode.cues == () and "cues" not in tables["Brief"]
    assert modes.from_table("Brief", {"cues": "one"}).cues == ()
    assert "cue words" in modes.trouble("Brief", {"cues": "one"})
    assert not any(mode.cues for mode in modes.BUILT_IN.values())


@pytest.mark.parametrize(
    ("moves", "numbered"),
    [
        (
            ((2.0, 1), (6.0, 2)),
            [
                "Fix this function [1].",
                "It fails with this error [2].",
                "Leave this file [3] alone.",
            ],
        ),
        # Back at the first: a number is under the right heading, or only in the list below.
        (
            ((2.0, 2), (6.0, 0)),
            ["Fix this function [1]. Leave this file alone.", "It fails with this error [2]."],
        ),
    ],
)
def test_what_is_copied_while_talking_is_numbered_under_its_own_heading(moves, numbered) -> None:
    lines = spoken(
        (0.0, "Fix this function."),
        (3.0, "It fails with this error."),
        (7.0, "Leave this file alone."),
    )
    words = [word for line in lines for word in line["text"].split()]
    starts = [at for line in lines for at in line["words"]]
    cuts = cues.settled([Move(at, to) for at, to in moves])
    _raw, parts = cues.parted(" ".join(words), lines, None, None, AGENT, cuts)
    text = cues.put_together([replace(one, text=one.raw, heading="## x") for one in parts])
    copies = [while_talking.Copied(n, "x", at) for n, at in enumerate((0.5, 4.3, 7.5))]
    text, _copies = while_talking.place(text, copies, while_talking.Said(words, starts))
    assert [part.split("\n")[1] for part in text.split("\n\n")] == numbered


@pytest.mark.parametrize("still", [False, True])
def test_another_cue_comes_up_softly_and_at_once_under_reduced_motion(monkeypatch, still) -> None:
    mo = pytest.importorskip("talkies.macos_overlay")
    pytest.importorskip("AppKit")
    controller = mo.OverlayController(queue.Queue(), appearance="light", reduce_motion=still)
    controller.visible = True  # as if it were on the screen
    monkeypatch.setattr(controller, "place", lambda _width: None)
    faded = []
    monkeypatch.setattr(controller, "_fade_words", lambda: faded.append(controller.content.text))
    state = {"kind": "handsfree", "status": "recording", "started_at": 1.0, "action": "stop"}
    for message, then in ((GOAL, SEE), (GOAL, SEE), (SEE, LEAVE), (DONE, "")):
        controller.show({**state, "message": message, "next": then})
    assert faded == ([] if still else [SEE, DONE])
    assert controller.label.stringValue() == DONE


# ---- the window --------------------------------------------------------------------------------

BRIEF = """
const mode = (name, extra = {}) => ({
  name, built_in: false, level: "standard", instruction: "", language: "", writes: "", key: "",
  kinds: [], apps: [], switches: {}, base: {}, own: {}, cues: [], levels: [], ...extra,
});
const brief = mode("Brief", { cues: ["Goal", "Done when"] });
const view = (modes) => ({
  ok: true, default: "Everyday", next: "", kinds: [], languages: [], modes,
  cue_lists: [{ name: "An update", cues: ["Done", "Next", "Stuck"] }],
});
"""


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_the_keys_are_listed_only_when_a_mode_has_cues(tmp_path) -> None:
    result = run_page(
        tmp_path,
        BRIEF
        + """
const names = () => appKeys("Fn").flatMap(([, rows]) => rows.map(([name]) => name));
S.modes = view([mode("Everyday")]);
const without = names();
S.modes = view([mode("Everyday"), brief]);
return { without, cued: names().filter((name) => !without.includes(name)) };
""",
        search="?skin=mac&shell=mac",
    )
    assert result["cued"] == ["Next cue", "Back one cue"]


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_cue_words_are_chosen_typed_copied_and_come_back_with_a_removed_mode(tmp_path) -> None:
    result = run_page(
        tmp_path,
        BRIEF
        + """
const sent = [];
S.modes = view([mode("Everyday", { built_in: true }), brief]);
H.routes["/api/modes"] = ({ body }) => {
  sent.push(body);
  return view([mode("Everyday", { built_in: true })]);
};
const row = modeCuesRow(brief, S.modes);
S.modeOpen = "Brief";
await setModeText("cues", "Goal, Done when");
const unchanged = sent.length;
S.modeOpen = "";
await removeMode("Brief");
await takeBack("undo");
return { row, unchanged, back: sent.at(-1), about: modeAbout(brief) };
""",
    )
    assert 'value="Goal, Done when"' in result["row"] and "Your own" in result["row"]
    assert '<option value="Done, Next, Stuck">An update</option>' in result["row"]
    assert result["unchanged"] == 0
    assert result["back"]["fields"]["cues"] == ["Goal", "Done when"]
    assert result["about"].endswith("with cues for Goal and Done when")


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_in_a_list_headings_read_as_words_and_none_is_marked_as_a_correction(tmp_path) -> None:
    result = run_page(
        tmp_path,
        """
const text = "## Goal\\nFix the login.\\n\\n## Done when\\nIt stays.";
const item = { text, raw_text: "um fix the login it stays", metadata: { cues: { names: [] } } };
return { line: inLine(text), fixes: fixesIn(item), plain: inLine("Issue #4 is\\nopen") };
""",
    )
    assert result["line"] == "Goal: Fix the login. Done when: It stays."
    assert result["fixes"] is None and result["plain"] == "Issue #4 is open"
