"""Write-up templates in the window (web/app.js): Settings lists them, makes and changes the
user's own, and the write-up row offers them."""

from __future__ import annotations

from pathlib import Path

from test_web_app import run_page

SETTINGS = """
let mine = [];
const BUILT = [{ id: "general", label: "General", builtin: true, instructions: "Write up notes",
  sections: [] }];
H.routes["/api/templates"] = ({ method, body }) => {
  if (method === "GET") return { ok: true, templates: [...BUILT, ...mine] };
  if (body.action === "save" && body.name === "General")
    return { ok: false, error: "There is already a template called General",
      fields: { name: "There is already a template called General" } };
  let made = null;
  if (body.action === "save") {
    made = { id: body.id || "retro", label: body.name, builtin: false,
      instructions: body.instructions, sections: body.sections.filter(Boolean) };
    mine = [...mine.filter((t) => t.id !== made.id), made];
  } else if (body.action === "duplicate") {
    made = { id: "general-copy", label: "General copy", builtin: false,
      instructions: "Write up notes", sections: [] };
    mine = [...mine, made];
  } else if (body.action === "delete") mine = mine.filter((t) => t.id !== body.id);
  return { ok: true, templates: [...BUILT, ...mine], template: made };
};
globalThis.FormData = class { constructor(form) { this.form = form; }
  get(name) { return this.form.values[name]; } };
const submit = (values) => onSubmit({ preventDefault() {},
  target: { closest: (sel) => (sel === '[data-form="tpl"]' ? { values } : null) } });
const click = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
const page = () => nodes.page.innerHTML;
go("settings");
await H.advance(0);
"""


def test_settings_makes_a_template_and_the_write_up_row_offers_it(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETTINGS
        + """
const listed = page().includes("<h2>Write-up templates</h2>")
  && page().includes('data-action="tpl-duplicate" data-id="general"');
const builtInLocked = !page().includes('data-action="tpl-edit" data-id="general"');
await click({ action: "tpl-new" });
onInput({ target: { dataset: { input: "tpl-name" }, value: "Retro" } });
const unsaved = hasUnsavedWork();
updatePage();
const kept = page().includes('value="Retro"');
await submit({ name: "General", instructions: "x", sections: "" });
// Said once, by the field it is about (not again under the form).
const refused = { once: page().split("There is already a template called General").length - 1,
  field: page().includes('<span class="s err">There is already a template'), open: S.tpl.open };
await submit({ name: "Retro", instructions: "Brief.", sections: "Went well\\n\\nTo change" });
const sent = H.sent("/api/templates").map((r) => r.body).pop();
const shown = page().includes("Sections: Went well, To change") && page().includes(">Yours<");
const row = writeUpRow(5);
return { listed, builtInLocked, unsaved, kept, refused, sent, shown, closed: !S.tpl.open,
  offered: row.includes('<optgroup label="Your templates"><option value="retro">Retro</option>') };
""",
    )
    assert result == {
        "listed": True,
        "builtInLocked": True,
        "unsaved": True,
        "kept": True,
        "refused": {"once": 1, "field": True, "open": True},
        "sent": {
            "action": "save",
            "name": "Retro",
            "instructions": "Brief.",
            "sections": ["Went well", "", "To change"],
        },
        "shown": True,
        "closed": True,
        "offered": True,
    }


def test_duplicating_a_built_in_opens_the_copy_and_deleting_forgets_the_choice(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        SETTINGS
        + """
await click({ action: "tpl-duplicate", id: "general" });
const editing = S.tpl.editing;
const filled = page().includes('value="General copy"') && page().includes(">Save template<");
await click({ action: "tpl-cancel" });
S.template = "general-copy";
await click({ action: "tpl-delete", id: "general-copy" });
return { editing, filled, toast: nodes.toast.textContent, template: S.template,
  gone: !page().includes("General copy") };
""",
    )
    assert result == {
        "editing": "general-copy",
        "filled": True,
        "toast": "Deleted General copy",
        "template": "general",
        "gone": True,
    }


def test_a_templates_instructions_are_summed_up_without_markdown_or_a_broken_word(
    tmp_path: Path,
) -> None:
    """Found in the headless visual check: Settings showed built-ins' raw **marks**, cut
    mid-word ("**Acti")."""

    result = run_page(
        tmp_path,
        """
const general = "Write up notes for this meeting in Markdown: a two or three sentence "
  + "**Summary**; **Key points** as short bullets; **Decisions**; and **Action items** as a "
  + "checklist (- [ ] owner: task, by when) using only owners and dates that were actually said.";
return { long: templateSummary(general), short: templateSummary("Notes for **the team**.") };
""",
    )
    assert result["short"] == "Notes for the team."
    assert "**" not in result["long"] and result["long"].endswith("…")
    assert result["long"].startswith("A two or three sentence Summary; Key points")
    assert len(result["long"]) <= 141
    assert result["long"][:-1].split()[-1] in [
        "checklist",
        "(-",
        "[",
        "]",
        "owner:",
        "task,",
        "by",
        "when)",
        "using",
    ]
