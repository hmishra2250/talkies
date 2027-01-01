"""Learning from fixes made where a dictation was pasted (field_watch.py): finding the dictation in
the field again, what a fix suggests, the watch itself, the service keeping the suggestions,
and the Linux helper's side. Every text here is invented."""

from __future__ import annotations

import errno
import io
import json
import os
import subprocess
import sys
import textwrap
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_service import FakeTranscriber, service

from talkies import daemon, dictionary_offers, field_watch, linux_context
from talkies.config import load_config

PASTED = "ask kriya about the zephyr in build"


# --- finding the dictation again ----------------------------------------------------------------


def test_the_dictation_is_found_between_its_neighbours_after_a_fix() -> None:
    field = f"Morning all. {PASTED} before Friday.\nThanks"
    anchor = field_watch.locate(field, PASTED, cursor=field.index(" before"))
    assert anchor is not None and anchor.before.endswith("Morning all. ")
    assert anchor.after.startswith(" before Friday.")
    fixed = field.replace("kriya", "Priya").replace("zephyr in", "Zephyrine")
    assert field_watch.edited_region(fixed, anchor) == "ask Priya about the Zephyrine build"


def test_pasted_at_the_end_of_a_field_takes_what_follows_too() -> None:
    field = f"Notes: {PASTED}"
    anchor = field_watch.locate(field, PASTED)
    assert anchor.after == ""
    later = field.replace("kriya", "Priya") + " and then lunch"
    assert (
        field_watch.edited_region(later, anchor)
        == "ask Priya about the zephyr in build and then lunch"
    )


def test_the_copy_nearest_the_cursor_is_the_one_pasted() -> None:
    field = f"{PASTED}\n---\n{PASTED}"
    second = field.rindex(PASTED)
    anchor = field_watch.locate(field, PASTED, cursor=len(field))
    assert anchor.start == second
    assert field_watch.locate(field, PASTED, cursor=len(PASTED)).start == 0


def test_nothing_is_found_when_the_field_was_cleared_or_rewritten() -> None:
    field = f"Hi there. {PASTED}. Bye"
    anchor = field_watch.locate(field, PASTED)
    assert field_watch.edited_region("", anchor) is None  # sent, or cleared
    assert field_watch.edited_region("Something else entirely", anchor) is None
    assert field_watch.locate("unrelated text", PASTED) is None  # the app changed it on the way in
    assert field_watch.locate("", PASTED) is None
    long = field.replace(PASTED, PASTED + " and " + "more words " * 40)
    assert field_watch.edited_region(long, anchor) is None  # new writing, not a fix


# --- what a fix suggests ------------------------------------------------------------------------


def test_a_fix_in_the_app_suggests_the_names_and_terms() -> None:
    from talkies.text import learn_corrections

    fixed = "ask Priya about the Zephyrine build"
    assert learn_corrections(PASTED, fixed) == [
        {"heard": "kriya", "written": "Priya"},
        {"heard": "zephyr in", "written": "Zephyrine"},
    ]
    # Ordinary word fixes, a rewrite, or more typed after it suggest nothing.
    assert learn_corrections("their going home", "they're going home") == []
    assert learn_corrections(PASTED, "never mind, I'll call them tomorrow instead") == []
    assert learn_corrections(PASTED, PASTED + " and then lunch") == []


# --- the watch ----------------------------------------------------------------------------------


class FakeField:
    def __init__(self, value: str, cursor: int | None = None) -> None:
        self.value = value
        self._cursor = cursor
        self.has_focus = True
        self.reads = 0
        self.script: dict[int, str] = {}  # poll number -> the field's text from then on
        self.polls = 0

    def read(self) -> str | None:
        self.reads += 1
        return self.value

    def cursor(self) -> int | None:
        return self._cursor

    def focused(self) -> bool:
        self.polls += 1
        if self.polls in self.script:
            self.value = self.script[self.polls]
        return self.has_focus


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        self.now += 1.0
        return self.now


class NoWait(threading.Event):
    """stop.wait returns at once (the poll), unless set."""

    def wait(self, timeout=None) -> bool:
        return self.is_set()


def test_the_watch_reports_a_fix_that_stands_and_when_the_focus_leaves() -> None:
    field = FakeField(f"Hi. {PASTED}")
    field.script = {2: f"Hi. {PASTED.replace('kriya', 'Priya')}"}
    seen: list[str] = []

    def leave_at_poll_6() -> bool:
        field.polls += 1
        if field.polls in field.script:
            field.value = field.script[field.polls]
        if field.polls == 6:
            field.value = (
                f"Hi. {PASTED.replace('kriya', 'Priya').replace('zephyr in', 'Zephyrine')}"
            )
            return False
        return True

    field.focused = leave_at_poll_6
    field_watch.watch(field, PASTED, seen.append, NoWait(), clock=Clock())
    assert seen == [
        "ask Priya about the zephyr in build",  # once it has stood for two looks
        "ask Priya about the Zephyrine build",  # and once more as the focus left
    ]


def test_the_watch_ends_at_its_time_limit_and_reports_nothing_unchanged() -> None:
    field = FakeField(f"Hi. {PASTED}")
    seen: list[str] = []
    ended = field_watch.watch(field, PASTED, seen.append, NoWait(), clock=Clock(), seconds=10)
    assert seen == [] and field.polls == 10 and ended == field_watch.UNCHANGED


def test_a_watch_whose_field_lacks_the_dictation_reads_once_and_stops() -> None:
    field = FakeField("a field that doesn't hold it")
    ended = field_watch.watch(field, PASTED, lambda _region: None, NoWait(), clock=Clock())
    assert field.reads == 1 and field.polls == 0 and ended == field_watch.NOT_THERE
    field.value = None  # a password field, or an app that doesn't say
    ended = field_watch.watch(field, PASTED, lambda _region: None, NoWait(), clock=Clock())
    assert ended == field_watch.UNREADABLE


def test_stopping_the_watch_looks_once_more() -> None:
    field = FakeField(f"Hi. {PASTED}")
    stop = NoWait()
    seen: list[str] = []

    def focused() -> bool:
        field.value = f"Hi. {PASTED.replace('kriya', 'Priya')}"
        stop.set()  # the next dictation started
        return True

    field.focused = focused
    field_watch.watch(field, PASTED, seen.append, stop, clock=Clock())
    assert seen == ["ask Priya about the zephyr in build"]


# --- in a terminal ------------------------------------------------------------------------------

SAID = (
    "look at the worker that reads jobs from radish and tell me why it stops after the first "
    "failure instead of trying the next job"
)
ABOVE = "● Done. The tests pass now.\n\n"


def framed(text: str) -> str:
    """A coding agent's input box, 60 columns wide."""

    lines = textwrap.wrap(text, 54) or [""]
    body = "".join(f"│ {'>' if i == 0 else ' '} {line:<54} │\n" for i, line in enumerate(lines))
    return f"╭{'─' * 58}╮\n{body}╰{'─' * 58}╯\n  ? for shortcuts\n"


def sent(text: str, answer: str = "✻ Thinking…") -> str:
    return "> " + "\n  ".join(textwrap.wrap(text, 56)) + f"\n\n{answer}\n\n" + framed("")


def watched(said: str, *screens: tuple[int, str]) -> tuple[list[str], str]:
    """What the watch reports for a screen that looks like this from each second on."""

    class Screen(FakeField):
        now = 0.0

        def read(self) -> str:
            return [screen for at, screen in screens if self.now >= at][-1]

    class Seconds(threading.Event):
        def wait(self, timeout=None) -> bool:
            field.now += timeout or 0
            return False

    field, seen = Screen(""), []
    ended = field_watch.watch(field, said, seen.append, Seconds(), clock=lambda: field.now)
    return seen, ended


@pytest.mark.parametrize("said", [SAID, "restart radish and run the tests"])
def test_a_fix_in_an_agents_box_is_seen_though_the_message_was_sent(said: str) -> None:
    fixed = said.replace("radish", "redis")
    seen, ended = watched(
        said,
        (0, ABOVE + framed(said)),
        (8, ABOVE + framed(said.replace("radish", "r"))),  # being typed
        (9, ABOVE + framed(fixed)),
        (11, ABOVE + sent(fixed)),
        (20, ABOVE + sent(fixed, "● It stops because the error is raised. " * 20)),
    )
    assert seen == [fixed] and ended == field_watch.CHANGED


def test_a_fix_sent_a_second_later_is_still_seen() -> None:
    fixed = SAID.replace("radish", "redis")
    seen, _ = watched(
        SAID, (0, ABOVE + framed(SAID)), (3, ABOVE + framed(fixed)), (4, framed("") + "$ ")
    )
    assert seen == [fixed]


@pytest.mark.parametrize(
    "screens",
    [
        [(3, sent(SAID))],
        [(3, framed(SAID + " and then commit it")), (9, sent(SAID + " and then commit it"))],
        [(3, framed("")), (6, framed("what is left to do on the importer"))],
    ],
    ids=["sent", "more typed", "cleared"],
)
def test_a_dictation_left_as_it_was_is_no_fix(screens) -> None:
    seen, ended = watched(SAID, (0, ABOVE + framed(SAID)), *((t, ABOVE + s) for t, s in screens))
    assert seen == [] and ended == field_watch.UNCHANGED


def test_a_long_scrollback_is_read_from_its_end(monkeypatch) -> None:
    from talkies import context

    text = "x" * 500_000 + f" {PASTED}"
    values = {"count": len(text), "secure": False}
    monkeypatch.setattr(context, "_secure", lambda _: False)
    monkeypatch.setattr(context, "_get", lambda _, name: values.get(name))
    monkeypatch.setattr(context, "_piece", lambda _, start, length: text[start : start + length])
    monkeypatch.setattr(context, "selected_range", lambda _: (len(text), 0))
    monkeypatch.setitem(
        sys.modules,
        "ApplicationServices",
        SimpleNamespace(kAXNumberOfCharactersAttribute="count", kAXValueAttribute="value"),
    )
    field = object.__new__(context.MacField)
    field._element = object()
    assert field.read().endswith(PASTED) and len(field.read()) == context.VALUE_LIMIT
    assert field.cursor() == context.VALUE_LIMIT


# --- the service -------------------------------------------------------------------------------


class Misheard(FakeTranscriber):
    def transcribe(self, _path: Path):
        return PASTED, {"model": "fake"}


def _dictate(instance) -> int:
    instance.handle({"command": "start", "mode": "dictation"})
    return instance.handle({"command": "stop"})["transcript_id"]


def _learning_service(tmp_path: Path, monkeypatch, fixed: str | None):
    instance = service(tmp_path, monkeypatch)
    instance.transcriber = Misheard()
    instance.config.styles = {}
    watched: list[tuple] = []
    notes: list[tuple] = []
    monkeypatch.setattr(daemon, "notify", lambda *args, **_kw: notes.append(args))

    def fake_watch(target, pasted, on_region, stop):
        watched.append((target, pasted))
        if fixed is not None:
            on_region(fixed)

    monkeypatch.setattr(daemon, "watch_field", fake_watch)
    return instance, watched, notes


def _wait_for(condition) -> None:
    for _ in range(200):
        if condition():
            return
        threading.Event().wait(0.01)


def test_a_fix_in_the_app_is_offered_and_kept_until_answered(tmp_path: Path, monkeypatch) -> None:
    instance, watched, notes = _learning_service(
        tmp_path, monkeypatch, "ask Priya about the Zephyrine build"
    )
    transcript_id = _dictate(instance)
    _wait_for(lambda: len(instance._learned) == 2)
    assert watched == [("42", PASTED)]
    suggestions = instance.handle({"command": "learned"})["suggestions"]
    assert [(s["heard"], s["written"], s["transcript_id"]) for s in suggestions] == [
        ("kriya", "Priya", transcript_id),
        ("zephyr in", "Zephyrine", transcript_id),
    ]
    # The notification names no word: it can be logged, and seen by anyone near the screen.
    assert [note[0] for note in notes if "dictionary" in note[0]] == [
        "Add a word to your dictionary?"
    ]
    assert not [note for note in notes if any("Priya" in part for part in note)]
    status = instance.handle({"command": "status"})
    assert status["learned"] == 2
    revision = status["learned_revision"]
    # Added from the Dictionary: no longer suggested. Dismissed: gone too. Nothing was saved
    # of the field, and the History item keeps what was pasted.
    instance.handle({"command": "set_replacement", "phrase": "kriya", "replacement": "Priya"})
    assert load_config().replacements["kriya"] == "Priya"
    assert instance.handle({"command": "status"})["learned_revision"] != revision
    left = instance.handle(
        {"command": "dismiss_learned", "heard": "zephyr in", "written": "Zephyrine"}
    )
    assert left["suggestions"] == [] and instance.handle({"command": "status"})["learned"] == 0
    assert instance.store.get(transcript_id)["text"] == PASTED


def _no_room(*_args) -> None:
    raise OSError(errno.ENOSPC, "No space left on device")


def test_a_fix_is_not_suggested_again_once_the_user_says_so(tmp_path: Path, monkeypatch) -> None:
    fixed = "ask Priya about the zephyr in build"
    instance, _watched, notes = _learning_service(tmp_path, monkeypatch, fixed)

    def offered(service) -> list[str]:
        at = _dictate(service)
        _wait_for(lambda: at not in service._learning_sources)
        return [item["written"] for item in service.handle({"command": "learned"})["suggestions"]]

    def asked(notes: list[tuple]) -> int:
        return sum("dictionary" in note[0] for note in notes)

    answer = {"command": "dismiss_learned", "heard": "kriya", "written": "Priya", "lists": [""]}
    assert offered(instance) == ["Priya"]
    assert instance.handle(answer)["suggestions"] == []  # "Not now"
    assert offered(instance) == ["Priya"] and asked(notes) == 2
    with monkeypatch.context() as disk:  # not kept: said, and the suggestion stays
        disk.setattr(dictionary_offers.os, "replace", _no_room)
        failed = instance.handle({**answer, "never": True})
        assert not failed["ok"] and "disk is full" in failed["error"]
        assert [item["written"] for item in instance.learned()["suggestions"]] == ["Priya"]
    left = instance.handle({**answer, "never": True})
    assert left["suggestions"] == [] and left["refused"] == 1
    assert offered(instance) == [] and asked(notes) == 2
    # For another client's dictionary it is a question of its own.
    pair = {"heard": "Kriya", "written": "Priya"}
    assert instance.unwanted(pair) and not instance.unwanted({**pair, "lists": ["Acme"]})
    # Kept over a restart, until taken back.
    again, _watched, more = _learning_service(tmp_path, monkeypatch, fixed)
    assert offered(again) == [] and not asked(more)
    assert again.handle({"command": "dismiss_learned", "again": True})["refused"] == 0
    assert offered(again) == ["Priya"]


def test_only_how_a_fix_was_left_is_offered_and_the_log_says_why_not(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    instance, _watched, _notes = _learning_service(tmp_path, monkeypatch, None)
    row = _dictate(instance)
    first = PASTED.replace("kriya", "Pryia")
    instance._learn_from_edit(PASTED, first, row, "Terminal")
    instance._learn_from_edit(PASTED, PASTED.replace("kriya", "Priya"), row, "Terminal")
    assert [item["written"] for item in instance._learned] == ["Priya"]
    other = _dictate(instance)
    with caplog.at_level("INFO", logger="talkies"):
        instance._learn_from_edit(PASTED, PASTED.replace("build", "bird"), other, "Terminal")
    (line,) = [r.getMessage() for r in caplog.records if "Fixed in the app" in r.getMessage()]
    assert line == "Fixed in the app: 0 new suggestion(s); not offered: an everyday word (1)"


def test_the_same_fix_twice_is_suggested_once(tmp_path: Path, monkeypatch) -> None:
    instance, _watched, notes = _learning_service(
        tmp_path, monkeypatch, "ask Priya about the zephyr in build"
    )
    _dictate(instance)
    _wait_for(lambda: len(instance._learned) == 1)
    _dictate(instance)
    threading.Event().wait(0.1)
    assert len(instance._learned) == 1
    assert len([note for note in notes if "dictionary" in note[0]]) == 1


def test_switched_off_or_sent_nothing_is_watched(tmp_path: Path, monkeypatch) -> None:
    instance, watched, _notes = _learning_service(tmp_path, monkeypatch, None)
    assert instance.handle({"command": "set_option", "key": "learn_from_edits", "value": False})[
        "ok"
    ]
    assert load_config().behavior.learn_from_edits is False
    _dictate(instance)
    instance.config.behavior.learn_from_edits = True
    instance.config.behavior.paste = False  # copied, not pasted: no field to watch
    _dictate(instance)
    threading.Event().wait(0.05)
    assert watched == []


def test_turning_learning_off_voids_the_watch_under_way(tmp_path: Path, monkeypatch) -> None:
    instance, _watched, notes = _learning_service(tmp_path, monkeypatch, None)
    reported: list = []
    watching = threading.Event()

    def slow_watch(_target, _pasted, on_region, stop):
        watching.set()
        stop.wait(5)  # set when learning is turned off: the last look still reports a fix
        on_region("ask Priya about the zephyr in build")
        reported.append(True)

    monkeypatch.setattr(daemon, "watch_field", slow_watch)
    _dictate(instance)
    assert watching.wait(2)
    instance.handle({"command": "set_option", "key": "learn_from_edits", "value": False})
    _wait_for(lambda: reported)
    assert reported and instance._learned == []
    assert not [note for note in notes if "dictionary" in note[0]]


def test_a_new_recording_ends_the_last_watch(tmp_path: Path, monkeypatch) -> None:
    instance, _watched, _notes = _learning_service(tmp_path, monkeypatch, None)
    ended = threading.Event()

    def watch(_target, _pasted, _on_region, stop):
        if stop.wait(5):
            ended.set()

    monkeypatch.setattr(daemon, "watch_field", watch)
    _dictate(instance)
    instance.config.behavior.learn_from_edits = False  # the next dictation starts none
    instance.handle({"command": "start", "mode": "note"})
    assert ended.wait(2)
    instance.handle({"command": "cancel"})


def test_learning_from_edits_is_on_by_default() -> None:
    from talkies.config import DEFAULT_CONFIG, BehaviorConfig

    assert BehaviorConfig().learn_from_edits is True
    assert "learn_from_edits = true" in DEFAULT_CONFIG


# --- Linux: the AT-SPI helper -------------------------------------------------------------------


def test_linux_context_reads_through_the_system_python(monkeypatch) -> None:
    monkeypatch.setattr(linux_context, "helper_python", lambda env=None: "/usr/bin/python3")
    calls: list[list[str]] = []

    def run(command, **_kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=0, stdout=json.dumps(["Priya Raman", "", "Zephyrine"]))

    assert linux_context.read(run=run) == ["Priya Raman", "Zephyrine"]
    assert calls[0][:2] == ["/usr/bin/python3", "-I"] and calls[0][-1] == "read"

    def broken(_command, **_kwargs):
        return SimpleNamespace(returncode=1, stdout="")

    assert linux_context.read(run=broken) == []
    monkeypatch.setattr(linux_context, "helper_python", lambda env=None: None)
    assert linux_context.read(run=run) == []  # no python3-gi: no context


def test_linux_watch_hands_the_helper_the_dictation_and_reads_its_regions(monkeypatch) -> None:
    monkeypatch.setattr(linux_context, "helper_python", lambda env=None: "/usr/bin/python3")
    written = io.StringIO()
    written.close = lambda: None  # still read below

    class Process:
        stdin = written
        stdout = io.StringIO(
            '{"region": "ask Priya about the zephyr in build"}\nnoise\n{"ended": "changed"}\n'
        )

        def wait(self, timeout=None):
            return 0

        def kill(self):
            pass

    stop = threading.Event()
    regions: list[str] = []
    ended = linux_context.watch_edits(
        PASTED, regions.append, stop, popen=lambda *_a, **_k: Process()
    )
    assert ended == "changed"
    assert regions == ["ask Priya about the zephyr in build"]
    assert json.loads(written.getvalue().splitlines()[0]) == {"pasted": PASTED, "pid": None}
    assert stop.is_set()


def test_the_helpers_watch_reports_fixes_as_json_lines(monkeypatch) -> None:
    field = FakeField(f"Hi. {PASTED}")

    def focused() -> bool:
        field.value = f"Hi. {PASTED.replace('kriya', 'Priya')}"
        return False

    field.focused = focused
    monkeypatch.setattr(linux_context, "AtspiField", lambda _atspi, _pid=None: field)
    monkeypatch.setattr(linux_context, "_atspi", lambda: None)
    monkeypatch.setattr(field_watch, "SETTLE", 0)
    out = io.StringIO()
    # The service keeps the helper's stdin open while it watches.
    read_end, write_end = os.pipe()
    os.write(write_end, (json.dumps({"pasted": PASTED}) + "\n").encode())
    stdin = os.fdopen(read_end)
    real_watch = field_watch.watch
    monkeypatch.setattr(
        field_watch, "watch", lambda *a, **k: real_watch(*a, **{**k, "settle": 0, "poll": 0})
    )
    try:
        assert linux_context.watch_here(stdin, out) == 0
    finally:
        os.close(write_end)
    assert [json.loads(line) for line in out.getvalue().splitlines()] == [
        {"region": "ask Priya about the zephyr in build"},
        {"ended": "changed"},
    ]


# --- the window ---------------------------------------------------------------------------------


def test_the_dictionary_offers_what_was_fixed_in_an_app(tmp_path: Path) -> None:
    from test_web_app import NODE, run_page

    if NODE is None:
        pytest.skip("node runs the window's script")

    result = run_page(
        tmp_path,
        """
let suggestions = [
  { heard: "kriya", written: "Priya", transcript_id: 7, app: "Slack" },
  { heard: "zephyr in", written: "Zephyrine", transcript_id: 7, app: "Slack" },
];
H.routes["/api/health"] = () => ({ ok: true, build: "b1",
  service: { state: "idle", model_ready: true, learned: suggestions.length } });
H.routes["/api/settings"] = () => ({ ok: true, settings: { replacements: [], snippets: [] } });
H.routes["/api/learned"] = () => ({ ok: true, suggestions });
H.routes["/api/learned/dismiss"] = ({ body }) => {
  suggestions = suggestions.filter((s) => s.heard !== body.heard);
  return { ok: true, suggestions };
};
H.routes["/api/words"] = ({ body }) =>
  ({ ok: true, settings: { replacements: [{ phrase: body.phrase, replacement: body.replacement }],
    snippets: [] } });
const click = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
go("dictionary");
await loadHealth();
await H.advance(0);
const page = () => region("app-learned").innerHTML;
const offered = page().includes("When it hears “kriya”, write <b>Priya</b>")
  && page().includes("You fixed it in Slack");
await click({ action: "app-learn-add", index: "0" });
await H.advance(0);
await click({ action: "app-learn-dismiss", index: "0" });
await H.advance(0);
return { offered, added: H.sent("/api/words").map((r) => r.body),
  dismissed: H.sent("/api/learned/dismiss").map((r) => r.body.heard),
  left: page().includes("You fixed") };
""",
    )
    assert result == {
        "offered": True,
        "added": [{"set": {"kriya": "Priya"}, "source": "fix"}],
        "dismissed": ["kriya", "zephyr in"],
        "left": False,
    }


def test_the_dictionary_keeps_its_suggestions_through_a_busy_moment(tmp_path: Path) -> None:
    from test_web_app import NODE, run_page

    if NODE is None:
        pytest.skip("node runs the window's script")

    # A failed load keeps the list and is tried again; a new suggestion that replaces the
    # oldest (the count stays 20) still shows, as the revision changes.
    result = run_page(
        tmp_path,
        """
let suggestions = [{ heard: "kriya", written: "Priya", transcript_id: 7, app: "Slack" }];
let revision = 1;
let busy = false;
H.routes["/api/health"] = () => ({ ok: true, build: "b1",
  service: { state: "idle", model_ready: true, learned: 1, learned_revision: revision } });
H.routes["/api/settings"] = () => ({ ok: true, settings: { replacements: [], snippets: [] } });
H.routes["/api/learned"] = () => busy ? { ok: false, error: "Talkies is busy" }
  : { ok: true, suggestions };
go("dictionary");
await loadHealth();
await H.advance(0);
const page = () => region("app-learned").innerHTML;
const first = page().includes("Priya");
busy = true;
suggestions = [{ heard: "zephyr in", written: "Zephyrine", transcript_id: 8, app: "Slack" }];
revision = 2;
await loadHealth();
await H.advance(0);
const kept = page().includes("Priya");
busy = false;
await loadHealth();
await H.advance(0);
return { first, kept, replaced: page().includes("Zephyrine") && !page().includes("Priya") };
""",
    )
    assert result == {"first": True, "kept": True, "replaced": True}


def test_a_helper_stuck_in_atspi_is_killed_once_stopped(monkeypatch) -> None:
    monkeypatch.setattr(linux_context, "helper_python", lambda env=None: "/usr/bin/python3")
    read_end, write_end = os.pipe()
    killed = threading.Event()

    class Stuck:
        stdin = io.StringIO()
        stdout = os.fdopen(read_end)  # never writes: the helper hangs in AT-SPI

        def wait(self, timeout=None):
            if not killed.wait(timeout):
                raise subprocess.TimeoutExpired("helper", timeout)
            return -9

        def kill(self):
            killed.set()
            os.close(write_end)  # what the end of a killed process does to its stdout

    stop = threading.Event()
    done = threading.Event()
    threading.Thread(
        target=lambda: (
            linux_context.watch_edits(PASTED, print, stop, popen=lambda *_a, **_k: Stuck()),
            done.set(),
        ),
        daemon=True,
    ).start()
    stop.set()
    assert done.wait(10) and killed.is_set()


def _helper(code: str, started: list | None = None):
    """watch_edits' helper, played by a process that runs ``code``."""

    def popen(_command, **options):
        process = subprocess.Popen([sys.executable, "-I", "-c", code], **options)
        if started is not None:
            started.append(process)
        return process

    return popen


def test_nothing_is_left_in_the_pipe_to_a_helper_that_ended_first(monkeypatch) -> None:
    # Python 3.13 and later complain in the log of what is.
    monkeypatch.setattr(linux_context, "helper_python", lambda env=None: "/usr/bin/python3")
    nothing_to_watch = 'import sys; sys.stdin.readline(); print(\'{"ended": "no field"}\')'
    started: list = []
    before = set(threading.enumerate())
    ended = linux_context.watch_edits(
        PASTED, print, threading.Event(), popen=_helper(nothing_to_watch, started)
    )
    for thread in set(threading.enumerate()) - before:
        thread.join(10)
    assert ended == "no field"
    started[0].stdin.close()  # raises BrokenPipeError if there was


def test_the_helper_is_told_to_stop_by_the_end_of_its_input(monkeypatch) -> None:
    monkeypatch.setattr(linux_context, "helper_python", lambda env=None: "/usr/bin/python3")
    until_told = (
        'import sys; sys.stdin.readline(); rest = sys.stdin.read();print(\'{"ended": "told to"}\')'
    )
    stop = threading.Event()
    threading.Timer(0.3, stop.set).start()
    ended = linux_context.watch_edits(PASTED, print, stop, popen=_helper(until_told))
    assert ended == "told to"


def test_linux_context_reads_only_the_app_dictated_into(monkeypatch) -> None:
    monkeypatch.setattr(linux_context, "helper_python", lambda env=None: "/usr/bin/python3")
    calls: list[list[str]] = []

    def run(command, **_kwargs):
        calls.append(command)
        if command[0] == "xdotool":
            known = command[-1] == "0x4a00007"
            return SimpleNamespace(returncode=0 if known else 1, stdout="4242\n" if known else "")
        return SimpleNamespace(returncode=0, stdout=json.dumps(["Zephyrine"]))

    assert linux_context.read("0x4a00007", run=run) == ["Zephyrine"]
    assert calls[-1][-3:] == ["read", "--pid", "4242"]
    calls.clear()
    assert linux_context.read("0x1", run=run) == []  # whose window it was is unknown: none
    assert [call[0] for call in calls] == ["xdotool"]


def test_the_helper_reads_no_window_of_another_app(monkeypatch) -> None:
    class Window:
        def __init__(self, active: bool) -> None:
            self.active = active

    class App:
        def __init__(self, name: str, pid: int, windows: list) -> None:
            self.name, self.pid, self.windows = name, pid, windows

        def get_name(self):
            return self.name

        def get_process_id(self):
            return self.pid

    desktop = [
        App("gnome-shell", 5, [Window(True)]),  # the shell can say it is active too
        App("demo-editor", 7, [Window(False)]),
        App("demo-chat", 9, [Window(True)]),
    ]
    Atspi = SimpleNamespace(get_desktop=lambda _n: desktop, StateType=SimpleNamespace(ACTIVE=1))
    monkeypatch.setattr(
        linux_context, "_children", lambda node: node if isinstance(node, list) else node.windows
    )
    monkeypatch.setattr(linux_context, "_has", lambda window, _state: window.active)
    assert linux_context.active_window(Atspi) is desktop[0].windows[0]
    assert linux_context.active_window(Atspi, 9) is desktop[2].windows[0]
    assert linux_context.active_window(Atspi, 7) is None  # focus moved: read nothing


def test_a_fix_can_be_refused_for_good_and_offered_again(tmp_path: Path) -> None:
    from test_web_app import NODE, run_page

    if NODE is None:
        pytest.skip("node runs the window's script")

    result = run_page(
        tmp_path,
        """
let suggestions = [{ heard: "kriya", written: "Priya", transcript_id: 7, app: "Slack" }];
let refused = 0;
H.routes["/api/health"] = () => ({ ok: true, build: "b1",
  service: { state: "idle", model_ready: true, learned: suggestions.length } });
H.routes["/api/settings"] = () => ({ ok: true, settings: { replacements: [], snippets: [] } });
H.routes["/api/learned"] = () => ({ ok: true, suggestions, refused });
H.routes["/api/learned/dismiss"] = ({ body }) => {
  refused = body.again ? 0 : 1;
  suggestions = [];
  return { ok: true, suggestions, refused };
};
const click = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
go("dictionary");
await loadHealth();
await H.advance(0);
const page = () => region("app-learned").innerHTML;
const before = page();
await click({ action: "app-learn-never", index: "0" });
await H.advance(0);
const after = page();
await click({ action: "app-learn-again" });
await H.advance(0);
return { before, after, last: page(), sent: H.sent("/api/learned/dismiss").map((r) => r.body) };
""",
    )
    assert "Don’t suggest again" in result["before"] and "Offer it again" not in result["before"]
    assert "You asked not to be offered 1 fix again." in result["after"]
    assert "Offer it again" in result["after"] and "You fixed" not in result["after"]
    assert "again" not in result["last"]
    assert result["sent"] == [
        {"heard": "kriya", "written": "Priya", "lists": [""], "never": True},
        {"again": True},
    ]
