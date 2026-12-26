"""Named dictionaries stay with the mode, including live recognition and retry."""

from __future__ import annotations

import json
import wave
from pathlib import Path

import pytest
import test_service_modes as service_modes
from test_service_modes import _dictate, _set, _start
from test_web_app import NODE, run_page

from talkies import modes, own_words
from talkies.config import Config, load_config, save_dictionaries, save_modes
from talkies.store import recording_sidecar


@pytest.fixture
def talkies(tmp_path, monkeypatch):
    return service_modes.talkies.__wrapped__(tmp_path, monkeypatch)


def test_named_sets_round_trip_and_override_personal_case_insensitively(tmp_path: Path):
    path = tmp_path / "config.toml"
    path.write_text('[replacements]\n"plim see" = "Personal"\n')
    save_dictionaries(
        {"Client <one>": {"Plim See": "Plimsy"}, "Client two": {"plim see": "PlimSee"}}, path
    )
    tables, _ = modes.changed(
        {},
        "Client work",
        {"dictionaries": ["Client <one>", "Client two"], "personal_dictionary": False},
        adding=True,
    )
    save_modes(tables, path)
    config = load_config(path)
    client = modes.of(config)["Client work"]
    assert client.dictionaries == ("Client <one>", "Client two")
    assert client.profile(config).replacements == {"plim see": "PlimSee"}
    assert modes.BUILT_IN["Everyday"].profile(config).replacements == {"plim see": "Personal"}
    save_dictionaries({"Client two": {"word": "New"}}, path)
    assert load_config(path).modes == tables
    assert load_config(path).dictionaries == {"Client two": {"word": "New"}}


def test_custom_dictionary_changes_both_recognition_and_final_text(talkies):
    talkies.config.replacements = {"plim see": "Personal"}
    assert talkies.handle(
        {"command": "set_dictionary", "name": "Client", "entries": {"plim see": "Plimsy"}}
    )["ok"]
    _set(talkies, "Client work", dictionaries=["Client"], personal_dictionary=False)
    heard = []
    talkies.transcriber.transcribe = lambda _path: (
        heard.append(own_words.wanted()) or "plim see",
        {"model": "fake"},
    )
    assert _dictate(talkies, dictation_mode="Client work")["text"] == "Plimsy"
    assert heard[-1] == ("Plimsy",)
    assert _dictate(talkies)["text"] == "Personal"
    assert heard[-1] == ("Personal",)
    assert own_words.wanted() == ()


def test_active_dictionary_is_pinned_and_chunk_recognition_uses_it(talkies, monkeypatch):
    talkies.config.replacements = {"old": "Personal"}
    talkies.config.dictionaries = {"Client": {"plim see": "Plimsy"}}
    _set(talkies, "Client work", dictionaries=["Client"], personal_dictionary=False)
    assert _start(talkies, dictation_mode="Client work")["ok"]
    active = talkies.active
    talkies.config.dictionaries["Client"] = {"other": "Other"}
    assert talkies._words_to_hear(active) == ["Plimsy"]
    monkeypatch.setattr(talkies._pace, "timed", lambda *a, **k: lambda sound: own_words.wanted())
    monkeypatch.setattr("talkies.daemon.LiveTranscript", lambda path, hear, **kw: hear)
    talkies.config.behavior.dictation_text = "pieces"
    transcribe = talkies._live_dictation(active.path, talkies.transcriber, recording=active)
    assert transcribe(None) == ("Plimsy",)
    assert modes.of_recording(active.chosen, talkies.config, "dictation").replacements == {
        "plim see": "Plimsy"
    }
    talkies.handle({"command": "cancel"})


def test_retry_and_meeting_do_not_borrow_another_mode(talkies):
    talkies.config.replacements = {"personal": "Personal"}
    talkies.config.dictionaries = {"Client": {"client": "Clientword"}}
    _set(talkies, "Client work", dictionaries=["Client"], personal_dictionary=False)
    row = {
        "mode": "dictation",
        "metadata_json": json.dumps({"dictation_mode": {"name": "Client work"}}),
    }
    assert talkies._words_to_hear(row) == ["Clientword"]
    assert talkies._words_to_hear({**row, "mode": "meeting"}) == ["Personal"]
    assert talkies._words_to_hear() == ["Personal"]
    _set(talkies, "Client work", spell_vocabulary=False)
    assert talkies._words_to_hear(row) == []


def test_builtin_scopes_remember_their_mode(talkies):
    talkies.config.dictionaries = {"Client": {"client": "Clientword"}}
    _set(talkies, "Everyday", dictionaries=["Client"], personal_dictionary=False)
    chosen = talkies.modes.choose(None, None)
    kept = modes.kept(chosen)
    assert kept["dictation_mode"]["dictionaries"] == ["Client"]
    custom = modes.Chosen(
        modes.Mode("Removed", dictionaries=("Client",), personal_dictionary=False)
    )
    restored = modes.of_row(modes.kept(custom), Config(dictionaries=talkies.config.dictionaries))
    assert restored.mode.profile(talkies.config).replacements == {"client": "Clientword"}


def test_a_list_put_on_everyday_counts_for_what_was_dictated_before_it(talkies, tmp_path):
    from test_retry_turns import saved

    talkies.config.replacements = {"plim see": "Personal"}
    before = saved(talkies, tmp_path, seconds=2, text="The plim see build", app_name="Notes")
    note = saved(talkies, tmp_path, seconds=2, mode="note", text="The plim see build")
    talkies.config.dictionaries = {"Client": {"plim see": "Plimsy"}}
    _set(talkies, "Everyday", dictionaries=["Client"])
    heard = []
    talkies.transcriber.transcribe = lambda _path: (
        heard.append(own_words.wanted()) or "the plim see build",
        {"model": "new"},
    )
    for mode in ({"mode": "Everyday"}, {}):
        done = talkies.handle({"command": "retry_transcript", "transcript_id": before, **mode})
        assert done["text"] == "the Plimsy build" and heard[-1] == ("Plimsy",)
    done = talkies.handle({"command": "retry_transcript", "transcript_id": note})
    assert done["text"] == "the Personal build"  # a voice note has no mode


def test_a_dictation_recovered_after_a_crash_knows_its_mode(talkies):
    talkies.config.dictionaries = {"Client": {"plim see": "Plimsy"}}
    _set(talkies, "Client work", dictionaries=["Client"], personal_dictionary=False)
    assert _start(talkies, dictation_mode="Client work")["ok"]
    path = talkies.active.path
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, 16_000, 0, "NONE", ""))
        out.writeframes(b"\x10\x20" * 32_000)
    talkies.active = None  # Talkies is gone, and starts again
    (row,) = talkies.store.recover_orphaned_audio(path.parent)
    metadata = json.loads(talkies.store.get(row)["metadata_json"])
    assert metadata["dictation_mode"]["name"] == "Client work"
    assert not list(path.parent.glob("*.json"))
    talkies.transcriber.transcribe = lambda _path: ("the plim see build", {"model": "new"})
    done = talkies.handle({"command": "retry_transcript", "transcript_id": row})
    assert done["text"] == "the Plimsy build"


def test_only_a_dictation_with_a_mode_has_a_file_beside_it(talkies):
    _set(talkies, "Exact", kinds=["code"])
    for mode, files in ((None, False), ("Exact", True)):
        assert _start(talkies, **({"dictation_mode": mode} if mode else {}))["ok"]
        sidecar = recording_sidecar(talkies.active.path)
        assert sidecar.exists() is files
        talkies.handle({"command": "stop"})
        assert not sidecar.exists()


@pytest.mark.parametrize(
    "entries", [{"": "empty"}, {"a": 2}, {"a": "x", "A": "y"}, [], {"x": "z" * 501}]
)
def test_bad_named_lists_leave_existing_words_alone(talkies, entries):
    talkies.config.dictionaries = {"Client": {"client": "Clientword"}}
    result = talkies.handle({"command": "set_dictionary", "name": "Client", "entries": entries})
    assert not result["ok"]
    assert talkies.config.dictionaries == {"Client": {"client": "Clientword"}}


@pytest.mark.skipif(NODE is None, reason="node runs the page")
def test_dictionary_page_escapes_names_and_copies_scope(tmp_path, talkies, monkeypatch):
    talkies.config.dictionaries = {"Client <b>": {"<heard>": "<written>"}}
    monkeypatch.setattr(type(talkies), "_model_name", "small.en")
    talkies.config.transcription.meeting_model = "small"
    assert _set(
        talkies,
        "Client work",
        dictionaries=["Client <b>"],
        personal_dictionary=False,
        speech_source="meeting",
        local_model="writer:1",
        sites=["client.example"],
        language="de",
    )["ok"]
    view = talkies.modes.view()
    script = """
H.routes["/api/modes"] = () => (VIEW);
go("modes"); await H.advance(0);
S.wordSet = "Client <b>"; S.modeOpen="Client work"; updatePage();
const page=nodes.page.innerHTML;
const current=findMode("Client work");
const edited={...current,dictionaries:[],personal_dictionary:true,
              sites:[],local_model:'',speech_source:''};
const restored=modeChange(edited,current);
await copyMode("Client work");
return {page,restored,posted:H.sent("/api/modes").map(x=>x.body)};
""".replace("VIEW", json.dumps(view))
    result = run_page(tmp_path, script)
    assert "Client &lt;b&gt;" in result["page"] and "<written>" not in result["page"]
    assert "&lt;written&gt;" in result["page"]
    assert result["posted"][-1]["fields"]["dictionaries"] == ["Client <b>"]
    assert result["posted"][-1]["fields"]["personal_dictionary"] is False
    assert '<option value="de" selected>German</option>' in result["page"]
    copied = result["posted"][-1]["fields"]
    assert copied["speech_source"] == "meeting" and copied["local_model"] == "writer:1"
    assert "sites" not in copied
    assert result["restored"] == {
        "dictionaries": ["Client <b>"],
        "personal_dictionary": False,
        "sites": ["client.example"],
        "local_model": "writer:1",
        "speech_source": "meeting",
    }


def test_export_and_selective_import_preserve_lists_and_resolve_conflicts(talkies):
    from talkies import bring, takeout
    from talkies.config import load_config

    talkies.modes.dictionary("Client", {"plim see": "Plimsy"})
    _set(talkies, "Client work", dictionaries=["Client"], personal_dictionary=False)
    given = takeout.settings(talkies.config)
    assert given["dictionaries"] == {"Client": {"plim see": "Plimsy"}}
    talkies.modes.dictionary("Client", {"plim see": "Other"})
    talkies.config.modes = {}
    preview = bring.look(talkies, given)
    changed = next(x for x in preview["items"] if x["group"] == "dictionaries")
    assert "Other" in changed["here"] and "Plimsy" in changed["there"]
    ids = [x["id"] for x in preview["items"] if "here" not in x]
    assert not bring.bring(talkies, given, ids)["refused"]
    assert talkies.config.dictionaries["Client"] == {"plim see": "Other"}
    assert talkies.config.modes["Client work"]["dictionaries"] == ["Client"]
    assert not talkies.config.modes["Client work"]["personal_dictionary"]
    assert not bring.bring(talkies, given, [changed["id"]])["refused"]
    assert load_config().dictionaries["Client"] == {"plim see": "Plimsy"}


def test_retranscribing_keeps_dictionary_after_custom_mode_is_removed(talkies):
    talkies.config.replacements = {"plim see": "Personal"}
    talkies.modes.dictionary("Client", {"plim see": "Plimsy"})
    _set(talkies, "Client work", dictionaries=["Client"], personal_dictionary=False)
    heard = []
    talkies.transcriber.transcribe = lambda path: (
        heard.append(own_words.wanted()) or "plim see",
        {"model": "fake"},
    )
    done = _dictate(talkies, dictation_mode="Client work")
    assert done["text"] == "Plimsy"
    talkies.handle({"command": "remove_mode", "name": "Client work"})
    result = talkies.handle({"command": "retry_transcript", "transcript_id": done["transcript_id"]})
    assert result["ok"] and result["text"] == "Plimsy"
    assert heard == [("Plimsy",), ("Plimsy",)]


def test_dictionary_endpoint_and_imported_names_are_previewed(talkies):
    from test_dashboard import TOKEN, _send_json

    from talkies.dashboard import start_dashboard

    handle = start_dashboard(talkies, port=0, token=TOKEN)
    try:
        shown = _send_json(
            f"{handle.url}api/modes",
            "POST",
            {"dictionary": "Client", "entries": {"plim see": "Plimsy"}},
        )
        assert shown["dictionaries"] == {"Client": {"plim see": "Plimsy"}}
        result = _send_json(
            f"{handle.url}api/modes",
            "POST",
            {
                "name": "Client work",
                "adding": True,
                "fields": {"dictionaries": ["Client"], "personal_dictionary": False},
            },
        )
        assert result["modes"][-1]["dictionaries"] == ["Client"]
    finally:
        handle.shutdown()
    assert not talkies.handle({"command": "set_dictionary", "name": "client", "entries": {}})["ok"]
    assert load_config().dictionaries == {"Client": {"plim see": "Plimsy"}}


def test_importing_a_mode_resets_unselected_model_overrides(talkies):
    from talkies import bring, takeout

    assert _set(talkies, "Client", sites=["client.example"])["ok"]
    incoming = takeout.settings(talkies.config)
    assert _set(talkies, "Client", speech_source="meeting", local_model="writer:1")["ok"]
    preview = bring.look(talkies, incoming)
    ids = [x["id"] for x in preview["items"] if x["group"] == "modes"]
    assert ids and not bring.bring(talkies, incoming, ids)["refused"]
    restored = talkies.modes.find("Client")
    assert restored.sites == ("client.example",)
    assert restored.local_model == restored.speech_source == ""
