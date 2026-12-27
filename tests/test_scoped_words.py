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
from talkies.config import Config, config_dir, load_config, save_dictionaries, save_modes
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


def test_bringing_in_finds_a_list_whatever_its_capitals_and_never_points_at_none(talkies):
    from talkies import bring

    talkies.modes.dictionary("acme", {"plim see": "Plimsy"}, adding=True)
    given = {
        "dictionaries": {"Acme": {"plim see": "Other"}, "Borealis": {"bore alice": "Borealis"}},
        "modes": {"Client": {"dictionaries": ["Acme", "Borealis"], "sites": ["client.example"]}},
    }
    ones = {one["id"]: one for one in bring.look(talkies, given)["items"]}
    acme, client = ones["dictionaries:acme"], ones["modes:client"]
    assert acme["name"] == "acme" and "Plimsy" in acme["here"] and "Other" in acme["there"]
    assert "here" not in ones["dictionaries:borealis"]
    # The mode alone: it uses the list that is here, and says which isn't.
    done = bring.bring(talkies, given, [client["id"]])["done"]
    assert done[0]["note"] == "it comes without its dictionary Borealis, which isn’t here"
    assert talkies.config.modes["Client"]["dictionaries"] == ["acme"]
    # With its lists, it has them all, and the one here is changed, not doubled.
    everything = bring.bring(talkies, given, list(ones))
    assert not everything["refused"] and not any("note" in one for one in everything["done"])
    assert load_config().dictionaries["acme"] == {"plim see": "Other"}
    assert set(load_config().dictionaries) == {"acme", "Borealis"}
    assert load_config().modes["Client"]["dictionaries"] == ["acme", "Borealis"]
    assert bring.look(talkies, given)["items"] == []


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
        result = _send_json(
            f"{handle.url}api/modes",
            "POST",
            {"dictionary": "Acme", "previous": "Client", "entries": {"plim see": "Plimsy"}},
        )
        assert result["modes"][-1]["dictionaries"] == ["Acme"]
        gone = _send_json(f"{handle.url}api/modes", "POST", {"dictionary": "Acme", "entries": None})
        assert gone["dictionaries"] == {} and gone["modes"][-1]["dictionaries"] == []
        _send_json(
            f"{handle.url}api/modes",
            "POST",
            {"dictionary": "Client", "entries": {"plim see": "Plimsy"}, "adding": True},
        )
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


def test_a_new_list_never_replaces_one_that_is_there(talkies):
    talkies.modes.dictionary("Atlas", {"at less": "Atlas", "vantolio": "Vantolio"}, adding=True)
    request = {"command": "set_dictionary", "entries": {"one": "One"}, "adding": True}
    for name in ("Atlas", "atlas", " ATLAS "):
        refused = talkies.handle({**request, "name": name})
        assert refused["error"] == "There is already a dictionary called Atlas"
    assert load_config().dictionaries == {"Atlas": {"at less": "Atlas", "vantolio": "Vantolio"}}


def test_a_list_changed_since_it_was_opened_is_left_as_it_is(talkies):
    opened = {"at less": "Atlas"}
    talkies.modes.dictionary("Atlas", opened, adding=True)
    talkies.modes.dictionary("Atlas", {**opened, "from": "Window A"}, was=opened)
    mine = {"command": "set_dictionary", "name": "Atlas", "entries": {"mine": "Mine"}}
    refused = talkies.handle({**mine, "was": opened})
    assert refused["error"] == "Atlas has changed since, so it was left as it is"
    assert load_config().dictionaries == {"Atlas": {"at less": "Atlas", "from": "Window A"}}
    gone = talkies.handle({**mine, "name": "Borealis", "was": opened})
    assert gone["error"] == "There is no dictionary called Borealis now"
    assert set(load_config().dictionaries) == {"Atlas"}


def test_a_renamed_or_removed_list_takes_the_modes_that_use_it_along(talkies):
    words = {"at less": "Atlas"}
    for name in ("Atlas", "Borealis"):
        talkies.modes.dictionary(name, words, adding=True)
    _set(talkies, "Atlas work", dictionaries=["Atlas", "Borealis"], personal_dictionary=False)
    _set(talkies, "Everyday", dictionaries=["Atlas"])
    rename = {"command": "set_dictionary", "previous": "Atlas", "entries": words}
    taken = talkies.handle({**rename, "name": "borealis"})
    assert taken["error"] == "There is already a dictionary called Borealis"
    assert talkies.handle({**rename, "name": "Atlas Corp", "was": words})["ok"]
    saved = load_config()
    assert list(saved.dictionaries) == ["Atlas Corp", "Borealis"]
    assert saved.modes["Atlas work"]["dictionaries"] == ["Atlas Corp", "Borealis"]
    assert saved.modes["Everyday"]["dictionaries"] == ["Atlas Corp"]
    assert talkies.modes.find("Atlas work").profile(talkies.config).replacements == words
    # Its capitals alone are another name too.
    assert talkies.handle({**rename, "previous": "Atlas Corp", "name": "ATLAS"})["ok"]
    remove = {"command": "remove_dictionary", "name": "ATLAS"}
    changed = talkies.handle({**remove, "was": {"other": "Other"}})
    assert changed["error"] == "ATLAS has changed since, so it was left as it is"
    assert talkies.handle({**remove, "was": words})["ok"]
    saved = load_config()
    assert saved.dictionaries == {"Borealis": words}
    assert saved.modes["Atlas work"]["dictionaries"] == ["Borealis"]
    assert "Everyday" not in saved.modes  # as it comes again
    assert "ATLAS" not in (config_dir() / "config.toml").read_text()
    assert talkies.handle(remove)["error"] == "There is no dictionary called ATLAS now"


# The window's editor of lists: a stand-in for the service that keeps them as service_modes.py does.
LISTS = """
let dictionaries = { Atlas: { "at less": "Atlas", vantolio: "Vantolio" } };
const everyday = { name: "Everyday", built_in: true, level: "settings", switches: {}, base: {},
  own: {}, kinds: [], apps: [], sites: [], cues: [], dictionaries: [], personal_dictionary: true };
const work = { ...everyday, name: "Atlas work", built_in: false };
let modes = [everyday, { ...work, dictionaries: ["Atlas", "Borealis"] }];
const view = () => JSON.parse(JSON.stringify({ ok: true, default: "Everyday", next: "", kinds: [],
  languages: [], cue_lists: [], limits: { name: 40 }, dictionaries, modes }));
const refuse = (error) => ({ ok: false, error });
const sorted = (entries) => JSON.stringify(Object.entries(entries).sort());
const same = (a, b) => sorted(a) === sorted(b);
const sent = [];
H.routes["/api/modes"] = ({ method, body }) => {
  if (method === "GET") return view();
  sent.push(body);
  if (!("dictionary" in body)) {
    modes = modes.map((mode) => (mode.name === body.name ? { ...mode, ...body.fields } : mode));
    return view();
  }
  const { dictionary: name, entries, previous, adding, was } = body;
  const old = adding ? "" : previous || name;
  if (adding && name in dictionaries)
    return refuse(`There is already a dictionary called ${name}`);
  if (was && !dictionaries[old]) return refuse(`There is no dictionary called ${old} now`);
  if (was && !same(was, dictionaries[old]))
    return refuse(`${old} has changed since, so it was left as it is`);
  const { [old]: _gone, ...rest } = dictionaries;
  dictionaries = entries === null ? rest : { ...rest, [name]: entries };
  const swap = (one) => (one === old ? (entries === null ? [] : [name]) : [one]);
  if (old && (entries === null || old !== name))
    modes = modes.map((mode) => ({ ...mode, dictionaries: mode.dictionaries.flatMap(swap) }));
  return view();
};
const page = () => nodes.page.innerHTML;
const box = (name) => region(`dictionary-${name}`);
const state = () => page().match(/data-region="dictionary-state"[^>]*>([^<]*)/)[1];
const type = (name, value) => {
  const field = box(name);
  field.value = value;
  onInput({ target: field });
};
const choose = (value) => onChange({ target: { value, dataset: { input: "dictionary-choose" } } });
const press = async (action) => {
  const button = { dataset: { action } };
  await onClick({ target: { closest: (sel) => (sel === "[data-action]" ? button : null) } });
  await H.advance(0);
};
go("modes");
await H.advance(0);
"""


@pytest.mark.skipif(NODE is None, reason="node runs the page")
def test_the_window_keeps_what_is_typed_in_a_list_until_it_is_saved(tmp_path):
    result = run_page(
        tmp_path,
        LISTS
        + """
await press("dictionary-open");
// A new one under a name that is there: refused, and nothing typed is lost.
type("name", "Atlas"); type("entries", "one = One");
await press("dictionary-save");
const open = () => /<details class="more-on" open>/.test(page());
const typed = () => ({ name: box("name").value, words: box("entries").value, open: open() });
const taken = { said: state(), kept: { ...dictionaries.Atlas }, ...typed() };
// Anything else pressed on the page leaves it, and the section stays open.
openMode("Atlas work");
const after = { ...typed(), unsaved: hasUnsavedWork() };
// Another list, and back to the new one.
choose("Atlas");
const atlas = box("entries").value;
choose("");
const back = typed();
// Changed in another window since it was opened: refused, said, and still there.
choose("Atlas");
type("entries", "at less = Atlas\\nmine");
dictionaries = { Atlas: { ...dictionaries.Atlas, theirs: "Theirs" } };
await press("dictionary-save");
const stale = { said: state(), ...typed(), kept: { ...dictionaries.Atlas } };
await press("dictionary-discard");
const fresh = box("entries").value;
type("name", "New one");
await press("dictionary-discard");
choose("");
await press("dictionary-discard");
return { taken, after, atlas, back, stale, fresh, unsaved: hasUnsavedWork(), sent };
""",
    )
    both = {"at less": "Atlas", "vantolio": "Vantolio"}
    typed = {"name": "Atlas", "words": "one = One", "open": True}
    assert result["taken"] == {
        "said": "There is already a dictionary called Atlas",
        "kept": both,
        **typed,
    }
    assert result["after"] == {**typed, "unsaved": True}
    assert result["atlas"] == "at less = Atlas\nvantolio = Vantolio"
    assert result["back"] == typed
    assert result["stale"]["said"].startswith("Atlas has changed since, so it was left as it is.")
    assert result["stale"]["words"] == "at less = Atlas\nmine"
    assert result["stale"]["kept"] == {**both, "theirs": "Theirs"}
    assert result["fresh"] == "at less = Atlas\nvantolio = Vantolio\ntheirs = Theirs"
    assert result["unsaved"] is False
    assert [one["was"] for one in result["sent"] if "was" in one] == [both]


@pytest.mark.skipif(NODE is None, reason="node runs the page")
def test_a_list_takes_the_arrow_the_dictionary_page_teaches(tmp_path):
    """Written "=", "->" or "→", a mishearing is one, not a word spelled with its arrow."""

    result = run_page(
        tmp_path,
        LISTS
        + """
await press("dictionary-open");
type("name", "Cedar");
type("entries", ["atlas kit -> AtlasKit", "plim see → Plimsy", "at less = Atlas", "Vantolio",
  "thin arrow = ->", "equals sign -> ="].join("\\n"));
await press("dictionary-save");
return { cedar: { ...dictionaries.Cedar }, shown: wordLines(dictionaries.Cedar) };
""",
    )
    assert result["cedar"] == {
        "atlas kit": "AtlasKit",
        "plim see": "Plimsy",
        "at less": "Atlas",
        "Vantolio": "Vantolio",
        "thin arrow": "->",
        "equals sign": "=",
    }


@pytest.mark.skipif(NODE is None, reason="node runs the page")
def test_undo_puts_a_list_back_as_it_was_and_nothing_else(tmp_path):
    result = run_page(
        tmp_path,
        LISTS
        + """
const now = () => ({ lists: { ...dictionaries }, modes: modes.map((mode) => mode.dictionaries),
  said: nodes.toast.textContent });
const undo = async (way = "undo") => { await takeBack(way); await H.advance(0); return now(); };
const did = [];
const step = async (action) => { await press(action); did.push(now(), await undo()); };
await press("dictionary-open");
await changeMode({ name: "Everyday", fields: { apps: ["Slack"] } }); // the older step
choose("Atlas");
type("entries", "");
await step("dictionary-save");
type("name", "Atlas Corp");
await step("dictionary-save");
const renamed = await undo("redo");
await undo();
const used = page().includes("Atlas work uses it");
type("entries", "half typed"); // comes back with the list
await step("dictionary-remove");
const draft = box("entries").value;
await press("dictionary-discard");
choose("");
type("name", " Cobalt "); type("entries", "co belt = Cobalt");
await step("dictionary-save");
// Changed elsewhere since: Undo leaves it, says so, and takes nothing else back instead.
choose("Atlas");
type("entries", "mine");
await press("dictionary-save");
dictionaries = { Atlas: { theirs: "Theirs" } };
const theirs = await undo();
return { did, renamed, used, draft, theirs, apps: modes[0].apps };
""",
    )
    before = {"at less": "Atlas", "vantolio": "Vantolio"}
    both = {"lists": {"Atlas": before}, "modes": [[], ["Atlas", "Borealis"]]}
    cleared, back, renamed, back_again, removed, restored, made, unmade = result["did"]
    assert cleared == {**both, "lists": {"Atlas": {}}, "said": "Cleared Atlas"}
    assert back == {**both, "said": "Atlas is as it was"}
    assert renamed["lists"] == {"Atlas Corp": before}
    assert renamed["modes"] == [[], ["Atlas Corp", "Borealis"]]
    assert renamed["said"] == "Renamed Atlas to Atlas Corp"
    assert back_again == {**both, "said": "Atlas has its name back"}
    assert result["renamed"] == renamed and result["used"]
    assert removed["lists"] == {} and removed["modes"] == [[], ["Borealis"]]
    assert removed["said"] == "Removed Atlas, which Atlas work used"
    assert restored == {**both, "said": "Atlas is back"}
    assert result["draft"] == "half typed"
    assert made["said"] == "Added Cobalt" and made["lists"]["Cobalt"] == {"co belt": "Cobalt"}
    assert unmade == {**both, "said": "Removed Cobalt"}
    assert result["theirs"]["lists"] == {"Atlas": {"theirs": "Theirs"}}
    assert result["theirs"]["said"] == "Atlas has changed since, so it was left as it is"
    assert result["apps"] == ["Slack"]


@pytest.mark.skipif(NODE is None, reason="node runs the page")
def test_removing_a_shared_list_says_what_becomes_of_the_file_and_undo_does_too(tmp_path):
    result = run_page(
        tmp_path,
        LISTS
        + """
let shared = ["Atlas"];
const plain = H.routes["/api/modes"];
H.routes["/api/modes"] = (request) => {
  const { dictionary: name, entries } = request.body || {};
  const answer = plain(request);
  if (name === undefined || entries !== null || !shared.includes(name)) return answer;
  shared = [];
  return { ...answer, unshared: "~/Shared/words.json" };
};
const said = [];
const step = async (what) => {
  await what();
  await H.advance(0);
  said.push(nodes.toast.textContent);
};
await press("dictionary-open");
choose("Atlas");
await step(() => press("dictionary-remove"));
await step(() => takeBack("undo"));
await step(() => takeBack("redo"));
choose("");
type("name", "Cobalt"); type("entries", "co belt = Cobalt");
await step(() => press("dictionary-save"));
shared = ["Cobalt"]; // published since, in the terminal
await step(() => takeBack("undo"));
await step(() => takeBack("redo"));
return said;
""",
    )
    gone = ". ~/Shared/words.json no longer gets its words"
    back = ", but ~/Shared/words.json no longer gets its words: publish them again"
    assert result == [
        f"Removed Atlas, which Atlas work used{gone}",
        f"Atlas is back{back}",
        f"Removed Atlas, which Atlas work used{gone}",
        "Added Cobalt",
        f"Removed Cobalt{gone}",
        f"Added Cobalt{back}",
    ]


@pytest.mark.skipif(NODE is None, reason="node runs the page")
def test_a_list_saved_twice_is_sent_once_and_what_is_typed_meanwhile_stays(tmp_path):
    result = run_page(
        tmp_path,
        LISTS
        + """
await press("dictionary-open");
const answer = H.routes["/api/modes"];
let go_on;
const held = new Promise((done) => { go_on = done; });
H.routes["/api/modes"] = async (asked) => {
  if (asked.method !== "GET") await held;
  return answer(asked);
};
type("name", "Borealis"); type("entries", "Plimsy");
const saving = [press("dictionary-save"), press("dictionary-save")];
await H.settle();
type("entries", "Plimsy\\nQuux");
go_on();
await Promise.all(saving);
return { sent: sent.length, said: state(), saved: dictionaries.Borealis,
  shown: [S.wordSet, box("entries").value], unsaved: hasUnsavedWork() };
""",
    )
    assert result == {
        "sent": 1,
        "said": "",
        "saved": {"Plimsy": "Plimsy"},
        "shown": ["Borealis", "Plimsy\nQuux"],
        "unsaved": True,
    }


@pytest.mark.skipif(NODE is None, reason="node runs the page")
def test_a_word_spelled_with_a_sign_stays_when_another_is_added(tmp_path):
    """A line nobody touched is the word it was, whatever a new line like it would mean."""

    result = run_page(
        tmp_path,
        LISTS
        + """
const spelled = { "ptr->next": "ptr->next", "x=1": "x=1", "C→D": "C→D", "a->b": "A to B",
  "thin arrow": "->", "a = b": "a = b", a: "b" };
const as_kept = wordEntries(wordLines(spelled), spelled);
dictionaries.Atlas = { ...spelled };
await loadModes();
await press("dictionary-open");
choose("Atlas");
type("entries", `${box("entries").value}\nMoss -> Moos`);
await press("dictionary-save");
return { as_kept, saved: dictionaries.Atlas, state: state() };
""",
    )
    spelled = {
        "ptr->next": "ptr->next",
        "x=1": "x=1",
        "C→D": "C→D",
        "a->b": "A to B",
        "thin arrow": "->",
        "a = b": "a = b",
        "a": "b",
    }
    assert result == {"as_kept": spelled, "saved": {**spelled, "Moss": "Moos"}, "state": ""}
