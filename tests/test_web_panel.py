"""The panel over any app, its page (web/js/panel.js, ?panel=1), run in node (see
test_web_app.py). macos_panel.py shows it, and hears what it asks for."""

from pathlib import Path

from test_web_app import run_page

HANDS = """
const asked = []; // of the window it is in
const key = (name, extra = {}) => {
  const event = {
    key: name, code: "", metaKey: false, ctrlKey: false, shiftKey: false, altKey: false,
    prevented: false, preventDefault() { event.prevented = true; }, stopPropagation() {}, ...extra,
  };
  panelHost.listeners.keydown.forEach((heard) => heard(event));
  return event.prevented;
};
const mod = (name) => key(name, { metaKey: true });
const typed = (text) => {
  panelField().value = text;
  panelField().setSelectionRange(text.length, text.length);
  panelHost.listeners.input.forEach((heard) => heard({}));
};
const names = () => PANEL.rows().map((row) => row.name.html ?? row.name);
const sheet = () => (panelPart("sheet").hidden ? "" : panelPart("sheet").innerHTML);
const strip = () => (panelPart("strip").hidden ? "" : panelPart("strip").innerHTML);
const bare = (html) => html.replace(/<kbd.*?<\\/kbd>/g, "|").replace(/<[^>]+>/g, "");
const foot = () => bare(panelPart("foot").innerHTML);
const said = (id, extra = {}) => ({
  id, mode: "dictation", title: "", app_name: "Slack", created_at: "2026-12-20T10:00:00+05:30",
  begins: `words ${id}`, ...extra,
});
const secret = said(3, { private: true, begins: "" });
let view = { ok: true, service: { state: "idle", panel_key: "k" }, into: "Slack", refused: "",
  items: [said(1), said(2), secret], next: null };
const show = async (more = {}) => {
  view = { ...view, ...more };
  await loadPanel();
};
const words = { 1: "words 1 and the rest", 2: "words 2 to the end", 3: "The offer is ninety" };
for (const id of [1, 2, 3]) {
  H.routes[`/api/transcripts/${id}`] = () => ({ ok: true, item: { ...said(id), text: words[id],
    raw_text: id === 2 ? "words too to the end" : words[id], words: 5,
    metadata: id === 3 ? { private: true } : {} } });
}
H.routes["/api/panel"] = () => view;
H.routes["/api/panel/find"] = () => ({ ok: true, titled: [], said: [], total: 0 });
H.routes["/api/panel/paste"] = ({ body }) =>
  ({ ok: true, [body.copy ? "copied" : "pasted"]: true });
const talkiesPanel = { postMessage: (message) => asked.push(message) };
const inWindow = () => { window.webkit = { messageHandlers: { talkiesPanel } }; };
const posts = () =>
  H.requests.filter((one) => one.method === "POST").map((one) => [one.path, one.body]);
await show();
"""


def panel(tmp_path: Path, scenario: str) -> object:
    return run_page(tmp_path, HANDS + scenario, search="?shell=mac&panel=1", hash="#t=" + "k" * 40)


def test_it_opens_on_what_was_said_last(tmp_path: Path) -> None:
    result = panel(
        tmp_path,
        """
return { names: names(), foot: foot(), strip: strip(),
  page: H.requests.some((r) => r.path === "/api/history"),
  keys: PANEL.rows().map((row) => row.keys.replace(/<[^>]+>/g, "")) };
""",
    )
    assert result["names"] == ["words 1", "words 2", "Private dictation"]
    assert result["keys"] == ["⌘1", "⌘2", "⌘3"]
    assert result["foot"] == "Paste into Slack|Copy|As heard|Show|Open|"
    assert result["strip"] == ""
    assert result["page"] is False  # the window's own pages aren't loaded for it


SNIPPETS = """
let gets = 0;
H.routes["/api/panel/snippets"] = () => {
  gets++;
  return { ok: true, triggers: ["my greeting", "sign off"] };
};
H.routes["/api/panel/snippets/copy"] = () => ({ ok: true, copied: true });
inWindow();
"""


def test_snippets_are_loaded_only_after_the_explicit_command_and_only_copy(tmp_path: Path):
    result = panel(
        tmp_path,
        SNIPPETS
        + """
const initial = { gets, names: names() };
typed("snippet");
await H.advance(200);
const command = names();
key("Enter");
await H.advance(0);
const choices = names();
const label = foot();
mod("1");
typed("sign");
await H.advance(0);
key("Enter");
await H.advance(800);
return { initial, command, choices, label, gets, posts: posts(), asked,
  settings: H.requests.some(r => r.path === "/api/settings") };
""",
    )
    assert result["initial"]["gets"] == 0
    assert result["command"] == ["Copy a snippet…"]
    assert result["choices"] == ["my greeting", "sign off"]
    assert result["label"] == "Copy|Back|"
    assert result["gets"] == 1 and result["settings"] is False
    assert result["posts"] == [["/api/panel/snippets/copy", {"trigger": "sign off"}]]
    assert result["asked"] == [{"panel": "close"}]


def test_snippet_escape_returns_to_recent_dictations_and_clears_on_close(tmp_path: Path):
    result = panel(
        tmp_path,
        SNIPPETS
        + """
await panelSnippets();
key("Escape");
const back = { names: names(), step: P.snippetStep, phrases: P.snippets, asked: [...asked] };
await panelSnippets();
panelClosed();
return { back, names: names(), phrases: P.snippets, step: P.snippetStep };
""",
    )
    assert result["back"]["names"] == ["words 1", "words 2", "Private dictation"]
    assert result["back"]["step"] is False
    assert result["back"]["phrases"] == [] and result["back"]["asked"] == []
    assert result["phrases"] == [] and result["step"] is False


def test_snippet_copy_errors_stay_visible_and_do_not_close_the_panel(tmp_path: Path):
    result = panel(
        tmp_path,
        SNIPPETS
        + """
H.routes["/api/panel/snippets/copy"] = () => ({ ok: false, error: "Snippet was removed" });
await panelSnippets();
key("Enter");
await H.advance(1000);
return { foot: foot(), asked, step: P.snippetStep, busy: P.copyingSnippet };
""",
    )
    assert result == {"foot": "Snippet was removed", "asked": [], "step": True, "busy": False}


def test_late_snippet_list_does_not_reopen_a_closed_panel(tmp_path: Path):
    result = panel(
        tmp_path,
        SNIPPETS
        + """
let resolve;
H.routes["/api/panel/snippets"] = () => new Promise(done => { resolve = done; });
const loading = panelSnippets();
await H.advance(0);
panelClosed();
resolve({ ok: true, triggers: ["sign off"] });
await loading;
return { phrases: P.snippets, names: names(), step: P.snippetStep };
""",
    )
    assert result["phrases"] == [] and result["step"] is False
    assert result["names"] == ["words 1", "words 2", "Private dictation"]


def test_empty_snippets_cannot_paste_or_copy_an_unrelated_recording(tmp_path: Path):
    result = panel(
        tmp_path,
        SNIPPETS
        + """
H.routes["/api/panel/snippets"] = () => ({ ok: true, triggers: [] });
await panelSnippets();
const empty = foot();
mod("1");
key("Enter");
mod("Enter");
await H.advance(1000);
return { empty, posts: posts(), asked, names: names() };
""",
    )
    assert "Add one" in result["empty"]
    assert result["posts"] == [] and result["asked"] == [] and result["names"] == []


def test_loading_snippets_reports_errors_and_preserves_the_query(tmp_path: Path):
    result = panel(
        tmp_path,
        SNIPPETS
        + """
H.routes["/api/panel/snippets"] = () => ({ ok: false, error: "Try again when Talkies starts" });
typed("snippet");
await panelSnippets();
return { foot: foot(), query: panelField().value, step: P.snippetStep, asked };
""",
    )
    assert result == {
        "foot": "Try again when Talkies starts",
        "query": "snippet",
        "step": False,
        "asked": [],
    }


def test_a_copy_confirmation_cannot_close_a_new_panel_query(tmp_path: Path):
    result = panel(
        tmp_path,
        SNIPPETS
        + """
await panelSnippets();
key("Enter");
await H.advance(0);
typed("another phrase");
await H.advance(1000);
return { asked, posts: posts(), query: panelField().value };
""",
    )
    assert result["asked"] == []
    assert result["posts"] == [["/api/panel/snippets/copy", {"trigger": "my greeting"}]]
    assert result["query"] == "another phrase"


def test_the_keys_name_what_to_paste_and_the_window_does_it(tmp_path: Path) -> None:
    result = panel(
        tmp_path,
        """
inWindow();
key("Enter");
key("ArrowDown");
key("Enter", { altKey: true });
mod("1");
mod("o");
mod("Enter");
await H.advance(800);
key("Escape");
return { asked, posts: posts() };
""",
    )
    assert result["asked"] == [
        {"panel": "paste", "id": 1, "what": "text"},
        {"panel": "paste", "id": 2, "what": "heard"},
        {"panel": "paste", "id": 1, "what": "text"},
        {"panel": "open", "id": 2},
        {"panel": "close"},
        {"panel": "close"},
    ]
    assert result["posts"] == [["/api/panel/paste", {"transcript_id": 2, "copy": True}]]


def test_what_is_recording_and_what_is_next_stand_above_the_list(tmp_path: Path) -> None:
    result = panel(
        tmp_path,
        """
const seen = {};
const recording = { state: "recording", mode: "meeting", started_at: "2026-12-24T14:02:00+05:30" };
await show({ service: recording });
seen.meeting = strip();
seen.lit = PANEL.lit().id;
mod(".");
await H.advance(0);
await show({ service: { ...recording, paused: true, recorded: 65 } });
seen.paused = strip();
const start = new Date(Date.now() + 12 * 60000).toISOString();
await show({ service: { state: "idle" }, next: { title: "Design review", start, link: true } });
seen.next = strip();
mod("j");
await H.advance(0);
await show({ next: null, refused: "hidden" });
seen.refused = [strip(), foot()];
return { ...seen, start, posts: posts() };
""",
    )
    assert "Recording a meeting since" in result["meeting"] and "Stop" in result["meeting"]
    assert result["lit"] == "item 1"  # Return never stops a meeting
    assert "Paused at 1:05" in result["paused"]
    assert "Design review" in result["next"] and "in 12 min" in result["next"]
    assert result["posts"] == [
        ["/api/meeting/stop", {}],
        ["/api/panel/join", {"start": result["start"]}],
    ]
    assert "only copied" in result["refused"][0] and result["refused"][1].startswith("Copy|")


def test_space_shows_the_whole_and_what_is_private_only_then(tmp_path: Path) -> None:
    result = panel(
        tmp_path,
        """
const seen = [];
key(" ");
await H.advance(0);
seen.push(sheet());
key("ArrowDown");
await H.advance(0);
seen.push(sheet());
key("ArrowDown"); // on to the private one: not shown in passing
await H.advance(0);
seen.push(sheet(), names()[2]);
key(" ");
await H.advance(0);
seen.push(sheet(), names()[2]);
key("Escape");
seen.push(sheet(), PANEL.isOpen());
key("Escape"); // and closed: its words are forgotten
await H.advance(0);
seen.push(names()[2], P.words.size, PANEL.isOpen());
return seen;
""",
    )
    assert "words 1 and the rest" in result[0] and "As it was heard" not in result[0]
    assert "words 2 to the end" in result[1] and "words too to the end" in result[1]
    assert result[2:4] == ["", "Private dictation"]
    assert "ninety" in result[4] and result[5] == "The offer is ninety"
    assert result[6:] == ["", True, "Private dictation", 0, True]


def test_typing_finds_words_and_the_commands_that_make_sense_here(tmp_path: Path) -> None:
    result = panel(
        tmp_path,
        """
inWindow();
H.routes["/api/panel/find"] = ({ query }) => ({ ok: true, total: 1, titled: [],
  said: query.get("query") === "voice" ? [said(9)] : [] });
typed("voice");
await H.advance(500);
const found = names();
const space = key(" "); // a space is typed, as a letter is
key("Enter");
typed("settings");
await H.advance(500);
return { found, space, asked, posts: posts(), other: PANEL.rows().map((row) => row.id) };
""",
    )
    assert result["found"] == ["Record a voice note", "words 9"]
    assert result["space"] is False
    assert result["asked"] == [{"panel": "close"}]  # it goes, then the note begins
    assert result["posts"] == [["/api/note/start", {}]]
    assert result["other"] == ["open"]  # none of the window's pages and settings


ASK = """
S.notesModel = { model: "qwen", cloud: CLOUD, destination: "Example" };
const sources = [{ id: 5, title: "Weekly planning", created_at: "2026-12-20T10:00:00+05:30",
  lines: [{ ref: "L1", start: 5, speaker: "You", text: "Maya takes it" }] }];
H.routes["/api/notes-model"] = () => ({ ok: true, model: S.notesModel, templates: [] });
H.routes["/api/meetings/ask"] = ({ body }) => (body.preview
  ? { ok: true, preview: true, sources, consent: "Lines from 1 meeting would be sent to Example." }
  : { ok: true, answer: "Maya has it [L1].", sources, model: S.notesModel });
typed("who has pricing");
await H.advance(500);
"""


def test_a_question_is_answered_here_and_the_answer_pasted(tmp_path: Path) -> None:
    result = panel(
        tmp_path,
        ASK.replace("CLOUD", "false")
        + """
inWindow();
key("Enter");
await H.advance(0);
const answer = sheet();
key("Enter");
return { answer, asked, posts: posts(), foot: foot() };
""",
    )
    assert "Maya has it" in result["answer"] and "Weekly planning" in result["answer"]
    assert result["asked"] == [{"panel": "paste", "what": "answer"}]
    assert [body for _path, body in result["posts"]] == [
        {"panel": True, "question": "who has pricing", "preview": True},
        {"panel": True, "question": "who has pricing"},
    ]
    assert result["foot"] == "Paste into Slack|Copy|Back|"


def test_nothing_goes_to_a_cloud_model_before_a_second_return(tmp_path: Path) -> None:
    result = panel(
        tmp_path,
        ASK.replace("CLOUD", "true")
        + """
key("Enter");
await H.advance(0);
const first = [sheet(), posts().length];
key("Enter");
await H.advance(0);
return { first, after: sheet(), posts: posts().length };
""",
    )
    assert "would be sent to Example" in result["first"][0] and result["first"][1] == 1
    assert "Maya has it" in result["after"] and result["posts"] == 2


def test_snippet_choice_hides_join_and_backspace_clears_names(tmp_path: Path):
    result = panel(
        tmp_path,
        SNIPPETS
        + """
const start = new Date(Date.now() + 120000).toISOString();
await show({next: { title: "Design review", start, link: true }});
await panelSnippets();
const during = strip();
mod("j");
typed("zzzz");
const noMatch = foot();
typed("");
key("Backspace");
await H.advance(200);
return { during, noMatch, after:strip(), posts:posts(), step:P.snippetStep, names:P.snippets };
""",
    )
    assert "Design review" not in result["during"] and "Back" in result["noMatch"]
    assert "Design review" in result["after"] and result["posts"] == []
    assert not result["step"] and result["names"] == []
