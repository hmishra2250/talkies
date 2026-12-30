"""A word corrected in a client's dictation is offered to that client's dictionary, from History,
from the app it was dictated into and from the correction key; never quietly to the personal one."""

from __future__ import annotations

import json
import threading

import pytest
import test_second_key as keys
import test_service_modes as service_modes
from test_dashboard import TOKEN, _send_json
from test_edits import _say as say
from test_second_key import correct
from test_service_modes import _dictate, _set
from test_web_app import NODE, run_page

from talkies import modes
from talkies.config import load_config
from talkies.dashboard import start_dashboard
from talkies.overlay import _normalise_state, pill_content

SAID = "Ask Kriya about the invoice."
FIXED = "Ask Priya about the invoice."


@pytest.fixture
def talkies(tmp_path, monkeypatch):
    instance = service_modes.talkies.__wrapped__(tmp_path, monkeypatch)
    instance.transcriber.transcribe = lambda _path: (SAID, {"model": "fake"})
    instance.handle({"command": "set_dictionary", "name": "Acme", "entries": {"plim": "Plimsy"}})
    instance.handle({"command": "set_dictionary", "name": "Borealis", "entries": {}})
    _set(instance, "Acme work", dictionaries=["Acme"], personal_dictionary=False)
    _set(instance, "Both", dictionaries=["Acme"])
    _set(instance, "Bare", personal_dictionary=False)
    return instance


@pytest.fixture
def key(tmp_path, monkeypatch):
    instance = keys.talkies.__wrapped__(tmp_path, monkeypatch)
    instance.handle({"command": "set_dictionary", "name": "Acme", "entries": {"plim": "Plimsy"}})
    return instance


def _dictated(instance, mode: str) -> int:
    return _dictate(instance, dictation_mode=mode)["transcript_id"]


def _notes(monkeypatch) -> list[tuple[str, ...]]:
    notes: list[tuple[str, ...]] = []
    monkeypatch.setattr("talkies.daemon.notify", lambda *said, **_more: notes.append(said))
    return notes


def test_a_fix_in_the_app_goes_to_the_clients_dictionary(talkies, monkeypatch) -> None:
    notes = _notes(monkeypatch)
    row = _dictated(talkies, "Acme work")
    (offer,) = talkies._learn_from_edit(SAID, FIXED, row, "Slack")
    assert (offer["heard"], offer["written"], offer["lists"]) == ("Kriya", "Priya", ["Acme"])
    # Neither the word nor the client is named where others may see it.
    assert notes[-1][0] == "Add a word you fixed?" and "Acme" not in " ".join(notes[-1])
    answer = talkies.handle(
        {
            "command": "change_words",
            "set": {"Kriya": "Priya"},
            "source": "fix",
            "dictionary": "Acme",
        }
    )
    assert answer == {"ok": True, "was": {}}
    assert load_config().dictionaries["Acme"] == {"plim": "Plimsy", "Kriya": "Priya"}
    assert "Kriya" not in load_config().replacements and talkies.learned()["suggestions"] == []
    # On the list that applied: not offered again.
    assert talkies._learn_from_edit(SAID, FIXED, row, "Slack") == []


def test_where_both_apply_the_clients_comes_first(talkies) -> None:
    row = _dictated(talkies, "Both")
    (offer,) = talkies._learn_from_edit(SAID, FIXED, row, None)
    assert offer["lists"] == ["Acme", ""]
    talkies.handle({"command": "change_words", "set": {"Kriya": "Priya"}})  # either answers it
    assert talkies.learned()["suggestions"] == []


def test_each_client_has_its_own_offer(talkies) -> None:
    _set(talkies, "Borealis work", dictionaries=["Borealis"], personal_dictionary=False)
    for mode in ("Acme work", "Borealis work", "Everyday"):
        talkies._learn_from_edit(SAID, FIXED, _dictated(talkies, mode), None)
    offered = [item.get("lists") for item in talkies.learned()["suggestions"]]
    assert offered == [["Acme"], ["Borealis"], None]
    pair = {"heard": "Kriya", "written": "Priya"}
    left = talkies.handle({"command": "dismiss_learned", **pair, "lists": ["Acme"]})
    assert [item.get("lists") for item in left["suggestions"]] == [["Borealis"], None]


def test_a_mode_without_any_dictionary_offers_none(talkies) -> None:
    assert talkies._learn_from_edit(SAID, FIXED, _dictated(talkies, "Bare"), None) == []


def test_meetings_and_notes_learn_into_the_personal_dictionary(talkies) -> None:
    _set(talkies, "Everyday", dictionaries=["Acme"])
    config = talkies.config
    assert modes.learns({}, config)[1] == ("Acme", "")
    for kind in ("meeting", "note"):
        assert modes.learns({}, config, kind) == (config.replacements, ("",))


def test_a_dictionary_that_is_gone_says_so(talkies) -> None:
    answer = talkies.handle(
        {"command": "change_words", "set": {"Kriya": "Priya"}, "dictionary": "Calder"}
    )
    assert answer == {"ok": False, "error": "There is no dictionary called Calder any more"}
    assert "Calder" not in talkies.config.dictionaries


def test_a_correction_in_history_offers_the_clients_dictionary(talkies) -> None:
    row = _dictated(talkies, "Acme work")
    handle = start_dashboard(talkies, port=0, token=TOKEN)
    try:
        answer = _send_json(f"{handle.url}api/transcripts/{row}", "PATCH", {"text": FIXED})
        assert answer["learned"] == [{"heard": "Kriya", "written": "Priya", "lists": ["Acme"]}]
        added = {"set": {"Kriya": "Priya"}, "dictionary": "Acme"}
        assert _send_json(f"{handle.url}api/words", "POST", added)["was"] == {}
    finally:
        handle.shutdown()
    assert talkies.config.dictionaries["Acme"]["Kriya"] == "Priya"


# ---- the correction key -------------------------------------------------------------------------


def test_remember_adds_it_to_the_clients_dictionary(key) -> None:
    _set(key, "Everyday", dictionaries=["Acme"], personal_dictionary=False)
    say(key, SAID)
    correct(key, "Priya")
    assert key.learned()["suggestions"][0]["lists"] == ["Acme"]
    assert key.handle({"command": "remember_fix"})["ok"]
    assert key.states[-1]["message"] == "Added to Acme"
    assert key.config.dictionaries["Acme"]["Kriya"] == "Priya" and key.config.replacements == {}
    assert key.learned()["suggestions"] == []


def test_the_correction_key_knows_the_clients_spelling(key) -> None:
    key.handle({"command": "set_dictionary", "name": "Acme", "entries": {"priya": "PRIYA"}})
    _set(key, "Everyday", dictionaries=["Acme"], personal_dictionary=False)
    say(key, SAID)
    assert correct(key, "Priya")["text"] == "Ask PRIYA about the invoice."


@pytest.mark.parametrize("pressed,goes", [("choose_1", "Acme"), ("choose_2", "")])
def test_remember_asks_which_of_two(key, pressed, goes) -> None:
    _set(key, "Everyday", dictionaries=["Acme"])
    say(key, SAID)
    correct(key, "Priya")
    assert key.handle({"command": "remember_fix"})["ok"]
    assert key.config.replacements == {} and "Kriya" not in key.config.dictionaries["Acme"]
    pill = pill_content(_normalise_state(key.states[-1]))
    assert (pill.text, pill.control_text, pill.second_text) == (
        "Add it to",
        "1  Acme",
        "2  Your dictionary",
    )
    assert pill.control_name == "Add it to Acme"
    assert key.handle({"command": pressed})["ok"]
    words = key.config.dictionaries[goes] if goes else key.config.replacements
    assert words["Kriya"] == "Priya"
    assert not key.handle({"command": pressed})["ok"]  # answered


def test_which_of_two_can_be_said(key) -> None:
    _set(key, "Everyday", dictionaries=["Acme"])
    say(key, SAID)
    correct(key, "Priya")
    key.handle({"command": "remember_fix"})
    correct(key, "The first one.")
    assert key.config.dictionaries["Acme"]["Kriya"] == "Priya"


def test_more_than_two_are_asked_about_in_the_window(key) -> None:
    key.handle({"command": "set_dictionary", "name": "Borealis", "entries": {}})
    _set(key, "Everyday", dictionaries=["Acme", "Borealis"])
    say(key, SAID)
    correct(key, "Priya")
    key.handle({"command": "remember_fix"})
    assert key.states[-1]["detail"] == "Talkies › Dictionary asks which"
    assert key.learned()["suggestions"][0]["lists"] == ["Acme", "Borealis", ""]


# ---- the window ---------------------------------------------------------------------------------


@pytest.mark.skipif(NODE is None, reason="node runs the page")
def test_the_window_names_the_dictionary_and_lets_the_person_choose(tmp_path) -> None:
    result = run_page(
        tmp_path,
        """
let suggestions = [
  { heard: "kestravo", written: "Kestrevo", transcript_id: 7, app: "Slack", lists: ["Ac<me"] },
  { heard: "kriya", written: "Priya", transcript_id: 8, app: null, lists: ["Acme", ""] },
];
H.routes["/api/health"] = () => ({ ok: true, build: "b1",
  service: { state: "idle", model_ready: true, learned: suggestions.length } });
H.routes["/api/settings"] = () => ({ ok: true, settings: { replacements: [], snippets: [] } });
H.routes["/api/learned"] = () => ({ ok: true, suggestions });
H.routes["/api/learned/dismiss"] = ({ body }) => {
  suggestions = suggestions.filter((s) => s.heard !== body.heard);
  return { ok: true, suggestions };
};
H.routes["/api/words"] = () => ({ ok: true, was: {} });
const click = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
go("dictionary");
await loadHealth();
await H.advance(0);
const page = () => region("app-learned").innerHTML;
const buttons = (html) => [...html.matchAll(/class="(btn[^"]*)"[^>]*data-list="([^"]*)">([^<]*)</g)]
  .map((found) => found.slice(1));
const both = page();
await click({ action: "app-learn-add", index: "0", list: "Ac<me" });
await H.advance(0);
const one = page();
await takeBack("undo");
return {
  asks: both.includes("Add to a dictionary, so it’s right next time?"),
  first: buttons(both)[0],
  choice: buttons(one).slice(0, 2),
  sent: H.sent("/api/words").map((r) => r.body),
  dismissed: H.sent("/api/learned/dismiss").map((r) => r.body.lists),
  question: learnQuestion([{ heard: "a", written: "b", lists: ["Acme"] }]),
};
""",
    )
    assert result == {
        "asks": True,
        "first": ["btn pri", "Ac&lt;me", "Add to Ac&lt;me"],
        "choice": [["btn pri", "Acme", "Add to Acme"], ["btn", "", "Add to your dictionary"]],
        "sent": [
            {"set": {"kestravo": "Kestrevo"}, "dictionary": "Ac<me"},
            {"set": {}, "remove": ["kestravo"], "dictionary": "Ac<me"},
        ],
        "dismissed": [["Ac<me"]],
        "question": "Add to Acme, so it’s right next time?",
    }


def test_a_kept_mode_says_which_dictionaries(talkies) -> None:
    row = talkies.store.get(_dictated(talkies, "Acme work"))
    metadata = json.loads(row["metadata_json"])
    assert modes.learns(metadata, talkies.config) == ({"plim": "Plimsy"}, ("Acme",))


def _privacy_row(instance) -> int:
    return instance.store.save(
        mode="dictation",
        text=SAID,
        audio_path=None,
        note_path=None,
        metadata={},
        status="pasted",
    )


def _privacy_delete(instance, row):
    instance.store.set_status(row, "cancelled")
    return instance.delete_permanently(row)


def test_permanent_deletion_forgets_pending_corrections_only(talkies, monkeypatch):
    _notes(monkeypatch)
    row = _privacy_row(talkies)
    other = _privacy_row(talkies)
    assert talkies._learn_from_edit(SAID, FIXED, row, "Synthetic App")
    unrelated = {"heard": "zephyr in", "written": "Zephyrine", "transcript_id": other, "app": None}
    talkies._learned.append(unrelated)
    talkies.config.replacements["PreviouslyHeard"] = "PreviouslyWritten"
    accepted = dict(talkies.config.replacements)
    revision = talkies._learned_revision
    assert _privacy_delete(talkies, row)["deleted"]
    assert talkies.learned()["suggestions"] == [unrelated]
    assert talkies._learned_revision > revision
    assert talkies.config.replacements == accepted


def test_a_final_field_callback_after_deletion_cannot_restore_a_correction(talkies, monkeypatch):
    _notes(monkeypatch)
    row = _privacy_row(talkies)
    ready, resume, done = (threading.Event() for _ in range(3))

    def watch(_target, _pasted, found, _stop):
        ready.set()
        assert resume.wait(3)
        assert _stop.is_set()
        found(FIXED)
        done.set()
        return "changed"

    monkeypatch.setattr("talkies.daemon.watch_field", watch)
    talkies._watch_edits(SAID, row, "Synthetic App", None)
    assert ready.wait(2)
    assert _privacy_delete(talkies, row)["deleted"]
    resume.set()
    assert done.wait(2)
    assert talkies.learned()["suggestions"] == []


def test_deletion_during_correction_parsing_invalidates_the_pending_commit(talkies, monkeypatch):
    from talkies import daemon

    _notes(monkeypatch)
    row = _privacy_row(talkies)
    ready, resume, done = (threading.Event() for _ in range(3))
    original = daemon.learn_corrections
    errors = []

    def delayed(*args, **kwargs):
        ready.set()
        assert resume.wait(3)
        return original(*args, **kwargs)

    def work():
        try:
            talkies._learn_from_edit(SAID, FIXED, row, "Synthetic App")
        except BaseException as exc:
            errors.append(exc)
        finally:
            done.set()

    monkeypatch.setattr(daemon, "learn_corrections", delayed)
    thread = threading.Thread(target=work)
    thread.start()
    assert ready.wait(2)
    assert _privacy_delete(talkies, row)["deleted"]
    resume.set()
    assert done.wait(2)
    thread.join(2)
    assert errors == [] and talkies.learned()["suggestions"] == []


def test_unrelated_deletion_preserves_a_live_correction_watch(talkies, monkeypatch):
    _notes(monkeypatch)
    row, other = _privacy_row(talkies), _privacy_row(talkies)
    ready, resume, done = (threading.Event() for _ in range(3))

    def watch(_target, _pasted, found, _stop):
        ready.set()
        assert resume.wait(3)
        found(FIXED)
        done.set()
        return "changed"

    monkeypatch.setattr("talkies.daemon.watch_field", watch)
    talkies._watch_edits(SAID, row, "Synthetic App", None)
    assert ready.wait(2)
    assert _privacy_delete(talkies, other)["deleted"]
    resume.set()
    assert done.wait(2)
    assert [item["transcript_id"] for item in talkies.learned()["suggestions"]] == [row]


def test_a_source_removed_before_learning_offers_nothing(talkies, monkeypatch):
    _notes(monkeypatch)
    row = _privacy_row(talkies)
    assert _privacy_delete(talkies, row)["deleted"]
    assert talkies._learn_from_edit(SAID, FIXED, row, "Synthetic App") == []
    assert talkies.learned()["suggestions"] == []


def test_age_retention_forgets_pending_corrections(talkies, monkeypatch):
    from datetime import datetime, timedelta

    _notes(monkeypatch)
    row = talkies.store.save(
        mode="dictation",
        text=SAID,
        audio_path=None,
        note_path=None,
        metadata={},
        status="pasted",
        created_at=datetime.now().astimezone() - timedelta(days=10),
    )
    assert talkies._learn_from_edit(SAID, FIXED, row, "Synthetic App")
    talkies.config.behavior.dictation_text_retention_days = 1
    monkeypatch.setattr(talkies, "_clock_agrees", lambda: True)
    assert talkies.prune_words() == 1
    assert talkies.learned()["suggestions"] == []


def test_import_undo_forgets_pending_corrections(talkies, monkeypatch):
    from talkies.store import as_imported

    _notes(monkeypatch)
    metadata = {"source": "synthetic", "imported": "2026-12-31"}
    metadata["imported_as"] = as_imported(SAID, metadata)
    row = talkies.store.save(
        mode="dictation",
        text=SAID,
        audio_path=None,
        note_path=None,
        metadata=metadata,
        status="pasted",
    )
    assert talkies._learn_from_edit(SAID, FIXED, row, "Synthetic App")
    assert talkies._remove_imported("synthetic") == 1
    assert talkies.learned()["suggestions"] == []


def test_failed_permanent_deletion_preserves_pending_corrections(talkies, monkeypatch):
    _notes(monkeypatch)
    row = _privacy_row(talkies)
    assert talkies._learn_from_edit(SAID, FIXED, row, "Synthetic App")
    expected = talkies.learned()["suggestions"]
    monkeypatch.setattr(talkies.store, "delete_discarded", lambda _row: None)
    talkies.store.set_status(row, "cancelled")
    with pytest.raises(ValueError, match="restored meanwhile"):
        talkies.delete_permanently(row)
    assert talkies.learned()["suggestions"] == expected


def test_old_watch_is_revoked_even_if_source_number_and_time_are_reused(talkies, monkeypatch):
    _notes(monkeypatch)
    row = _privacy_row(talkies)
    before = talkies.store.get(row)
    ready, resume, done = (threading.Event() for _ in range(3))

    def watch(_target, _pasted, found, _stop):
        ready.set()
        assert resume.wait(3)
        found(FIXED)
        done.set()
        return "changed"

    monkeypatch.setattr("talkies.daemon.watch_field", watch)
    talkies._watch_edits(SAID, row, "Synthetic App", None)
    assert ready.wait(2)
    assert _privacy_delete(talkies, row)["deleted"]
    original_get = talkies.store.get
    # An adversarial store snapshot. Normal allocation already prevents ID reuse.
    monkeypatch.setattr(
        talkies.store, "get", lambda ident: before if ident == row else original_get(ident)
    )
    resume.set()
    assert done.wait(2)
    assert talkies.learned()["suggestions"] == []


def test_spoken_fix_cache_cannot_be_remembered_after_source_deletion(key):
    row = say(key, SAID)["transcript_id"]
    correct(key, "Priya")
    assert key.second.fix is not None
    assert _privacy_delete(key, row)["deleted"]
    assert key.second.fix is None and key.second.choice is None
    assert key._typed is None
    assert not key.handle({"command": "remember_fix"})["ok"]
    assert "Kriya" not in key.config.replacements


def test_spoken_correction_parser_cannot_reappend_a_deleted_sources_offer(key, monkeypatch):
    from talkies import second_key

    row = say(key, SAID)["transcript_id"]
    last = key.second.last()
    ready, resume, done = (threading.Event() for _ in range(3))
    original = second_key.learn_corrections
    errors = []

    def delayed(*args, **kwargs):
        ready.set()
        assert resume.wait(3)
        return original(*args, **kwargs)

    def work():
        try:
            key.second._to_learn(last, FIXED)
        except BaseException as exc:
            errors.append(exc)
        finally:
            done.set()

    monkeypatch.setattr(second_key, "learn_corrections", delayed)
    thread = threading.Thread(target=work)
    thread.start()
    assert ready.wait(2)
    assert _privacy_delete(key, row)["deleted"]
    resume.set()
    assert done.wait(2)
    thread.join(2)
    assert errors == [] and key.learned()["suggestions"] == []


def test_stale_two_dictionary_remember_cannot_restore_a_deleted_fix(key):
    _set(key, "Everyday", dictionaries=["Acme"])
    row = say(key, SAID)["transcript_id"]
    correct(key, "Priya")
    stale = key.second.fix
    assert stale is not None and len(stale.lists) == 2
    assert _privacy_delete(key, row)["deleted"]
    # Emulate an already-captured reference arriving after the source was removed.
    key.second.fix = stale
    assert not key.handle({"command": "remember_fix"})["ok"]
    assert key.second.fix is None
    assert key.learned()["suggestions"] == []
