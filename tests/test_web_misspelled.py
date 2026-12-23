"""The Dictionary page's list of names that Talkies keeps misspelling (web/js/dictionary.js)."""

from pathlib import Path

from test_web_app import run_page

START = """
const calls = [];
let offers = [
  { name: "Tomash", source: "guess", right: 2, forms: [
    { written: "Tomaz", count: 2, ordinary: false },
    { written: "to mash", count: 3, ordinary: true }] },
  { name: "<b>Vercel", source: "tool", right: 1, forms: [
    { written: 'ver"sel', count: 4, ordinary: false }] },
];
let revision = 1;
H.routes["/api/misspelled"] = ({ method, body }) => {
  if (method === "POST") {
    calls.push(body);
    revision += 1;
    offers = offers.filter((offer) => offer.name !== body.offered);
  }
  return { ok: true, looking: false, revision, offers, settings: { replacements: [
    { phrase: "Tomaz", replacement: "Tomasz", used: 0 }] } };
};
const box = () => region("misspelled").innerHTML;
go("dictionary");
await H.advance(0);
"""


def test_the_list_and_its_answers(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        START
        + """
const first = box();
globalThis.FormData = class {
  get(name) { return name === "name" ? " Tomasz " : null; }
  getAll() { return ["Tomaz"]; }
};
const form = { dataset: { offered: "Tomash" } };
await onSubmit({
  preventDefault() {},
  target: { closest: (sel) => (sel === '[data-form="misspelled"]' ? form : null) },
});
const second = box();
const words = region("dict").innerHTML;
const dataset = { action: "misspelled-refuse", offered: "<b>Vercel" };
onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
await H.advance(0);
return { first, second, last: box(), words, calls };
""",
    )
    first = result["first"]
    assert "Is it spelled so?" in first and 'value="Tomash"' in first
    assert 'value="Tomaz" checked' in first
    assert (
        'value="to mash">' in first
        and "ordinary words, which a tick would change everywhere" in first
    )
    assert "&lt;b&gt;Vercel" in first and "<b>Vercel" not in first and "ver&quot;sel" in first
    assert "Tomash" not in result["second"] and "Vercel" in result["second"]
    assert "Tomasz" in result["words"]
    assert result["last"] == ""
    assert result["calls"] == [
        {"do": "add", "offered": "Tomash", "name": "Tomasz", "forms": ["Tomaz"]},
        {"do": "refuse", "offered": "<b>Vercel"},
    ]


def test_forms_after_the_eighth_are_folded_and_not_left_out(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        START
        + """
const form = (n, ordinary = false) => ({ written: `Form${n}`, count: 20 - n, ordinary });
const forms = [1, 2, 3, 4, 5, 6, 7, 8].map((n) => form(n));
offers = [{ name: "Zorbina", source: "dictionary", right: 0, forms }];
await loadMisspelled();
const eight = box();
offers[0].forms.push(form(9), form(10), form(11, true));
await loadMisspelled();
return { eight, more: box() };
""",
    )
    assert "<details" not in result["eight"]
    shown, folded = result["more"].split("<details", 1)
    assert "Form8" in shown and "Form9" not in shown
    assert (
        "3 more, 2 of them ticked to begin with<" in folded
    )  # they are added too: said before Add is pressed
    assert 'value="Form10" checked' in folded and 'value="Form11">' in folded


def test_what_is_being_typed_in_the_list_stays(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        START
        + """
region("misspelled").innerHTML = "typed in";
updateDictionary();
const same = box();
offers = offers.slice(1);
await loadMisspelled();
return { same, changed: box().includes("Vercel") && !box().includes("Tomash") };
""",
    )
    assert result == {"same": "typed in", "changed": True}
