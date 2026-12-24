"""Nobody can answer: one line, and a sheet that leads back to the question (js/answerers.js)."""

from __future__ import annotations

import json
from pathlib import Path

from test_web_app import run_page

SHEET = """
let model = null;
let settings = { replacements: [], snippets: [], notes_provider: "local",
  options: { notes_model_url: "" } };
H.routes["/api/settings"] = () => ({ ok: true, settings });
H.routes["/api/notes-model"] = () => ({ ok: true, model, templates: [] });
H.routes["/api/options"] = ({ body }) => {
  if (body.key === "notes_provider") {
    model = { model: "m", server: "s", cloud: body.value !== "local" };
    settings = { ...settings, notes_provider: body.value };
  }
  return { ok: true, settings };
};
const rows = {
  ollama: { id: "ollama", name: "Ollama", leaves: false, state: "stopped", do: "open" },
  claude: { id: "claude-cli", name: "Claude Code", leaves: true, to: "Anthropic",
    state: "ready", do: "use" },
  codex: { id: "codex-cli", name: "Codex", leaves: true, to: "OpenAI",
    state: "absent", do: "get", link: "https://example.com/codex" },
};
H.routes["/api/answerers"] = ({ method }) =>
  (method === "GET" ? { ok: true, found: Object.values(rows) } : { ok: true, say: "" });
answererSheet.showModal = () => { answererSheet.open = true; };
answererSheet.close = () => { answererSheet.open = false; };
await loadSettings();
await loadNotesModel({ fresh: true });
"""


def test_the_sheet_says_what_stays_and_what_is_sent_and_to_whom(tmp_path: Path) -> None:
    html = run_page(
        tmp_path, SHEET + 'await answererAction("answerers-open"); return answererSheet.innerHTML;'
    )
    stays, sends = html.split("Sends the lines a question is about")
    assert "Your words stay on this Mac" in stays and "Ollama" in stays
    assert "Installed, not running" in stays and 'data-do="open" data-id="ollama"' in stays
    assert "Sends them to Anthropic" in sends and 'data-do="use" data-id="claude-cli"' in sends
    assert 'data-do="get" data-id="codex-cli"' in sends and "href" not in sends


def test_choosing_one_comes_back_to_the_question_still_typed(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHEET
        + """
go("meetings");
await H.advance(0);
const field = new H.El("input");
field.dataset.input = "ask-meetings";
const found = nodes.page.querySelector.bind(nodes.page);
nodes.page.querySelector = (sel) => (sel.includes("ask-meetings") ? field : found(sel));
S.askMtg.question = "When do we ship?";
const before = nobodyAnswers();
await answererAction("answerers-open");
await answererDo("use", "claude-cli");
return { typed: field.value, focused: document.activeElement === field, before,
  after: nobodyAnswers(), open: answererSheet.open, question: S.askMtg.question,
  set: H.sent("/api/options").map((r) => [r.body.key, r.body.value]) };
""",
    )
    assert result["before"] and not result["after"] and not result["open"]
    assert result["question"] == result["typed"] == "When do we ship?" and result["focused"]
    assert result["set"] == [["notes_provider", "claude-cli"]]


def test_one_that_does_not_answer_says_so_and_nothing_closes(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHEET
        + """
H.routes["/api/options"] = () => ({ ok: true, settings }); // chosen, and still nobody
await answererAction("answerers-open");
await answererDo("use", "claude-cli");
return { open: answererSheet.open, html: answererSheet.innerHTML };
""",
    )
    assert result["open"] and "Claude Code didn’t answer" in result["html"]


def test_opening_a_program_waits_for_it_to_run(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHEET
        + """
await answererAction("answerers-open");
await answererDo("open", "ollama");
const starting = answererSheet.innerHTML;
Object.assign(rows.ollama, { state: "ready", do: "use", model: "llama3.2",
  url: "http://127.0.0.1:11434/v1" });
await H.advance(3100);
closeAnswerers();
return { starting, ready: answererSheet.innerHTML,
  sent: H.sent("/api/answerers").map((r) => r.body) };
""",
    )
    assert "Starting…" in result["starting"]
    assert "Running, with llama3.2" in result["ready"]
    assert result["sent"] == [{"id": "ollama"}]


def test_the_ask_button_is_lit_only_when_it_can_work(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHEET
        + """
go("meetings");
await H.advance(0);
const button = () => region("ask-go").innerHTML;
S.askMtg.question = "";
askReady();
const empty = button();
S.askMtg.question = "When?";
askReady();
return { empty, typed: button(), line: needModel() };
""",
    )
    assert "disabled" in result["empty"] and "pri" not in result["empty"]
    assert "disabled" not in result["typed"] and "pri" in result["typed"]
    assert json.dumps(result["line"]).count("Set it up") == 1
