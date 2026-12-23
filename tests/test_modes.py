"""Modes: which one a dictation has, what each does to the words, and what config.toml holds."""

from __future__ import annotations

import itertools
from dataclasses import replace
from pathlib import Path

import pytest

from talkies import config as config_module
from talkies import modes
from talkies.cleanup import LEVEL_SWITCHES, CleanupProfile
from talkies.config import Config, load_config, save_modes, save_setting
from talkies.modes import EVERYDAY, EXACT, POLISHED, Mode
from talkies.text import normalize_text, style_for

MINE = {
    "Client email": {"level": "polished", "apps": ["Mail"], "key": "Control+Alt+e"},
    "Chat": {"apps": ["Slack"], "kinds": ["messages"]},
    "Exact": {"kinds": ["code"]},
}


def _config(**fields) -> Config:
    config = Config()
    for name, value in fields.items():
        setattr(config, name, value)
    return config


# ---- the choosing order --------------------------------------------------------------------


def test_the_order_holds_whatever_is_set() -> None:
    """Every combination of a shortcut held, a pick, an app with or without a mode, and a
    default: the first that names a mode wins, in the order the window says."""

    all_modes = modes.of(_config(modes=MINE))
    names = ("", *all_modes, "Gone")
    apps = {None: "", "Notes": "", "Mail": "Client email", "slack": "Chat", "Discord": "Chat"}
    apps |= {"Ghostty": EXACT, "Cursor": EXACT}
    count = 0
    for held, picked, app, default in itertools.product(names, names, apps, names):
        chosen = modes.choose(all_modes, held=held, picked=picked, app=app, default=default)
        said = [("shortcut", held), ("picked", picked), ("app", apps[app]), ("default", default)]
        wanted = [(why, name) for why, name in said if name and name != "Gone"]
        assert (chosen.why, chosen.mode.name) == (wanted or [("default", EVERYDAY)])[0]
        count += 1
    assert count == len(names) ** 3 * len(apps)


def test_the_window_says_the_same_order() -> None:
    said = [modes.ORDER.index(part) for part in ("shortcut", "picked", "app in front", "default")]
    assert said == sorted(said)


def test_an_apps_own_mode_comes_before_its_kinds() -> None:
    mine = modes.of(_config(modes={"A": {"kinds": ["code"]}, "B": {"apps": ["cursor"]}}))
    assert modes.for_app("Cursor", mine).name == "B"
    assert modes.for_app("Terminal", mine).name == "A"
    assert modes.for_app("  ", mine) is None and modes.for_app(None, mine) is None


def test_apps_called_code_and_messages_are_not_the_kinds() -> None:
    mine = modes.of(_config(modes={"A": {"apps": ["Code"]}, "B": {"apps": ["Messages"]}}))
    assert modes.for_app("Code", mine).name == "A"
    assert modes.for_app("Terminal", mine) is None
    assert modes.for_app("Discord", mine) is None


@pytest.mark.parametrize("app", ["Terminal", "iTerm2", "Ghostty", "kitty", "Alacritty", "Cursor"])
def test_terminals_and_editors_are_code(app: str) -> None:
    assert modes.kind_of(app) == "code"


# ---- what each does to the words -----------------------------------------------------------

SPOKEN = [
    "Um, so the the build is green, you know, and we can ship it.",
    "Let's meet at two, actually three, on Tuesday. No, Wednesday.",
    "First, buy milk. Second, buy eggs. Third, call the plumber.",
    "The release is ready. Scratch that. The release needs one more day.",
    "I like, really like the new design, I mean the old one was fine.",
    "git status, uh, then git push",
    "delete that",
    "change Tuesday to Wednesday",
    "Send it to Priya and Kriya. Press enter.",
    "never mind",
    "here is my calendar link, pick any time",
    "the function returns None, not null",
    "yeah yeah we should, um, we should go",
    "One. Two... Three? Four!",
    "no no no, that is not what I asked for",
    "hmm, er, let me think",
    "Um, das ist, äh, ganz gut.",
    "आज meeting है, you know",
    "ls -la | grep foo && echo done",
    "uh",
]


# What Exact leaves out of them: "um" and "uh", and nothing else (cleanup.EXACT). Not the German
# "um", which is a word there.
LEFT_OUT = {
    "Um, so the the build is green, you know, and we can ship it.": (
        "So the the build is green, you know, and we can ship it."
    ),
    "git status, uh, then git push": "git status, then git push",
    "yeah yeah we should, um, we should go": "yeah yeah we should, we should go",
    "uh": "",
}


def _cleaned(text: str, profile: CleanupProfile, app: str | None = None) -> str:
    style = style_for(app, profile.styles) if profile.styles is not None else None
    return normalize_text(
        text,
        replacements=profile.replacements,
        spoken_commands=profile.spoken_commands,
        fillers=profile.remove_fillers,
        hesitations=profile.hesitations,
        language=profile.language,
        backtrack=profile.backtrack,
        lists=profile.spoken_lists,
        tics=profile.remove_verbal_tics,
        **({"style": style} if style else {}),
    )


@pytest.mark.parametrize("app", ["Terminal", "Slack", "Mail", None])
@pytest.mark.parametrize("said", SPOKEN)
def test_exact_leaves_every_word_but_um_and_uh(said: str, app: str | None) -> None:
    config = _config(
        snippets={"my calendar link": "https://cal.example/me", "never mind": "Forget it"},
        transforms={"Slack": "Make it friendly"},
        styles={**Config().styles, "messages": "lowercase", "code": "casual", "other": "formal"},
    )
    config.behavior.cleanup_level = "polished"
    config.behavior.spoken_edits = True
    profile = modes.BUILT_IN[EXACT].profile(config)
    assert _cleaned(said, profile, app) == LEFT_OUT.get(said, said)
    assert (profile.snippets, profile.transforms, profile.styles) == ({}, {}, None)
    assert not (profile.polish or profile.spoken_edits or profile.rewrite)
    assert not profile.context_awareness  # nor is the window read


def test_a_word_of_the_modes_language_is_no_hesitation() -> None:
    config = _config()  # English, as Settings has it
    said = "um momento"
    assert _cleaned(said, modes.BUILT_IN[EVERYDAY].profile(config)) == "Momento"
    for level in ("settings", "exact"):
        assert _cleaned(said, Mode("Recados", level=level, language="pt").profile(config)) == said


def test_exact_keeps_the_users_dictionary_and_their_choice_about_marks() -> None:
    config = _config(replacements={"cube control": "kubectl"})
    profile = modes.BUILT_IN[EXACT].profile(config)
    assert _cleaned("like cube control get pods", profile) == "like kubectl get pods"
    assert profile.spoken_commands and profile.spell_vocabulary
    config.behavior.spoken_commands = config.behavior.spell_vocabulary = False
    profile = modes.BUILT_IN[EXACT].profile(config)
    assert not profile.spoken_commands and not profile.spell_vocabulary


@pytest.mark.parametrize("level", ["none", "light", "standard", "polished", "custom"])
@pytest.mark.parametrize("commands", [True, False])
def test_everyday_is_settings_cleanup(level: str, commands: bool) -> None:
    config = _config(
        replacements={"cube control": "kubectl"},
        snippets={"my calendar link": "https://cal.example/me"},
        transforms={"Slack": "Make it friendly"},
    )
    for key, value in LEVEL_SWITCHES.get(level, {"backtrack": False}).items():
        setattr(config.behavior, key, value)
    config.behavior.cleanup_level = level
    config.behavior.spoken_commands = commands
    before = CleanupProfile.from_config(config, "dictation")
    assert modes.BUILT_IN[EVERYDAY].profile(config) == before
    chosen = modes.choose(modes.of(config), app="Slack", default=config.behavior.default_mode)
    assert modes.of_recording(chosen, config, "dictation") == before
    for kind in ("note", "meeting"):  # which have no mode
        assert modes.of_recording(None, config, kind) == CleanupProfile.from_config(config, kind)
    assert modes.kept(chosen) == {}  # and History says nothing of it


def test_a_copy_of_exact_can_keep_even_um() -> None:
    mine = Mode("Every sound", level="exact", switches={"hesitations": False})
    assert _cleaned("um git, uh, status", mine.profile(Config())) == "um git, uh, status"
    assert mine.parts(Config())["hesitations"] is False
    assert Mode("Mine", level="exact").parts(Config())["hesitations"] is True
    # Everyday has no such switch of its own: Settings' fillers are its choice.
    assert not modes.BUILT_IN[EVERYDAY].profile(Config()).hesitations


def test_polished_is_the_polished_level_whatever_settings_has() -> None:
    config = Config()
    for key, value in LEVEL_SWITCHES["none"].items():
        setattr(config.behavior, key, value)
    config.behavior.cleanup_level = "none"
    profile = modes.BUILT_IN[POLISHED].profile(config)
    assert profile.polish and profile.remove_fillers and profile.backtrack


def test_a_modes_own_choices_come_over_its_level() -> None:
    config = _config(snippets={"a b": "c"}, transforms={"Slack": "Make it friendly"})
    mode = Mode("Mine", "standard", {"backtrack": False, "snippets": False, "styles": False})
    profile = mode.profile(config)
    assert profile.remove_fillers and not profile.backtrack
    assert profile.snippets == {} and profile.styles is None
    assert profile.transforms == {"Slack": "Make it friendly"}  # no rewrite of its own
    rewriting = replace(mode, instruction="Make it short", level="polished").profile(config)
    assert rewriting.rewrite == ("Mine", "Make it short")
    assert rewriting.transforms == {} and not rewriting.polish  # one rewrite at most
    parts = mode.parts(config)
    assert parts["remove_fillers"] and not parts["backtrack"] and not parts["styles"]


# ---- config.toml -----------------------------------------------------------------------------

OLD_CONFIGS = {
    "first releases": """\
[audio]
sample_rate = 16000

[behavior]
paste = true
remove_fillers = false

[replacements]
"jason" = "JSON"
""",
    "with styles, rewrites and transforms": """\
[behavior]
cleanup_level = "polished"
edit_provider = "local"
spoken_edits = true

[styles]
messages = "lowercase"
email = "formal"
code = "as-said"
other = "as-said"
"Notion" = "casual"

# Written by hand: what my team likes
[transforms]
"Slack" = "Turn this into a short, friendly message"
"Mail" = "Write this as a short email"

[named_transforms]
"Fix grammar" = "Fix the grammar and nothing else"

[transform_keys]
"Fix grammar" = "Control+Alt+g"

[snippets]
"my calendar link" = "https://cal.example/me"
""",
    "custom switches": """\
[behavior]
cleanup_level = "custom"
backtrack = false
context_awareness = false

[transforms]
"slack" = "Keep it short"
""",
    "empty": "",
}


@pytest.mark.parametrize("name", OLD_CONFIGS)
def test_an_old_config_loads_and_cleans_as_before(tmp_path: Path, name: str) -> None:
    path = tmp_path / "config.toml"
    path.write_text(OLD_CONFIGS[name])
    config = load_config(path)
    assert config.modes == {} and config.behavior.default_mode == EVERYDAY
    assert path.read_text() == OLD_CONFIGS[name]  # loading writes nothing
    before = CleanupProfile.from_config(config, "dictation")
    for app in ("Slack", "Mail", "Terminal", "Cursor", "Notion", None):
        chosen = modes.choose(modes.of(config), app=app, default=config.behavior.default_mode)
        assert chosen.mode.name == EVERYDAY, app  # Exact is offered, never switched on
        assert chosen.mode.profile(config) == before


@pytest.mark.parametrize("name", OLD_CONFIGS)
def test_adding_a_mode_keeps_the_rest_of_the_file(tmp_path: Path, name: str) -> None:
    path = tmp_path / "config.toml"
    path.write_text(OLD_CONFIGS[name])
    old = load_config(path)
    tables, _ = modes.changed(old.modes, "Client email", {"level": "polished"}, adding=True)
    save_modes(tables, path)
    new = load_config(path)
    assert new.modes == {"Client email": {"level": "polished"}}
    for table in ("replacements", "snippets", "styles", "transforms", "named_transforms"):
        assert getattr(new, table) == getattr(old, table), table
    assert new.transform_keys == old.transform_keys and new.behavior == old.behavior
    for line in OLD_CONFIGS[name].splitlines():
        assert line in path.read_text().splitlines()


def test_a_new_install_has_everyday_everywhere(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(config_module.DEFAULT_CONFIG)
    config = load_config(path)
    assert config.modes == {} and config.behavior.default_mode == EVERYDAY
    for app in ("Terminal", "Cursor", "Mail", "Slack", None):
        chosen = modes.choose(modes.of(config), app=app, default=EVERYDAY)
        assert (chosen.mode.name, chosen.why) == (EVERYDAY, "default")


def test_exact_in_terminals_and_back(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(config_module.DEFAULT_CONFIG)
    tables, _ = modes.changed({}, EXACT, {"kinds": ["code"]})
    save_modes(tables, path)
    assert modes.for_app("Terminal", modes.of(load_config(path))).name == EXACT
    tables, _ = modes.changed(tables, EXACT, {"kinds": []})
    assert tables == {}  # as it came, with nothing left to say
    save_modes(tables, path)
    assert path.read_text() == config_module.DEFAULT_CONFIG


def test_modes_round_trip_and_keep_what_a_newer_talkies_added(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        '[modes]\n"Mine" = { level = "light", from_later = 3 }\n\n'
        '[modes."By hand"]\nlevel = "exact"\napps = ["Zed"]\n\n'
        '# about my snippets\n[snippets]\n"a b" = "c"\n'
    )
    config = load_config(path)
    assert modes.of(config)["By hand"].apps == ("Zed",)
    fields = {"instruction": 'Say "hi"\nand \\ go', "apps": ["Mail", "mail"], "backtrack": False}
    tables, mode = modes.changed(config.modes, "Mine", fields)
    assert mode.instruction == 'Say "hi"\nand \\ go' and mode.apps == ("Mail",)
    save_modes(tables, path)
    again = load_config(path)
    assert modes.of(again)["Mine"] == mode and again.modes["Mine"]["from_later"] == 3
    assert modes.of(again)["By hand"].level == "exact"
    assert again.snippets == {"a b": "c"} and "# about my snippets\n[snippets]" in path.read_text()
    save_setting("behavior", "default_mode", "Mine", path)
    assert load_config(path).behavior.default_mode == "Mine"


# An invented prompt of the kind people bring from other apps: headings, lists, quotes.
PROMPT = """You write "status updates" for a team.

[Tone]
Plain, no greeting.
# Rules
  1. Keep every name.
  2. Never use ''' or C:\\temp

[styles]
"Slack" = "shouting\""""


def test_a_long_instruction_keeps_its_lines(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    long = PROMPT + "\n" + "नियम: छोटा लिखें, naïve café, 10 €. " * 80
    typed = long.replace("\n", "\r\n").replace("greeting.", "greeting.   ") + "\x00\x7f\n\n"
    tables, mode = modes.changed({}, "Updates", {"instruction": typed}, adding=True)
    assert mode.instruction == long.strip() and 2_500 < len(long) < modes.MAX_INSTRUCTION_CHARS
    path.write_text('# mine\n[styles]\n"Slack" = "lowercase"\n')
    for _ in range(2):  # and again over what was just written
        save_modes(tables, path)
        config = load_config(path)
        assert modes.of(config)["Updates"] == mode and config.styles["Slack"] == "lowercase"
    assert not modes.trouble("Updates", tables["Updates"])
    assert path.read_text().count("\n[") == 2  # its headings are no tables


def test_a_prompt_written_by_hand_over_several_lines_survives_other_changes(tmp_path: Path) -> None:
    """A line of it such as "[Tone]" or "[styles]" is not where the next table begins."""

    path = tmp_path / "config.toml"
    path.write_text(
        '# it\'s mine, """ and all\n[modes]\n"Exact" = { kinds = [\'code\'] }\n'
        '"One" = { level = "light", instruction = """\nBe brief.\n[styles]\n# no comment\n""" }\n\n'
        "[modes.Two]\ninstruction = '''\n[Tone]\n[modes]\nPlain \\ words.\n'''\n\n"
        '# how it reads\n[styles]\n"Slack" = "lowercase"\n'
    )
    before = load_config(path)
    tables, _ = modes.changed(before.modes, "Exact", {"kinds": []})
    save_modes(tables, path)
    after = load_config(path)
    assert after.modes == {k: v for k, v in before.modes.items() if k != "Exact"}
    assert modes.of(after)["One"].instruction == "Be brief.\n[styles]\n# no comment"
    assert modes.of(after)["Two"].instruction == "[Tone]\n[modes]\nPlain \\ words."
    assert after.styles == before.styles and after.styles["Slack"] == "lowercase"
    assert "# how it reads\n[styles]" in path.read_text()


def test_an_instruction_over_the_limit_is_never_cut(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    long = "Keep every name. " * 300
    path.write_text(f'[modes]\n"Long" = {{ level = "light", instruction = "{long}" }}\n')
    config = load_config(path)
    assert modes.of(config)["Long"].instruction == long.strip()
    said = modes.trouble("Long", config.modes["Long"])
    assert "5,099 characters and the most is 4,000" in said and "aren’t rewritten" in said
    # Another change to the mode leaves it whole in the file.
    tables, _ = modes.changed(config.modes, "Long", {"level": "standard"})
    save_modes(tables, path)
    assert modes.of(load_config(path))["Long"].instruction == long.strip()
    assert "no cleanup level called loud" in modes.trouble("A", {"level": "loud"})
    assert modes.trouble("Exact", {"kinds": [], "level": "loud"}) == ""


def test_nonsense_in_the_file_never_stops_a_dictation(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        '[behavior]\ndefault_mode = 7\n[modes]\n"A" = { level = "loud", apps = "Mail", kinds = [1],'
        ' backtrack = "no", language = "zz", instruction = 5 }\n"B" = "exact"\n'
        '"exact" = { level = "polished", kinds = ["code"] }\n'
    )
    config = load_config(path)
    everything = modes.of(config)
    assert set(everything) == {EVERYDAY, EXACT, POLISHED, "A"}
    assert everything["A"] == Mode("A", instruction="5")
    assert everything[EXACT].level == "exact"  # a built-in one's cleanup isn't the file's to say
    assert modes.choose(everything, app="Terminal", default="7").mode.name == EXACT


# ---- the user's changes ------------------------------------------------------------------------


def test_an_app_has_one_mode() -> None:
    tables, _ = modes.changed(
        MINE, "New", {"apps": ["MAIL", "Zed"], "kinds": ["code"]}, adding=True
    )
    assert tables["Client email"]["apps"] == [] and tables["Exact"]["kinds"] == []
    assert tables["Chat"] == MINE["Chat"]
    assert MINE["Client email"]["apps"] == ["Mail"]  # what was given is left as it was


def test_renaming_keeps_a_modes_place_and_settings() -> None:
    tables, mode = modes.changed(MINE, "Clients", {}, previous="client email")
    assert list(tables) == ["Clients", "Chat", "Exact"] and mode.name == "Clients"
    assert tables["Clients"] == MINE["Client email"]


def test_another_level_starts_from_its_own_switches() -> None:
    saved = {"Mine": {"level": "light", "backtrack": True}}
    tables, _ = modes.changed(saved, "Mine", {"level": "standard"})
    assert tables == {"Mine": {"level": "standard"}}
    tables, _ = modes.changed(saved, "Mine", {"backtrack": None})
    assert tables == {"Mine": {"level": "light"}}


@pytest.mark.parametrize(
    ("name", "fields", "how", "error"),
    [
        ("", {}, {"adding": True}, "1–40 characters"),
        ("x" * 41, {}, {"adding": True}, "1–40 characters"),
        ("chat", {}, {"adding": True}, "already a mode called chat"),
        ("exact", {}, {"adding": True}, "already a mode called exact"),
        ("Chat", {}, {"previous": "Client email"}, "already a mode called Chat"),
        ("Gone", {}, {}, "No mode called Gone"),
        ("Gone", None, {}, "No mode called Gone"),
        ("Exact", None, {}, "not removed"),
        ("Precise", {}, {"previous": "Exact"}, "keeps its name"),
        ("Exact", {"level": "light"}, {}, "copy it"),
        ("Chat", {"level": "loud"}, {}, "one of settings"),
        ("Chat", {"backtrack": "yes"}, {}, "true or false"),
        ("Chat", {"instruction": "x" * 4001}, {}, "at most 4,000 characters, and this is 4,001"),
        ("Chat", {"language": "zz"}, {}, "Not a language"),
        ("Chat", {"apps": "Mail"}, {}, "list of names"),
        ("Chat", {"kinds": ["games"]}, {}, "messages, email, code"),
        ("Chat", {"volume": 11}, {}, "no setting called volume"),
    ],
)
def test_a_change_that_cannot_be_says_why(name, fields, how, error) -> None:
    with pytest.raises(ValueError, match=error):
        modes.changed(MINE, name, fields, **how)


def test_modes_stay_in_the_order_they_were_made(tmp_path) -> None:
    """The window lists them as they come: one made last mustn't move at the next start."""

    path = tmp_path / "config.toml"
    made: dict = {}
    for name in ("Release notes", "Émile", "Client email"):
        made, _mode = modes.changed(made, name, {"level": "light"}, adding=True)
        save_modes(made, path)
    assert list(load_config(path).modes) == ["Release notes", "Émile", "Client email"]
    renamed, _mode = modes.changed(load_config(path).modes, "Email", {}, previous="Émile")
    save_modes(renamed, path)
    assert list(load_config(path).modes) == ["Release notes", "Email", "Client email"]
