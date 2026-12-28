"""The Dictionary page: one field for a word, a correction or a list, the words, the snippets."""

from pathlib import Path

from test_web_app import run_page

START = """
let replacements = [
  { phrase: "cube control", replacement: "kubectl", used: 3 },
  { phrase: "cube cuttle", replacement: "kubectl", used: 3 },
  { phrase: "Priya", replacement: "Priya", used: 14, from: "Superwhisper" },
];
let snippets = [{ trigger: "sign off", expansion: "Best,\\nSam" }];
const settings = () => ({ replacements, snippets });
const sent = [];
H.routes["/api/settings"] = () => ({ ok: true, settings: settings() });
H.routes["/api/words"] = ({ body }) => {
  sent.push(body);
  const gone = new Set((body.remove || []).map((text) => text.toLowerCase()));
  const set = body.set || {};
  replacements = replacements.filter(
    ({ phrase }) => !gone.has(phrase.toLowerCase()) && !(phrase in set));
  for (const [phrase, replacement] of Object.entries(set)) {
    replacements.push({ phrase, replacement, used: 0 });
  }
  return { ok: true };
};
H.routes["/api/snippets"] = ({ body }) => {
  sent.push(body);
  // As the service has it: capitals make no other trigger.
  snippets = snippets.filter((one) => one.trigger.toLowerCase() !== body.trigger.toLowerCase());
  if (body.expansion !== null) snippets.push({ trigger: body.trigger, expansion: body.expansion });
  return { ok: true, settings: settings() };
};
go("dictionary");
await H.advance(0);
await loadSettings();
await H.advance(0);
const press = (action, dataset = {}) => {
  const target = { dataset: { action, ...dataset } };
  return onClick({ target: { closest: (sel) => (sel === "[data-action]" ? target : null) } });
};
const input = (name, value) => {
  const field = nodes.page.querySelector(`[data-input="word-${name}"]`);
  field.value = value;
  onInput({ target: field });
};
const send = (kind, values, offered) => {
  globalThis.FormData = class {
    entries() { return Object.entries(values)[Symbol.iterator](); }
    get(name) { return values[name] ?? null; }
  };
  const form = { dataset: { form: kind, offered } };
  const closest = (sel) => (sel.includes(`[data-form="${kind}"]`) ? form : null);
  return onSubmit({ preventDefault() {}, target: { closest } });
};
const key = (key, target, more = {}) => {
  const event = { key, target, preventDefault() { this.prevented = true; }, ...more };
  onKey(event);
  return Boolean(event.prevented);
};
const under = () => region("dict-state").innerHTML;
const list = () => region("dict").innerHTML;
"""


def test_a_word_is_added_with_return_and_one_already_there_is_pointed_out(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        START
        + """
const how = under();
input("text", "Okta");
await send("dict", {});
await H.advance(0);
const added = { text: S.words.text, under: under(), list: list() };
input("text", "priya");
const there = under();
await send("dict", {});
input("text", "kubectl");
const written = under();
await send("dict", {});
return { how, added, there, written, sent };
""",
    )
    assert (
        "adds it" in result["how"]
        and "hear it as" in result["how"]
        and "Paste a list" in result["how"]
    )
    assert result["sent"] == [{"set": {"Okta": "Okta"}}]
    assert result["added"]["text"] == "" and "Added <b>Okta</b>" in result["added"]["under"]
    assert 'class="word fresh" data-action="word-open" data-write="Okta"' in result["added"]["list"]
    assert "It is there as <b>Priya</b>" in result["there"]
    assert "Write priya instead" in result["there"]
    assert "<b>kubectl</b> is already in your dictionary" in result["written"]


def test_an_arrow_or_command_return_splits_the_field(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        START
        + """
input("text", "use effect ->");
const typed = { parts: { ...S.words.parts }, focus: document.activeElement.name };
input("write", "useEffect");
await send("dict", {});
await H.advance(0);
input("text", "web hook");
const field = nodes.page.querySelector('[data-input="word-text"]');
const split = key("Enter", field, { metaKey: true });
const pressed = { ...S.words.parts };
const back = key("Escape", nodes.page.querySelector('[data-input="word-write"]'));
input("text", "cube control → Kubectl");
const other = under();
await send("dict", {}); // said under the field: nothing is changed by Return
const before = sent.length;
await press("word-instead");
return { typed, split, pressed, back, text: S.words.text, other, before, sent };
""",
    )
    assert result["typed"] == {"parts": {"heard": "use effect", "write": ""}, "focus": "write"}
    assert result["split"] and result["pressed"] == {"heard": "web hook", "write": ""}
    assert result["back"]
    assert "“cube control” is written <b>kubectl</b> now" in result["other"]
    assert result["before"] == 1
    assert result["sent"] == [
        {"set": {"use effect": "useEffect"}},
        {"set": {"cube control": "Kubectl"}},
    ]


def test_a_list_is_shown_before_it_is_added(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        START
        + """
const field = nodes.page.querySelector('[data-input="word-text"]');
let stopped = false;
pasteWords({
  target: field,
  preventDefault() { stopped = true; },
  clipboardData: { getData: () => [
    "- Okta", "* Tomasz", "tomash\\tTomasz", "PRIYA", "Priya", "okta", "", "cube control -> Kube",
    "x".repeat(300), "",
  ].join("\\n") },
});
const shown = under();
const before = sent.length;
await send("dict", {});
await H.advance(0);
input("text", "Acme, Inc.");
const comma = under();
await press("word-whole");
return { stopped, shown, before, sent, comma };
""",
    )
    shown = result["shown"]
    assert result["stopped"] and result["before"] == 0
    assert "Add these 3 words" in shown and "<b>Okta</b>" in shown
    assert "tomash →</span> <b>Tomasz</b>" in shown
    assert "Already there: Priya." in shown and "“cube control” is written kubectl" in shown
    assert "Too long to be a word" in shown
    assert result["sent"][0] == {"set": {"Okta": "Okta", "Tomasz": "Tomasz", "tomash": "Tomasz"}}
    assert "It is one word, with a comma" in result["comma"]
    assert result["sent"][1] == {"set": {"Acme, Inc.": "Acme, Inc."}}


def test_a_word_is_changed_in_its_place_and_deleted_with_undo(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        START
        + """
const rows = list();
await press("word-open", { write: "kubectl" });
const form = list();
const typed = { write: "Kubectl", heard0: "cube control", heard1: "", heard2: "queue control" };
await send("word", typed, "kubectl");
await H.advance(0);
const changed = { sent: sent.at(-1), open: S.words.open };
await press("word-open", { write: "Priya" });
await send("word", { write: "Priya", heard0: "" }, "Priya");
const same = sent.length;
const row = { dataset: { write: "Priya" } };
await key("Backspace", { closest: (sel) => (sel.startsWith(".word") ? row : null) });
await H.advance(0);
const gone = { list: list(), said: nodes.toast.textContent };
await takeBack("undo");
await H.advance(0);
return { rows, form, changed, same, gone, deleted: sent.at(-2), undone: sent.at(-1), last: list(),
  said: nodes.toast.textContent };
""",
    )
    assert (
        result["rows"].count('data-action="word-open"') == 2
    )  # one row for the two ways it is heard
    assert "cube control, cube cuttle" in result["rows"] and "14×" in result["rows"]
    assert "from Superwhisper" in result["rows"]
    assert 'value="cube cuttle"' in result["form"] and 'data-action="word-close"' in result["form"]
    assert result["changed"] == {
        "sent": {
            "set": {"cube control": "Kubectl", "queue control": "Kubectl"},
            "remove": ["cube cuttle"],
        },
        "open": None,
    }
    assert result["same"] == 1  # nothing changed, nothing saved
    assert "Priya" not in result["gone"]["list"] and result["gone"]["said"] == "Deleted Priya"
    assert result["deleted"] == {"remove": ["Priya"]}
    assert result["undone"] == {"set": {"Priya": "Priya"}}
    assert 'data-write="Priya"' in result["last"]
    assert result["said"] == "Priya is back in your dictionary"


def test_snippets_are_added_changed_and_deleted_the_same_way(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        START
        + """
const rows = region("snips").innerHTML;
await send("snip", { trigger: "my  link", expansion: "https://cal.com/sam\\n" });
// There already: nothing is replaced.
await send("snip", { trigger: "Sign off", expansion: "Another" });
await press("snip-open", { trigger: "sign off" });
const form = region("snips").innerHTML;
await send("snip-edit", { trigger: "goodbye", expansion: "Best,\\nSam" }, "sign off");
await press("snip-delete", { trigger: "goodbye" });
const gone = nodes.toast.textContent;
await takeBack("undo");
return { rows, form, gone, sent, last: snippets };
""",
    )
    assert (
        "sign off" in result["rows"]
        and "Best, Sam" in result["rows"]
        and "2 lines" in result["rows"]
    )
    assert 'data-form="snip-edit"' in result["form"]
    assert result["gone"] == "Deleted “goodbye”"
    assert result["sent"] == [
        {"trigger": "my link", "expansion": "https://cal.com/sam", "only_new": True},
        {"trigger": "goodbye", "expansion": "Best,\nSam", "only_new": True},
        {"trigger": "sign off", "expansion": None},
        {"trigger": "goodbye", "expansion": None},
        {"trigger": "goodbye", "expansion": "Best,\nSam"},
    ]


def test_search_finds_in_words_and_snippets_and_an_empty_page_shows_examples(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        START
        + """
const find = (value) => {
  onInput({ target: { dataset: { input: "dict-query" }, value } });
  return { words: list(), snips: region("snips").innerHTML };
};
const heard = find("cuttle");
const text = find("best");
const none = find("zebra");
await press("word-from-search");
const field = S.words.text;
find("");
S.settings = { replacements: [], snippets: [] };
updateDictionary();
const empty = { words: list(), snips: region("snips").innerHTML };
const words = Array.from({ length: 45 }, (_, i) => `${"ABÉ3"[i % 4]}word${i}`);
const from = "Aqua Voice";
S.settings.replacements = words.map((phrase) => ({ phrase, replacement: phrase, from }));
updateDictionary();
return { heard, text, none, field, empty, many: list() };
""",
    )
    assert 'data-write="kubectl"' in result["heard"]["words"] and result["heard"]["snips"] == ""
    assert result["text"]["words"] == "" and "sign off" in result["text"]["snips"]
    assert "Nothing here has “zebra”" in result["none"]["words"]
    assert result["field"] == "zebra"
    for example in ("Priya", "Q3 roadmap", "use effect", "useEffect"):
        assert example in result["empty"]["words"]
    assert "my calendar link" in result["empty"]["snips"]
    many = result["many"]
    assert all(f'aria-label="{letter}"' in many for letter in "ABE#")
    # Said once for so many, not on each row.
    assert "45 of these are from Aqua Voice." in many and "<i>" not in many


def test_an_undone_change_of_capitals_leaves_the_snippet_there(tmp_path: Path) -> None:
    """Put in before the other was taken out, the service took out both."""

    result = run_page(
        tmp_path,
        START
        + """
snippets = [{ trigger: "my address", expansion: "1 Mill Lane" }];
await loadSettings();
const before = snippetsNow();
await sendJson("/api/snippets", "POST", { trigger: "My Address", expansion: "1 Mill Lane" });
await loadSettings();
didSnippets(before, { said: "Changed", undone: "As it was" });
await takeBack("undo");
return snippets;
""",
    )
    assert result == [{"trigger": "my address", "expansion": "1 Mill Lane"}]
