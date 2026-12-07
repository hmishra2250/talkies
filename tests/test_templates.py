"""Write-up templates of the user's own: made, changed, duplicated and deleted; refused when
they don't make sense; and offered wherever a template is chosen (CLI, MCP, the service)."""

from __future__ import annotations

import json
import stat
from pathlib import Path

import pytest

from talkies import cli, mcp, templates
from talkies.templates import TemplateError
from talkies.writeup import GROUNDING, TEMPLATES, instructions


def test_built_in_templates_come_first_and_cannot_be_changed() -> None:
    listed = templates.all_templates()
    assert [t.id for t in listed] == list(TEMPLATES)
    assert all(t.builtin for t in listed)
    with pytest.raises(TemplateError, match="can't be changed"):
        templates.save(template_id="general", name="Mine", instructions="x")
    with pytest.raises(TemplateError, match="can't be deleted"):
        templates.delete("standup")


def test_a_template_is_made_changed_and_deleted(tmp_path: Path) -> None:
    made = templates.save(
        name="  Sales   discovery ",
        instructions="Note the budget, timeline and who decides.",
        sections=["Summary", "## Budget and timeline", "", "summary", "Next steps"],
    )
    assert made.id == "sales-discovery"
    assert made.name == "Sales discovery"
    # Blank lines, Markdown marks and repeats are dropped; the order is kept.
    assert made.sections == ("Summary", "Budget and timeline", "Next steps")
    assert templates.find("sales-discovery") == made
    assert templates.find("SALES DISCOVERY") == made  # by name, any case

    file = templates.templates_path()
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    assert json.loads(file.read_text())["templates"][0]["name"] == "Sales discovery"

    changed = templates.save(
        template_id=made.id, name="Discovery call", instructions="Shorter.", sections=""
    )
    assert changed.id == made.id  # renaming keeps the id a write-up was made with
    assert templates.find(made.id).name == "Discovery call"
    assert templates.find(made.id).sections == ()

    templates.delete(made.id)
    assert templates.find(made.id) is None
    with pytest.raises(TemplateError, match="no longer exists"):
        templates.delete(made.id)


def test_duplicating_a_built_in_makes_one_of_your_own() -> None:
    copy = templates.duplicate("one_on_one")
    assert copy.name == "1:1 copy" and not copy.builtin
    assert copy.instructions == TEMPLATES["one_on_one"][1]
    again = templates.duplicate("one_on_one")
    assert again.name == "1:1 copy 2" and again.id != copy.id
    # A copy of a copy keeps its sections.
    templates.save(template_id=copy.id, name=copy.name, instructions="x", sections=["A", "B"])
    assert templates.duplicate(copy.id).sections == ("A", "B")


@pytest.mark.parametrize(
    ("fields", "complaint", "field"),
    [
        ({"name": "", "instructions": "x"}, "Give the template a name", "name"),
        ({"name": "x" * 61, "instructions": "x"}, "at most 60", "name"),
        ({"name": "General", "instructions": "x"}, "already a template called General", "name"),
        ({"name": "Empty", "instructions": "  "}, "Say what the notes", "instructions"),
        ({"name": "Long", "instructions": "x" * 4001}, "at most 4,000", "instructions"),
        (
            {"name": "Many", "instructions": "x", "sections": [f"S{i}" for i in range(16)]},
            "at most 15 sections",
            "sections",
        ),
        ({"name": "Wide", "instructions": "x", "sections": ["y" * 81]}, "at most 80", "sections"),
        ({"name": "Odd", "instructions": "x", "sections": 3}, "Sections are a list", "sections"),
    ],
)
def test_templates_that_dont_make_sense_are_refused(fields, complaint, field) -> None:
    with pytest.raises(TemplateError, match=complaint) as caught:
        templates.save(**fields)
    assert field in caught.value.fields
    assert templates.custom() == []  # nothing half-saved


def test_names_are_unique_among_your_own_too() -> None:
    templates.save(name="Retro", instructions="x")
    with pytest.raises(TemplateError, match="already a template called Retro"):
        templates.save(name="retro", instructions="y")
    # Saving one under its own name again is not a clash.
    templates.save(template_id="retro", name="Retro", instructions="z")


def test_sections_alone_are_enough_and_the_prompt_lists_them_in_order() -> None:
    made = templates.save(name="Board", instructions="", sections="Results\nRisks\nAsks")
    prompt = instructions(made.id)
    assert prompt.startswith(templates.PLAIN_REQUEST)
    assert "**Results**; **Risks**; **Asks**" in prompt
    assert prompt.endswith(GROUNDING)  # every write-up keeps to what was said
    assert instructions("Board") == prompt  # by name too
    with pytest.raises(ValueError, match="Unknown template: nope"):
        instructions("nope")


def test_a_damaged_file_drops_only_what_is_wrong() -> None:
    path = templates.templates_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json")
    assert templates.custom() == []
    path.write_text(
        json.dumps(
            {
                "templates": [
                    {"id": "good", "name": "Good", "instructions": "x"},
                    {"id": "general", "name": "Takes a built-in id", "instructions": "x"},
                    {"id": "noname", "name": "", "instructions": "x"},
                    "junk",
                ]
            }
        )
    )
    assert [t.id for t in templates.custom()] == ["good"]


def test_the_cli_manages_templates_and_writes_up_with_one(monkeypatch, capsys) -> None:
    assert (
        cli.main(
            [
                "templates",
                "add",
                "--name",
                "Retro",
                "--section",
                "Went well",
                "--section",
                "To change",
            ]
        )
        == 0
    )
    assert "Added Retro (retro)" in capsys.readouterr().out
    assert cli.main(["templates", "edit", "Retro", "--instructions", "Be brief."]) == 0
    assert templates.find("retro").instructions == "Be brief."
    assert templates.find("retro").sections == ("Went well", "To change")
    cli.main(["templates"])
    listed = capsys.readouterr().out
    assert "general" in listed and "Retro (yours, 2 sections)" in listed
    assert cli.main(["templates", "show", "retro"]) == 0
    assert "**Went well**; **To change**" in capsys.readouterr().out
    assert cli.main(["templates", "delete", "general"]) == 1
    assert "can't be deleted" in capsys.readouterr().err

    sent: list[dict] = []
    monkeypatch.setattr(
        cli,
        "send_request",
        lambda request, **_: sent.append(request) or {"ok": False, "error": "stop here"},
    )
    cli.main(["write-up", "--template", "RETRO"])
    assert sent[-1]["template"] == "retro"  # by name, sent as the id
    assert cli.main(["write-up", "--template", "nope"]) == 2
    assert "no template called 'nope'" in capsys.readouterr().err
    assert len(sent) == 1


def test_mcp_offers_your_templates_for_the_write_up_prompt() -> None:
    templates.save(name="Retro", instructions="Be brief.")
    asked: list[dict] = []
    server = mcp.Server(request=lambda r: asked.append(r) or {"ok": True, "text": "ctx"})
    listed = server.dispatch("prompts/list", {})["prompts"]
    write_up = next(p for p in listed if p["name"] == "write_up")
    assert "retro (Retro)" in write_up["arguments"][0]["description"]
    server.dispatch("prompts/get", {"name": "write_up", "arguments": {"template": "Retro"}})
    assert asked[-1] == {"command": "meeting_context", "template": "retro"}
    with pytest.raises(mcp.JsonRpcError, match="template must be one of general"):
        server.dispatch("prompts/get", {"name": "write_up", "arguments": {"template": "x"}})


def test_a_long_name_can_still_be_duplicated() -> None:
    long = templates.save(name="N" * templates.MAX_NAME, instructions="Short notes.")
    first = templates.duplicate(long.id)
    second = templates.duplicate(long.id)
    names = {long.name, first.name, second.name}
    assert len(names) == 3 and all(len(name) <= templates.MAX_NAME for name in names)
    assert first.name.endswith(" copy") and second.name.endswith(" copy 2")


def test_a_templates_file_that_cant_be_read_is_not_written_over() -> None:
    templates.save(name="Sales call", instructions="Notes for the account team.")
    path = templates.templates_path()
    damaged = path.read_text().replace('"templates": [', '"templates": [7, ')
    path.write_text(damaged)
    assert [t.name for t in templates.custom()] == ["Sales call"]  # write-ups still work
    with pytest.raises(templates.TemplateError, match="can't read templates.json"):
        templates.save(name="Retro", instructions="What went well.")
    assert path.read_text() == damaged
