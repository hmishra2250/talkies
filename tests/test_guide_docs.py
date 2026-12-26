"""What the README and the guide tell people stays true to the code: the links, the commands, the
settings and where they are, and the room it takes (test_assistant_docs.py has the pages for
assistants)."""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
from pathlib import Path

import pytest

from talkies import cli, speech_model
from talkies.config import Config, load_config

ROOT = Path(__file__).resolve().parent.parent
PAGES = ["README.md", "docs/guide.md"]
SECTIONS = ("audio", "transcription", "behavior", "window")
JS = ROOT / "src/talkies/web/js"


def read(page: str) -> str:
    return (ROOT / page).read_text(encoding="utf-8")


def _prose(text: str) -> str:
    return " ".join(re.sub(r"```.*?```", "", text, flags=re.S).split())


def _anchors(path: Path) -> set[str]:
    """The anchors GitHub gives a page's headings."""

    headings = re.findall(r"^#+ (.+)$", path.read_text(encoding="utf-8"), re.MULTILINE)
    words = [re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading).lower() for heading in headings]
    return {re.sub(r"[^\w\- ]", "", heading).replace(" ", "-") for heading in words}


@pytest.mark.parametrize("page", PAGES)
def test_links_and_pictures_lead_somewhere(page: str) -> None:
    text = read(page)
    links = re.findall(r"\]\(([^)\s]+)\)", text)
    links += re.findall(r'(?:src|srcset|href)="([^"\s]+)"', text)
    assert links
    for link in links:
        target, _, anchor = link.partition("#")
        if "://" in target:
            continue
        path = (ROOT / page).parent / target if target else ROOT / page
        assert path.exists(), link
        assert not anchor or anchor in _anchors(path), link


def _unknown(command: str) -> str:
    """The first word of a ``talkies …`` line that Talkies doesn't know; "" when it knows all."""

    parser = cli.build_parser()
    for word in command.split()[1:]:
        choices = next(
            (a.choices for a in parser._actions if isinstance(a, argparse._SubParsersAction)), {}
        )
        if word in {"|", "&&", ">", "#", "\\"}:
            break
        if word.startswith("--"):
            if word.partition("=")[0] not in parser._option_string_actions:
                return word
        elif word in choices:
            parser = choices[word]
        elif choices and re.fullmatch(r"[a-z][a-z-]*", word):
            return word
    return ""


@pytest.mark.parametrize("page", PAGES)
def test_the_commands_exist(page: str) -> None:
    text = read(page)
    lines = [
        line.strip()
        for block in re.findall(r"```\w*\n(.*?)```", text, re.S)
        for line in block.splitlines()
    ]
    lines += re.findall(r"`([^`]+)`", _prose(text))
    commands = [line for line in lines if re.match(r"talkies [a-z-]", line)]
    assert len(commands) > 20
    assert {command: wrong for command in commands if (wrong := _unknown(command))} == {}
    assert _unknown("talkies historie") == "historie"
    assert _unknown("talkies update --chekc") == "--chekc"


@pytest.mark.parametrize("page", PAGES)
def test_the_settings_exist(page: str) -> None:
    config = Config()
    named = re.findall(rf"`({'|'.join(SECTIONS)})\.(\w+)", _prose(read(page)))
    assert named
    for section, key in named:
        assert hasattr(getattr(config, section), key), f"{section}.{key}"


def test_the_defaults_are_those_in_the_table() -> None:
    config, seen = Config(), 0
    for names, values in re.findall(
        rf"^\| (`(?:{'|'.join(SECTIONS)})\.\w+`[^|]*) \| ([^|]+) \|", read("docs/guide.md"), re.M
    ):
        keys, defaults = re.findall(r"`(\w+)\.(\w+)`", names), re.findall(r"`([^`]*)`", values)
        if ("behavior", "hold_key") in keys:
            assert defaults == ['"Control_R"', '"Fn"']  # Linux, macOS
            assert config.behavior.hold_key == ("Fn" if sys.platform == "darwin" else "Control_R")
            continue
        if len(defaults) == 1:  # the same for each
            defaults *= len(keys)
        for (section, key), default in zip(keys, defaults, strict=True):
            said = tomllib.loads(f"it = {default}")["it"]
            assert getattr(getattr(config, section), key) == said, f"{section}.{key}"
            seen += 1
    assert seen > 80


def test_what_to_write_in_the_settings_file_is_understood(tmp_path: Path) -> None:
    blocks = re.findall(r"```toml\n(.*?)```", read("docs/guide.md"), re.S)
    assert blocks
    for number, block in enumerate(blocks):
        path = tmp_path / f"{number}.toml"
        path.write_text(block, encoding="utf-8")
        config = load_config(path)
        for table, said in tomllib.loads(block).items():
            assert set(said) <= set(getattr(config, table)), table


@pytest.mark.parametrize("page", PAGES)
def test_settings_are_where_the_page_says(page: str) -> None:
    """**Settings → Keys → Talk with a mouse button**: a pane there is, and a name in it."""

    panes = re.search(r"const PANES = \[(.*?)\n\];", (JS / "settings.js").read_text("utf-8"), re.S)
    assert panes
    names = re.findall(r'\["\w+", "([^"]+)"', panes[1])
    window = " ".join(path.read_text("utf-8") for path in sorted(JS.glob("*.js")))
    window = window.replace("'", "’")
    text = _prose(read(page)).replace("'", "’").replace("*", "").replace("System Settings", "")
    paths = re.findall(r"Settings((?: [→›] [\"“]?[A-Z][^→›.,;:()`\"”]*)+)", text)
    assert len(paths) > 5
    for path in paths:
        # A name can go on into its sentence: "Settings › Speech › Microphone lists the …".
        named = re.sub(r" (?:lists|compares|sets|shows|says|changes|has|with|in|or) .*", "", path)
        pane, *rows = [part.strip(' "“') for part in re.split("[→›]", named)[1:]]
        assert pane in names, path
        for row in rows:
            assert row in window, path


def test_the_room_the_models_take_on_a_mac() -> None:
    models = ("mlx-community/parakeet-tdt-0.6b-v3", "Systran/faster-whisper-small.en")
    size = sum(speech_model.SIZES[name] for name in models) + cli.VOICES_BYTES
    room = f"{size / 1e9:.1f} GB of disk for the"
    assert room in _prose(read("README.md")) and room in _prose(read("docs/guide.md"))
    assert f"about {size / 1e9:.1f} GB on Apple Silicon" in _prose(read("docs/for-assistants.md"))
