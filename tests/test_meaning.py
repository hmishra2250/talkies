"""Finding lines by what they mean (meaning.py): what it finds, what it never reads, and that
Ask works as before without it. The model is stood in for by a table of subjects."""

from __future__ import annotations

import base64
import sqlite3
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from test_service import service
from test_settings_ui import PAGE, needs_node
from test_web_app import run_page

from talkies import ask, meaning, meaning_worker, speech_model
from talkies.config import load_config
from talkies.store import TranscriptStore

np = pytest.importorskip("numpy")

SUBJECTS = (
    ("ship", "release", "live"),
    ("leaving", "cancel", "churn"),
    ("lunch", "eat"),
    ("salary", "pay"),
)


def _vector(text: str) -> list[int]:
    """A direction for each subject; a text about none of them points away from them all."""

    about = [100 if any(word in text.lower() for word in one) else 0 for one in SUBJECTS]
    return [*about, 0 if any(about) else 100]


class FakeWorker:
    def __init__(self) -> None:
        self.asked: list[dict] = []
        self.closed = 0
        self.fails: Exception | None = None
        self.on_lines: Callable[[], None] = lambda: None

    def ask(self, request: dict, *, timeout: float, count: int = 1):  # noqa: ANN202
        if self.fails:
            raise self.fails
        self.asked.append(request)
        if "lines" in request:
            self.on_lines()
        texts = request.get("lines") or [request["question"]]
        assert len(texts) == count and timeout > 0
        return np.array([_vector(text) for text in texts], np.int8)

    def close(self, *, unused_for: float = 0.0) -> None:
        self.closed += not unused_for

    @property
    def read(self) -> list[str]:
        return [line for request in self.asked for line in request.get("lines", ())]


class Setting:
    on = True
    busy = False
    here = True


@pytest.fixture
def store(tmp_path: Path) -> TranscriptStore:
    return TranscriptStore(tmp_path / "history.sqlite3")


@pytest.fixture
def setting() -> Setting:
    return Setting()


@pytest.fixture
def index(store: TranscriptStore, setting: Setting) -> meaning.Meaning:
    return meaning.Meaning(
        store,
        wanted=lambda: setting.on,
        busy=lambda: setting.busy,
        worker=FakeWorker(),
        here=lambda: setting.here,
    )


def _save(store: TranscriptStore, *said: str, **metadata: object) -> int:
    segments = [
        {"start": at * 10.0, "end": at * 10.0 + 4, "text": text, "speaker": "them"}
        for at, text in enumerate(said)
    ]
    text = " ".join(said)
    return store.save(
        mode="meeting",
        text=text,
        raw_text=text,
        audio_path=None,
        note_path=None,
        metadata={"segments": segments, **metadata},
    )


def _read_all(index: meaning.Meaning) -> None:
    index.look_now()
    index.tick()
    assert index.wait(10)


def _kept(store: TranscriptStore) -> set[int]:
    with sqlite3.connect(store.database) as connection:
        return {row[0] for row in connection.execute("SELECT transcript_id FROM line_vectors")}


# Finding ----------------------------------------------------------------------------------------


def test_a_question_finds_a_line_it_shares_no_word_with(
    store: TranscriptStore, index: meaning.Meaning
) -> None:
    plan = _save(store, "Morning all.", "The release is on Monday.", "Bye.")
    _save(store, "We had lunch by the river.")
    question = "Are we shipping soon?"
    assert not ask.search(store, question, expand=False).ranked
    _read_all(index)
    found = ask.search(store, question, expand=False, meaning=index.near)
    best = found.ranked[0]
    assert best.meeting_id == plan
    assert best.lines[best.best_line()].text == "The release is on Monday."
    assert {passage.meeting_id for passage in found.ranked} == {plan}
    assert found.searched == 1


def test_the_line_found_by_meaning_is_shown_with_its_time(
    store: TranscriptStore, index: meaning.Meaning
) -> None:
    _save(store, "Morning all.", "People are leaving over the price.", "Bye.")
    _read_all(index)
    preview = ask.ask_meetings(
        store,
        "why do customers churn",
        None,
        preview=True,
        missing="No model",
        timeout=1,
        gate=lambda *_: None,
        meaning=index.near,
    )
    (line,) = [one for one in preview["sources"][0]["lines"] if "leaving" in one["quote"]]
    assert line["start"] == 10.0 and line["time"] == "00:10"


def test_words_and_meaning_are_merged(store: TranscriptStore, index: meaning.Meaning) -> None:
    both = _save(store, "We ship the boat on Friday.")
    words = _save(store, "The boat is blue.")
    close = _save(store, "The release is on Monday.")
    _read_all(index)
    found = ask.search(store, "when does the boat ship", expand=False, meaning=index.near)
    order = [passage.meeting_id for passage in found.ranked]
    assert order[0] == both and set(order) == {both, words, close}


def test_a_meeting_not_read_yet_is_found_by_its_words(
    store: TranscriptStore, index: meaning.Meaning
) -> None:
    _save(store, "Lunch was late.")
    _read_all(index)
    new = _save(store, "The regatta is on Sunday.")
    found = ask.search(store, "when is the regatta", meaning=index.near)
    assert [passage.meeting_id for passage in found.ranked][0] == new


def test_a_question_is_turned_into_numbers_once_for_the_preview_and_the_answer(
    store: TranscriptStore, index: meaning.Meaning
) -> None:
    _save(store, "Lunch was late.")
    _read_all(index)
    index.near("who paid for lunch")
    index.near("who paid for lunch")
    assert [one for one in index.worker.asked if "question" in one] == [
        {"question": "who paid for lunch"}
    ]


# What is never read, and what does not stay -----------------------------------------------------


def test_private_and_discarded_meetings_are_never_read(
    store: TranscriptStore, index: meaning.Meaning
) -> None:
    _save(store, "My salary is a secret.", private=True)
    gone = _save(store, "The release was discarded.")
    store.set_status(gone, "cancelled")
    note = store.save(
        mode="note",
        text="Ship it",
        raw_text="Ship it",
        audio_path=None,
        note_path=None,
        metadata={},
    )
    lunch = _save(store, "Lunch was late.")
    _read_all(index)
    assert index.worker.read == ["Lunch was late."]
    assert _kept(store) == {lunch} and note not in _kept(store)


def test_what_was_kept_goes_with_the_meeting(
    store: TranscriptStore, index: meaning.Meaning
) -> None:
    private, discarded, deleted, stays = (
        _save(store, f"The release is on day {day}.") for day in range(4)
    )
    _read_all(index)
    assert _kept(store) == {private, discarded, deleted, stays}
    store.update_metadata(private, {"private": True})
    assert _kept(store) == {discarded, deleted, stays}
    store.set_status(discarded, "cancelled")
    assert _kept(store) == {deleted, stays}
    # Whoever deletes it: the database takes the numbers with the row.
    with sqlite3.connect(store.database) as connection:
        connection.execute("DELETE FROM transcripts WHERE id = ?", (deleted,))
    assert _kept(store) == {stays}
    index.near("when is the release")
    found = ask.search(store, "are we shipping", expand=False, meaning=index.near)
    assert {passage.meeting_id for passage in found.ranked} == {stays}


def test_a_meeting_made_private_while_it_is_read_is_not_kept(
    store: TranscriptStore, index: meaning.Meaning
) -> None:
    meeting = _save(store, "The release is on Monday.")
    index.worker.on_lines = lambda: store.update_metadata(meeting, {"private": True})
    _read_all(index)
    assert index.worker.read and not _kept(store)


def test_changed_words_are_read_again_and_other_changes_are_not(
    store: TranscriptStore, index: meaning.Meaning
) -> None:
    meeting = _save(store, "The release is on Monday.")
    _read_all(index)
    store.update_metadata(meeting, {"summary": "Notes", "title": "Plan"})
    assert _kept(store) == {meeting}
    store.update_text(meeting, "Lunch is on Monday.")
    assert not _kept(store)
    _read_all(index)
    assert index.worker.read == ["The release is on Monday.", "Lunch is on Monday."]
    assert ask.search(store, "where do we eat", expand=False, meaning=index.near).ranked


def test_words_changed_while_they_are_read_are_not_kept_as_they_were(
    store: TranscriptStore, index: meaning.Meaning
) -> None:
    meeting = _save(store, "The release is on Monday.")
    index.worker.on_lines = lambda: store.update_text(meeting, "Lunch is on Monday.")
    _read_all(index)
    assert not _kept(store)
    index.worker.on_lines = lambda: None
    _read_all(index)
    assert _kept(store) == {meeting}


def test_lines_cut_another_way_since_are_not_matched_with_the_wrong_numbers(
    store: TranscriptStore, index: meaning.Meaning
) -> None:
    # Two voices found to be one person: what they said in a row is one line now.
    meeting = _save(store, "x")
    segments = [
        {"start": 0, "end": 1, "text": "Right.", "speaker": "them", "voice": "them-1"},
        {"start": 1, "end": 2, "text": "The release is on Monday.", "speaker": "them",
         "voice": "them-2"},
    ]  # fmt: skip
    two = {"them-1": {"name": "Priya"}, "them-2": {"name": "Omar"}}
    store.update_metadata(meeting, {"segments": segments, "voices": two})
    _read_all(index)
    both = {"them-1": {"name": "Priya"}, "them-2": {"name": "Priya"}}
    store.update_metadata(meeting, {"voices": both})
    assert not ask.search(store, "are we shipping", expand=False, meaning=index.near).ranked
    _read_all(index)
    assert ask.search(store, "are we shipping", expand=False, meaning=index.near).ranked


def test_a_row_with_broken_metadata_can_still_be_changed(
    store: TranscriptStore, index: meaning.Meaning
) -> None:
    meeting = _save(store, "The release is on Monday.")
    _read_all(index)
    with sqlite3.connect(store.database) as connection:
        connection.execute("UPDATE transcripts SET metadata_json = '{' WHERE id = ?", (meeting,))
        connection.execute("UPDATE transcripts SET status = 'pasted' WHERE id = ?", (meeting,))
    assert not _kept(store)


# When it works ----------------------------------------------------------------------------------


def test_nothing_is_read_while_the_setting_is_off_or_the_model_is_not_here(
    store: TranscriptStore, index: meaning.Meaning, setting: Setting
) -> None:
    _save(store, "The release is on Monday.")
    setting.here = False
    _read_all(index)
    assert index.near("are we shipping") is None
    setting.on, setting.here = False, True
    _read_all(index)
    assert index.near("are we shipping") is None
    assert not index.worker.asked and not _kept(store)


def test_it_stands_aside_while_something_is_recorded(
    store: TranscriptStore, index: meaning.Meaning, setting: Setting
) -> None:
    _save(store, "The release is on Monday.")
    setting.busy = True
    _read_all(index)
    assert not index.worker.asked
    # And between batches, when a recording starts while it reads.
    many = [f"Line {number} of the release." for number in range(meaning.BATCH * 2)]
    setting.busy = False
    store.delete_discarded(0)
    long = _save(store, *many)
    index.worker.on_lines = lambda: setattr(setting, "busy", True)
    index.look_now()
    index.tick()
    deadline = time.monotonic() + 5
    while not index.worker.read and time.monotonic() < deadline:
        time.sleep(0.01)
    time.sleep(0.05)
    assert len(index.worker.read) == meaning.BATCH and index.building
    assert long not in _kept(store)
    index.close()
    assert index.wait(5) and long not in _kept(store)


def test_turning_it_off_deletes_the_index(
    store: TranscriptStore, index: meaning.Meaning, setting: Setting
) -> None:
    _save(store, "The release is on Monday.")
    _read_all(index)
    setting.on = False
    index.switched(False)
    assert not _kept(store) and index.worker.closed == 1
    # Also when it is turned off in the middle of a meeting.
    setting.on = True
    index.worker.on_lines = lambda: setattr(setting, "on", False)
    _read_all(index)
    assert not _kept(store)


def test_a_model_that_fails_leaves_the_search_by_words(
    store: TranscriptStore, index: meaning.Meaning
) -> None:
    meeting = _save(store, "The release is on Monday.")
    index.worker.fails = meaning.WorkerError("no memory")
    _read_all(index)
    assert not _kept(store)
    index._looked = float("-inf")
    index.worker.fails = None
    index.tick()  # not again at once
    assert not index.building and not index.worker.asked
    index.worker.fails = meaning.WorkerError("no memory")
    found = ask.search(store, "when is the release", meaning=index.near)
    assert [passage.meeting_id for passage in found.ranked] == [meeting]


# The model's process ----------------------------------------------------------------------------


def _stand_in(monkeypatch, tmp_path: Path, body: str) -> meaning.Worker:
    script = tmp_path / "worker.py"
    script.write_text(body, encoding="utf-8")
    monkeypatch.setattr(meaning, "python_command", lambda *_a: [sys.executable, str(script)])
    return meaning.Worker(folder=lambda: tmp_path)


ANSWERS = """
import base64, json, sys
print(json.dumps({"ready": True}), flush=True)
for line in sys.stdin:
    texts = json.loads(line).get("lines", ["?"])
    vectors = base64.b64encode(bytes([1, 2] * len(texts))).decode()
    print(json.dumps({"vectors": vectors}), flush=True)
"""


def test_the_process_answers_and_ends_when_unused(monkeypatch, tmp_path: Path) -> None:
    worker = _stand_in(monkeypatch, tmp_path, ANSWERS)
    assert not worker.running
    assert worker.ask({"lines": ["a", "b"]}, timeout=20, count=2).tolist() == [[1, 2], [1, 2]]
    process = worker._process
    worker.close(unused_for=60)
    assert worker.running
    worker.used -= 61
    worker.close(unused_for=60)
    assert not worker.running and process.poll() is not None
    assert worker.ask({"question": "?"}, timeout=20).tolist() == [[1, 2]]  # and starts again
    worker.close()
    assert not worker.running


@pytest.mark.parametrize(
    "body",
    [
        "import sys; sys.exit(3)",
        'print(\'{"error": "ImportError: no onnxruntime"}\', flush=True)',
        "import time; time.sleep(60)",
        "print('{\"ready\": true}', flush=True); import time; time.sleep(60)",
        'print(\'{"ready": true}\', flush=True); input(); print("what?", flush=True)',
        'print(\'{"ready": true}\', flush=True); input(); print(\'{"error": "x"}\', flush=True)',
    ],
)
def test_a_process_that_fails_or_hangs_is_an_error_in_time(
    monkeypatch, tmp_path: Path, body: str
) -> None:
    worker = _stand_in(monkeypatch, tmp_path, body)
    began = time.monotonic()
    with pytest.raises(meaning.WorkerError):
        worker.ask({"question": "?"}, timeout=1.0)
    assert time.monotonic() - began < 15
    worker.close()
    assert not worker.running


def test_the_index_rests_as_long_as_it_works(
    store: TranscriptStore, index: meaning.Meaning, monkeypatch
) -> None:
    _save(store, *[f"Line {number} of the talk." for number in range(3 * meaning.BATCH)])
    index.worker.on_lines = lambda: time.sleep(0.02)
    rests: list[float] = []
    monkeypatch.setattr(index._stop, "wait", rests.append)
    _read_all(index)
    assert len(rests) == len(index.worker.asked) >= 3
    assert all(rest >= 0.02 * meaning.PAUSE for rest in rests)


def test_a_process_that_fails_says_why(monkeypatch, tmp_path: Path) -> None:
    worker = _stand_in(monkeypatch, tmp_path, "raise SystemExit('No module named onnx')")
    with pytest.raises(meaning.WorkerError, match="No module named onnx"):
        worker.ask({"question": "?"}, timeout=20)


def test_closing_frees_a_request_that_is_waiting(monkeypatch, tmp_path: Path) -> None:
    body = "print('{\"ready\": true}', flush=True); import time; time.sleep(60)"
    worker = _stand_in(monkeypatch, tmp_path, body)
    failed: list[BaseException] = []

    def ask_it() -> None:
        try:
            worker.ask({"question": "?"}, timeout=50)
        except meaning.WorkerError as exc:
            failed.append(exc)

    waiting = threading.Thread(target=ask_it)
    waiting.start()
    deadline = time.monotonic() + 10
    while not worker.running and time.monotonic() < deadline:
        time.sleep(0.01)
    worker.close()
    waiting.join(10)
    assert not waiting.is_alive() and failed


def test_the_worker_tells_a_question_from_a_line(monkeypatch, tmp_path: Path) -> None:
    class Model:
        def __init__(self, folder: Path, threads: int) -> None:
            assert folder == tmp_path and threads > 0

        def vectors(self, texts: list[str]):  # noqa: ANN202
            if "boom" in texts[0]:
                raise ValueError("boom")
            return np.array([[len(text), 0] for text in texts], np.int8)

    answered = meaning_worker.answer(Model(tmp_path, 1), {"question": "hm"})
    asked = np.frombuffer(base64.b64decode(answered["vectors"]), np.int8)
    assert asked[0] == len(meaning_worker.QUESTION) + 2
    answered = meaning_worker.answer(Model(tmp_path, 1), {"lines": ["a", "bcd"]})
    rows = np.frombuffer(base64.b64decode(answered["vectors"]), np.int8).reshape(2, -1)
    assert rows[1][0] - rows[0][0] == 2


def test_downloaded_wants_every_file(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(meaning, "model_path", lambda **_: tmp_path)
    assert not meaning.downloaded()
    for name in meaning.FILES:
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_bytes(b"x")
    assert meaning.downloaded()

    def missing(**_: object) -> Path:
        raise FileNotFoundError

    monkeypatch.setattr(meaning, "model_path", missing)
    assert not meaning.downloaded()


# The service ------------------------------------------------------------------------------------


def test_the_setting_is_off_and_turning_it_on_downloads_nothing(tmp_path, monkeypatch) -> None:
    fetched: list[object] = []
    monkeypatch.setattr(meaning, "model_path", lambda **how: fetched.append(how) or tmp_path)
    instance = service(tmp_path, monkeypatch)
    assert instance.config.behavior.search_by_meaning is False
    assert instance.meaning.near("anything") is None
    instance.handle({"command": "set_option", "key": "search_by_meaning", "value": True})
    assert load_config().behavior.search_by_meaning is True
    assert all(how.get("offline", True) for how in fetched)
    state = instance.status()["meaning"]
    assert state["ready"] is False and state["download"] is None
    assert state["size"] == meaning.DOWNLOAD_BYTES


def test_the_download_is_asked_for_and_turns_it_on(tmp_path, monkeypatch) -> None:
    here: list[bool] = []
    monkeypatch.setattr(speech_model, "cache_bytes", lambda _repo: 0)

    def model_path(*, offline: bool = True) -> Path:
        if not offline:
            here.append(True)
        return tmp_path

    monkeypatch.setattr(meaning, "model_path", model_path)
    instance = service(tmp_path, monkeypatch)
    instance.meaning._here = lambda: bool(here)
    response = instance.handle({"command": "download_model", "for": "meaning"})
    assert response["started"] is True
    instance.meaning.download.wait(10)
    state = instance.status()["meaning"]
    assert here == [True] and state["ready"] and state["download"]["state"] == "done"
    assert load_config().behavior.search_by_meaning is True
    # Asked for again, it is here already.
    assert instance.handle({"command": "download_model", "for": "meaning"})["started"] is False


def test_a_download_that_fails_says_so(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(speech_model, "cache_bytes", lambda _repo: 0)

    def model_path(*, offline: bool = True) -> Path:
        raise ConnectionError("no route")

    monkeypatch.setattr(meaning, "model_path", model_path)
    instance = service(tmp_path, monkeypatch)
    instance.handle({"command": "download_model", "for": "meaning"})
    instance.meaning.download.wait(10)
    download = instance.status()["meaning"]["download"]
    assert download["state"] == "failed" and "internet" in download["error"]


# Settings ---------------------------------------------------------------------------------------

MEANING = (
    PAGE
    + """
settings.switches.search_by_meaning = false;
let state = { ready: false, label: "EmbeddingGemma 2", size: 206690052, waiting: 0,
  download: null };
H.routes["/api/health"] = () => ({ ok: true, build: "b1",
  service: { state: "idle", model_ready: true, meaning: state } });
H.routes["/api/model/download"] = () => {
  settings = { ...settings, switches: { ...settings.switches, search_by_meaning: true } };
  state = { ...state, download: { state: "downloading", model: state.label, done: 1, total: 2,
    percent: 50 } };
  return { ok: true, started: true, meaning: state };
};
const click = (dataset) =>
  onClick({ target: { closest: (query) => (query.includes("[data-action]") ? { dataset,
    getAttribute: () => on(), setAttribute() {} } : null) } });
const on = () => /aria-checked="(true|false)"[^>]*data-key="search_by_meaning"/.exec(page())[1];
await loadSettings();
await loadHealth();
go("settings");
await H.advance(0);
"""
)


@needs_node
def test_settings_says_what_is_downloaded_before_it_is(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEANING
        + """
const off = [on(), page().includes("Download and use")];
await click({ action: "meaning-ask" });
const asked = [on(), page().includes("EmbeddingGemma 2 isn’t downloaded yet (207 MB)")];
const quiet = [H.sent("/api/options").length, H.sent("/api/model/download").length];
await click({ action: "meaning-cancel" });
const cancelled = [on(), page().includes("isn’t downloaded yet")];
await click({ action: "meaning-ask" });
await click({ action: "meaning-download" });
await H.advance(0);
return { off, asked, quiet, cancelled, sent: H.sent("/api/model/download").map((r) => r.body),
  after: [on(), page().includes("Downloading EmbeddingGemma 2"),
    page().includes("Download and use")] };
""",
    )
    assert result == {
        "off": ["false", False],
        "asked": ["true", True],
        "quiet": [0, 0],
        "cancelled": ["false", False],
        "sent": [{"for": "meaning"}],
        "after": ["true", True, False],
    }


@needs_node
def test_settings_says_how_far_the_meetings_are_read_and_turns_it_off(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEANING
        + """
state = { ...state, ready: true, waiting: 3 };
await loadHealth();
const ready = page().includes("Download and use");
await click({ action: "option", key: "search_by_meaning" });
await H.advance(0);
const reading = [on(), page().includes("3 meetings still to read")];
state = { ...state, waiting: 0 };
await loadHealth();
const done = page().includes("still to read");
await click({ action: "meaning-ask" }); // no download to ask for: the switch does it
return { ready, reading, done, sent: H.sent("/api/options").map((r) => r.body) };
""",
    )
    assert result["ready"] is False and result["reading"] == ["true", True]
    assert result["done"] is False
    assert result["sent"] == [{"key": "search_by_meaning", "value": True}]
