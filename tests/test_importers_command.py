"""``talkies import`` and ``talkies export-dictionary``, and the service and window's requests
behind them."""

from __future__ import annotations

import json
from pathlib import Path

import import_profiles as profiles
import pytest
from test_service import service

from talkies import cli
from talkies.config import load_config
from talkies.dashboard import DashboardError, _DashboardContext
from talkies.importers import move
from talkies.store import TranscriptStore


@pytest.fixture
def home(tmp_path: Path, monkeypatch) -> Path:
    place = tmp_path / "home"
    place.mkdir()
    monkeypatch.setenv("HOME", str(place))
    monkeypatch.setattr(move.superwhisper, "_chosen_folder", lambda: None)
    return place


@pytest.fixture
def no_service(monkeypatch) -> list[dict]:
    """No service, and none that can be started: what the command does by itself."""

    asked: list[dict] = []

    def ask(request: dict, **_kwargs) -> dict:
        asked.append(request)
        return {"ok": False, "error": "Could not reach Talkies daemon", "unreachable": True}

    monkeypatch.setattr(cli, "send_request", ask)
    return asked


def test_the_command_lists_shows_imports_and_undoes(home: Path, no_service, capsys) -> None:
    assert cli.main(["import"]) == 0
    assert "No folder of another dictation app is here" in capsys.readouterr().out

    profiles.superwhisper(home / "superwhisper")
    assert cli.main(["import"]) == 0
    out = capsys.readouterr().out
    assert "superwhisper  Superwhisper" in out and "Nothing has been opened yet" in out

    assert cli.main(["import", "superwhisper"]) == 0
    out = capsys.readouterr().out
    assert "kestrel works → Kestrelworks" in out and "Stays behind" in out
    assert "3 new  (--also modes)" in out and "2 new  (--also modes,apps)" in out
    assert "your words leave this computer" in " ".join(out.split())
    assert "talkies import superwhisper --apply" in out
    assert TranscriptStore().recent(5) == [] and load_config().replacements == {}
    assert no_service == []  # looking asks the service for nothing

    assert cli.main(["import", "superwhisper", "--apply"]) == 0
    assert "2 words, 2 replacements, 1 snippet, 2 styles, 2 dictations, 1 meeting." in (
        capsys.readouterr().out
    )
    assert load_config().modes == {}  # left out unless asked for
    assert len(TranscriptStore().recent(9)) == 3

    assert cli.main(["import", "superwhisper", "--apply"]) == 0
    assert "Nothing new" in capsys.readouterr().out
    assert cli.main(["import"]) == 0
    assert "(imported 20" in capsys.readouterr().out

    assert cli.main(["import", "--undo", "superwhisper"]) == 0
    assert "3 from History" in capsys.readouterr().out
    assert TranscriptStore().recent(5) == [] and load_config().replacements == {}
    assert cli.main(["import", "--undo", "superwhisper"]) == 1
    assert "Nothing from Superwhisper" in capsys.readouterr().err


def test_kinds_and_a_folder_can_be_named(home: Path, tmp_path: Path, no_service, capsys) -> None:
    profiles.superwhisper(tmp_path / "old mac" / "superwhisper")
    where = ["--from", str(tmp_path / "old mac")]
    assert cli.main(["import", "superwhisper", *where, "--apply", "--only", "words"]) == 0
    assert no_service[-1]["folder"] == str(tmp_path / "old mac")
    assert no_service[-1]["kinds"] == ["words"]
    assert cli.main(["import", "superwhisper", *where, "--apply", "--also", "modes"]) == 0
    assert "Haiku" in load_config().modes
    capsys.readouterr()
    assert cli.main(["import", "superwhisper", *where, "--only", "scripts"]) == 1
    assert "No such kind: scripts" in capsys.readouterr().err


@pytest.mark.parametrize(
    "arguments",
    [
        ["import", "--apply"],
        ["import", "nosuchapp"],
        ["import", "missing.csv"],
        ["import", "superwhisper", "--from", "/nonexistent-folder"],
        ["import", "words.csv", "--undo"],
    ],
)
def test_what_cannot_be_imported_says_why(arguments, home: Path, no_service, capsys) -> None:
    assert cli.main(arguments) == 1
    assert capsys.readouterr().err.startswith("talkies: ")
    assert no_service == []


def test_a_dictionary_file_in_and_out(home: Path, tmp_path: Path, no_service, capsys) -> None:
    file = profiles.put(tmp_path / "words.csv", "heard,write\nkestrel works,Kestrelworks\n")
    assert cli.main(["import", str(file)]) == 0
    assert load_config().replacements == {}
    assert cli.main(["import", str(file), "--apply"]) == 0
    assert load_config().replacements == {"kestrel works": "Kestrelworks"}
    capsys.readouterr()

    assert cli.main(["export-dictionary"]) == 0
    assert "replacement,kestrel works,Kestrelworks" in capsys.readouterr().out
    out = tmp_path / "out.json"
    assert cli.main(["export-dictionary", str(out)]) == 0
    assert json.loads(out.read_text())["replacements"][0]["write"] == "Kestrelworks"
    assert cli.main(["export-dictionary", str(out)]) == 1  # never over a file that is there
    assert "already there" in capsys.readouterr().err

    assert cli.main(["import", "file", "--undo"]) == 0
    assert load_config().replacements == {}


def test_a_running_service_imports_into_the_settings_it_is_using(
    home: Path, tmp_path: Path, monkeypatch, capsys
) -> None:
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(cli, "send_request", lambda request, **_kwargs: instance.handle(request))
    profiles.superwhisper(home / "superwhisper")
    assert cli.main(["import", "superwhisper", "--apply"]) == 0
    assert instance.config.replacements["omw"] == "on my way"
    assert "Kestrelworks" in instance._vocabulary()
    # An edit made in the window next keeps what was imported.
    instance.update_replacement("zeta", "Zetta")
    assert load_config().replacements.keys() >= {"zeta", "omw"}
    assert cli.main(["import", "superwhisper", "--undo"]) == 0
    assert instance.config.replacements == load_config().replacements == {"zeta": "Zetta"}
    assert instance.store.recent(5) == []


def test_the_command_says_what_stays_and_how_to_delete_it(home: Path, no_service, capsys) -> None:
    profiles.superwhisper(home / "superwhisper")
    assert cli.main(["import", "superwhisper", "--apply"]) == 0
    store = TranscriptStore()
    meeting = next(row for row in store.recent(9) if row["mode"] == "meeting")
    store.update_metadata(meeting["id"], {"notes": "Ring back."})
    capsys.readouterr()
    assert cli.main(["import", "superwhisper", "--undo"]) == 0
    said = capsys.readouterr().out
    assert "2 from History" in said and "Still in History: 1 meeting you’ve worked on" in said
    assert "talkies import superwhisper --undo --worked-on" in said
    assert store.get(meeting["id"]) is not None
    assert cli.main(["import", "superwhisper", "--worked-on"]) == 1
    assert "goes with --undo" in capsys.readouterr().err
    assert cli.main(["import", "superwhisper", "--undo", "--worked-on"]) == 0
    assert "1 from History" in capsys.readouterr().out and store.get(meeting["id"]) is None


def test_the_service_leaves_a_meeting_worked_on_and_its_write_up_alone(
    home: Path, tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    profiles.superwhisper(home / "superwhisper")
    request = {"command": "import", "app": "superwhisper"}
    instance.handle({**request, "action": "apply", "kinds": ["dictations", "meetings"]})
    meeting = next(row for row in instance.store.recent(5) if row["mode"] == "meeting")
    instance.store.update_metadata(meeting["id"], {"notes": "Ring back."})
    stopped = []
    instance._writing_up.add(meeting["id"])  # it stays, so it needn't be waited for
    instance._sending[meeting["id"]] = {lambda: stopped.append(1)}
    done = instance.handle({**request, "action": "undo"})
    assert done["removed"]["history"] == 2 and done["worked_on"] == {"meetings": 1}
    assert stopped == [] and instance.store.get(meeting["id"]) is not None
    refused = instance.handle({**request, "action": "undo", "worked_on": True})
    assert not refused["ok"] and "still working" in refused["error"]
    instance._writing_up.clear()
    done = instance.handle({**request, "action": "undo", "worked_on": True})
    assert done["removed"]["history"] == 1 and stopped == [1]


def test_the_service_refuses_to_remove_what_it_is_working_on(
    home: Path, tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    profiles.superwhisper(home / "superwhisper")
    request = {"command": "import", "app": "superwhisper"}
    done = instance.handle({**request, "action": "apply", "kinds": ["words", "meetings"]})
    assert done["added"]["meetings"] == 1
    (meeting,) = instance.store.recent(5)
    instance._writing_up.add(meeting["id"])
    refused = instance.handle({**request, "action": "undo"})
    assert not refused["ok"] and "still working" in refused["error"]
    assert instance.store.get(meeting["id"]) and "Kestrelworks" in instance.config.replacements
    instance._writing_up.clear()
    dropped = []
    monkeypatch.setattr(instance, "_drop_meeting_chat", lambda row: dropped.append(row["id"]) or [])
    assert instance.handle({**request, "action": "undo"})["ok"]
    assert dropped == [meeting["id"]] and instance._deleting == set()


def test_the_service_picks_no_mode_brought_over_and_keeps_only_the_ones_in_use(
    home: Path, tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    profiles.superwhisper(home / "superwhisper")
    request = {"command": "import", "app": "superwhisper"}
    done = instance.handle({**request, "action": "apply", "kinds": ["modes"]})
    assert done["added"]["modes"] == 3 and "Haiku" in instance.config.modes
    assert instance.modes.picked == "" and instance.config.behavior.default_mode == "Everyday"

    instance.modes.picked = "Voice to text"
    instance.set_option("default_mode", "Haiku")
    done = instance.handle({**request, "action": "undo"})
    assert done["removed"]["settings"] == 2 and done["kept"] == 1
    assert list(instance.config.modes) == list(load_config().modes) == ["Haiku"]
    assert instance.modes.picked == ""
    assert instance.config.behavior.default_mode == "Haiku"
    assert load_config().behavior.default_mode == "Haiku"


def test_the_service_keeps_a_mode_whose_rewrite_the_user_has_said_more_about(
    home: Path, tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    profiles.superwhisper(home / "superwhisper")
    request = {"command": "import", "app": "superwhisper"}
    instance.handle({**request, "action": "apply", "kinds": ["modes"]})
    assert "writes" not in instance.config.modes["Haiku"]  # only the user chooses that
    instance.modes.update("Haiku", {"writes": "new"})
    found = instance.handle({**request, "action": "preview"})
    shown = next(kind for kind in found["kinds"] if kind["key"] == "modes")
    assert shown["new"] == 0 and shown["already"] == 3
    done = instance.handle({**request, "action": "undo"})
    assert done["removed"]["settings"] == 2 and done["kept"] == 1

    # Chosen and then taken back, it is as it came.
    instance.modes.update("Haiku", None)
    instance.handle({**request, "action": "apply", "kinds": ["modes"]})
    instance.modes.update("Haiku", {"writes": "edit"})
    instance.modes.update("Haiku", {"writes": ""})
    done = instance.handle({**request, "action": "undo"})
    assert done["removed"]["settings"] == 3 and done["kept"] == 0


def test_the_window_asks_the_same_and_never_names_a_folder(
    home: Path, tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    context = _DashboardContext.from_target(instance)
    elsewhere = profiles.aqua(tmp_path / "elsewhere")
    with pytest.raises(DashboardError, match="isn’t on this computer"):
        context.import_from({"action": "preview", "app": "aqua", "folder": str(elsewhere)})
    profiles.aqua(profiles.support(home, "Aqua Voice"))
    found = context.import_from({"action": "preview", "app": "aqua"})
    assert "settings" not in found and found["kinds"][0]["samples"] == ["Brightmere"]
    done = context.import_from({"action": "apply", "app": "aqua", "kinds": ["words"]})
    assert done["settings"]["replacements"][0]["phrase"] == "Brightmere"
    undone = context.import_from({"action": "undo", "app": "aqua"})
    assert undone["settings"]["replacements"] == []


def test_hex_words_are_previewed_applied_once_and_undone(
    home: Path, tmp_path: Path, no_service, capsys
) -> None:
    file = profiles.put(
        tmp_path / "Names.hexwords",
        {
            "format": "hex.words",
            "version": 1,
            "vocabulary": [{"term": "Talkies", "soundsLike": ["talk keys", "talk ease"]}],
            "replacements": [{"heard": "dot pie", "write": ".py"}],
        },
    )
    before = file.read_bytes()
    assert cli.main(["import", str(file)]) == 0
    assert "talk keys → Talkies" in capsys.readouterr().out
    assert load_config().replacements == {} and no_service == []
    expected = {
        "Talkies": "Talkies",
        "talk keys": "Talkies",
        "talk ease": "Talkies",
        "dot pie": ".py",
    }
    for _ in range(2):
        assert cli.main(["import", str(file), "--apply"]) == 0
        assert load_config().replacements == expected
    assert cli.main(["import", "file", "--undo"]) == 0
    assert load_config().replacements == {}
    assert file.read_bytes() == before


def _upload(name: str, data: bytes) -> dict:
    import base64

    return {"name": name, "data": base64.b64encode(data).decode("ascii")}


def test_selected_file_is_previewed_before_import_and_removed_with_all_files(
    home: Path, tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    context = _DashboardContext.from_target(instance)
    instance.config.replacements = {"Atlas": "My existing name"}
    source = b"Term (required),Sounds like\nAtlas,at lass\nNova,no va\n"
    request = {"app": "file", "upload": _upload("../../Names.csv", source)}
    found = context.import_from({"action": "preview", **request})
    assert any("conflict" in line for line in found["left"])
    assert "no va" not in instance.config.replacements
    assert not move._ledger_path().exists()
    done = context.import_from({"action": "apply", "kinds": ["words", "replacements"], **request})
    assert done["added"]["words"] == 1
    assert instance.config.replacements["Atlas"] == "My existing name"
    assert instance.config.replacements["no va"] == "Nova"
    assert "folder" not in str(done)
    context.import_from({"action": "undo", "app": "file"})
    assert instance.config.replacements == {"Atlas": "My existing name"}


@pytest.mark.parametrize(
    "upload",
    [
        None,
        {},
        {"name": "words.csv", "data": "%%%%"},
        {"name": "words.exe", "data": ""},
        {"name": "words.hexwords", "data": ""},
        {"name": "words.csv", "data": "A" * 6_666_669},
    ],
)
def test_invalid_file_upload_cannot_read_a_page_supplied_path(
    home: Path, tmp_path: Path, monkeypatch, upload
) -> None:
    instance = service(tmp_path, monkeypatch)
    context = _DashboardContext.from_target(instance)
    with pytest.raises(DashboardError):
        context.import_from(
            {"action": "preview", "app": "file", "upload": upload, "folder": str(home)}
        )
    assert not move._ledger_path().exists()


def test_file_transport_is_private_and_cleaned_even_when_parser_refuses(
    home: Path, tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    original = instance.handle
    paths = []

    def tracked(request):
        if "folder" in request:
            path = Path(request["folder"])
            assert path.stat().st_mode & 0o777 == 0o600
            paths.append(path)
        return original(request)

    monkeypatch.setattr(instance, "handle", tracked)
    context = _DashboardContext.from_target(instance)
    with pytest.raises(DashboardError):
        context.import_from(
            {"action": "preview", "app": "file", "upload": _upload("Words.json", b'{"bad":')}
        )
    assert paths and not paths[0].exists() and not paths[0].parent.exists()
    with pytest.raises(DashboardError):
        context.import_from(
            {"action": "apply", "app": "aqua", "upload": _upload("Words.csv", b"A,B")}
        )


def test_dictionary_upload_accepts_a_file_larger_than_the_normal_json_body(
    home: Path, tmp_path: Path, monkeypatch
) -> None:
    from test_dashboard import _send_json

    from talkies.dashboard import start_dashboard

    instance = service(tmp_path, monkeypatch)
    # Most of this file is an empty row. This exercises the upload body cap without adding
    # thousands of terms or changing settings while the file is merely previewed.
    source = b"Term (required),Sounds like\nSyntheticName,sin thetic\n" + b" " * 70_000
    handle = start_dashboard(instance, port=0, token="test-token")
    try:
        found = _send_json(
            f"{handle.url}api/import",
            "POST",
            {"action": "preview", "app": "file", "upload": _upload("Names.csv", source)},
            headers={"X-Talkies-Token": "test-token"},
        )
        assert found["ok"] and any(k["key"] == "words" for k in found["kinds"])
        assert "SyntheticName" not in instance.config.replacements
    finally:
        handle.shutdown()
