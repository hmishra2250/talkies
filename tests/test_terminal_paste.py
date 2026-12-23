import subprocess

import pytest

from talkies import terminal_paste
from talkies.terminal_paste import (
    Pane,
    Process,
    clean,
    holds_line_breaks,
    in_front,
    inside,
    pieces,
    plan,
    processes,
)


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
    Process(100, 1, 100, 0, "??", "Terminal"),
    Process(110, 100, 110, 130, "ttys001", "login"),
    Process(120, 110, 120, 130, "ttys001", "zsh"),
    Process(130, 120, 130, 130, "ttys001", "claude"),
    Process(131, 130, 130, 130, "ttys001", "node"),  # a helper in the same group
    Process(900, 1, 900, 900, "ttys009", "ssh"),  # another app's
]
SSH = [
    Process(140, 100, 140, 150, "ttys002", "zsh"),
    Process(150, 140, 150, 150, "ttys002", "ssh"),
]
TMUX = [
    Process(100, 1, 100, 0, "??", "Terminal"),
    Process(120, 100, 120, 120, "ttys001", "tmux"),
    Process(500, 1, 500, 0, "??", "tmux"),  # its server, with the panes' programs below it
    Process(510, 500, 510, 520, "ttys005", "zsh"),
    Process(520, 510, 520, 520, "ttys005", "claude"),
    Process(530, 500, 530, 530, "ttys006", "python3"),
]


@pytest.fixture
def system(monkeypatch):
    def running(rows, panes=None) -> None:
        monkeypatch.setattr(terminal_paste, "processes", lambda: rows)
        monkeypatch.setattr(terminal_paste, "tmux_panes", lambda: panes or {})

    return running


def test_the_program_in_front_is_the_leader_of_the_foreground_group() -> None:
    assert [row.name for row in in_front(100, TERMINAL)] == ["claude"]


def test_line_breaks_are_kept_only_when_every_tab_is_known_to_hold_them(system) -> None:
    system(TERMINAL)
    assert holds_line_breaks(100)
    assert not holds_line_breaks(None)
    assert not holds_line_breaks(555)
    system([*TERMINAL, *SSH])
    assert not holds_line_breaks(100)


def test_tmux_is_looked_through_to_the_pane_it_shows(system) -> None:
    system(TMUX, {"ttys001": Pane("%0", "ttys005")})
    assert holds_line_breaks(100)
    system(TMUX, {"ttys001": Pane("%1", "ttys006")})
    assert not holds_line_breaks(100)
    system(TMUX)  # a server it can't ask
    assert not holds_line_breaks(100)


def test_what_is_inside_a_terminal_tells_two_panes_apart(system) -> None:
    system(TMUX, {"ttys001": Pane("%0", "ttys005")})
    first = inside(100)
    system(TMUX, {"ttys001": Pane("%1", "ttys006")})
    assert first != inside(100)
    assert first and inside(100)


def test_nothing_inside_is_not_the_same_as_not_knowing(system) -> None:
    system(TERMINAL)
    assert inside(100) == frozenset()
    system([*TERMINAL, *SSH])  # what is at the far end can't be seen
    assert inside(100) is None
    system(TMUX)
    assert inside(100) is None
    assert inside(None) is None
    assert inside(555) is None


def test_nothing_is_known_when_the_processes_cant_be_read(monkeypatch) -> None:
    def fails():
        raise subprocess.TimeoutExpired("ps", 2)

    monkeypatch.setattr(terminal_paste, "processes", fails)
    assert not holds_line_breaks(100)
    assert inside(100) is None


def test_processes_are_read_as_macos_and_linux_write_them(monkeypatch) -> None:
    listed = (
        "  100     1   100     0 ??      /Applications/Terminal.app/Contents/MacOS/Terminal\n"
        "  120   100   120   130 ttys001 -zsh\n"
        "  130   120   130   130 ttys001 claude\n"
        "  140   100   140   140 pts/3   tmux: client\n"
        "garbage\n"
    )

    def run(command, **_kwargs):
        text = listed if command[0] == "ps" else "/dev/pts/3 %4 /dev/pts/9\nbroken\n"
        return subprocess.CompletedProcess(command, 0, stdout=text, stderr="")

    monkeypatch.setattr(terminal_paste.subprocess, "run", run)
    monkeypatch.setattr(terminal_paste.shutil, "which", lambda _name: "/bin/tmux")
    assert [row.name for row in processes()] == ["Terminal", "zsh", "claude", "tmux"]
    assert terminal_paste.tmux_panes() == {"pts/3": Pane("%4", "pts/9")}
    assert inside(100) == {"pts/3 %4"}
