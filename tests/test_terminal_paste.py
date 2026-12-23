import subprocess

import pytest

from talkies import terminal_paste
from talkies.terminal_paste import clean, holds_line_breaks, pieces, plan, programs


def _long(words: int) -> str:
    return " ".join(f"word{number}" for number in range(words)) + "."


def test_a_short_dictation_is_one_paste() -> None:
    assert plan("Fix the login page.", line_breaks=True) == ["Fix the login page."]
    assert plan("", line_breaks=True) == []


def test_a_long_dictation_is_cut_between_words_and_loses_nothing() -> None:
    text = _long(500)
    cut = plan(text, line_breaks=False)
    assert len(cut) > 1
    assert "".join(cut) == text
    assert all(len(piece) <= terminal_paste.PIECE_CHARACTERS for piece in cut)
    assert all(piece.endswith(" ") for piece in cut[:-1])


def test_a_long_dictation_is_one_paste_when_it_neednt_stay_readable() -> None:
    text = _long(500)
    assert plan(text, line_breaks=False, readable=False) == [text]


def test_no_piece_holds_more_line_breaks_than_stay_in_view() -> None:
    text = "\n".join(f"- item {number}" for number in range(12))
    cut = plan(text, line_breaks=True)
    assert "".join(cut) == text
    assert all(piece.count("\n") <= terminal_paste.PIECE_BREAKS for piece in cut)
    assert all(piece.strip() for piece in cut)


def test_length_counts_an_emoji_as_the_tools_do() -> None:
    cut = pieces("😀 " * 400)
    assert "".join(cut) == "😀 " * 400
    assert all(len(piece.encode("utf-16-le")) // 2 <= 700 for piece in cut)


@pytest.mark.parametrize("word", ["x" * 2000, "नमस्ते" * 300, "👩‍👩‍👧" * 200, "é" * 900])
def test_one_very_long_word_is_never_cut_inside_a_character(word: str) -> None:
    cut = pieces(f"See {word} now")
    assert "".join(cut) == f"See {word} now"
    for piece in cut[1:]:
        assert piece[0] not in "\u200d\u0301\u094d\u0947\u0938"[:4]
    assert all(not piece.endswith(("\u200d", "\u094d")) for piece in cut[:-1])


def test_trailing_line_breaks_stay_with_the_words_before_them() -> None:
    assert pieces("one\n\n\n\n\n", breaks=2)[-1].strip() == "one"


@pytest.mark.parametrize(
    "text",
    ["one\ntwo", "one\r\ntwo", "one\rtwo", "one\u2028two", "one \n\n two", "\none\ntwo\n"],
)
def test_line_breaks_become_spaces_where_they_could_be_return(text: str) -> None:
    assert plan(text, line_breaks=False) == ["one two"]


def test_nothing_a_terminal_takes_as_a_key_gets_through() -> None:
    ends_the_paste = "one\x1b[201~\rtwo\x03\x04\x7f\x9b"
    for held in (True, False):
        sent = clean(ends_the_paste, line_breaks=held)
        assert not any(ord(c) < 32 and c != "\n" or 127 <= ord(c) < 160 for c in sent)
    assert "\n" not in clean(ends_the_paste, line_breaks=False)
    assert "\t" not in clean("a\tb", line_breaks=False)  # Tab completes in a shell


TERMINAL = [
    (100, 1, 100, 0, "Terminal"),
    (110, 100, 110, 130, "login"),
    (120, 110, 120, 130, "zsh"),
    (130, 120, 130, 130, "claude"),
    (131, 130, 130, 130, "node"),  # a helper in the same group
    (900, 1, 900, 900, "ssh"),  # another app's
]


def test_the_program_in_front_is_the_leader_of_the_foreground_group() -> None:
    assert programs(100, lambda: TERMINAL) == {"claude"}


def test_line_breaks_are_kept_only_when_every_tab_is_known_to_hold_them() -> None:
    assert holds_line_breaks(100, processes=lambda: TERMINAL)
    second = [*TERMINAL, (140, 100, 140, 150, "zsh"), (150, 140, 150, 150, "ssh")]
    assert not holds_line_breaks(100, processes=lambda: second)
    assert not holds_line_breaks(None)
    assert not holds_line_breaks(555, processes=lambda: TERMINAL)


def test_line_breaks_are_not_kept_when_the_processes_cant_be_read() -> None:
    def fails():
        raise subprocess.TimeoutExpired("ps", 2)

    assert not holds_line_breaks(100, processes=fails)


def test_processes_are_read_as_macos_and_linux_write_them(monkeypatch) -> None:
    listed = (
        "  100     1   100     0 /Applications/Terminal.app/Contents/MacOS/Terminal\n"
        "  120   100   120   130 -zsh\n"
        "  130   120   130   130 claude\n"
        "garbage\n"
    )
    monkeypatch.setattr(
        terminal_paste.subprocess,
        "run",
        lambda *_a, **_k: subprocess.CompletedProcess([], 0, stdout=listed, stderr=""),
    )
    assert [row[4] for row in terminal_paste._processes()] == ["Terminal", "zsh", "claude"]
    assert holds_line_breaks(100)
