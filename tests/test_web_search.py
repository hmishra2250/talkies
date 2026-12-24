"""Searching History in the window: how many were found, each word marked, and what to look for
instead when nothing has them all."""

from __future__ import annotations

from pathlib import Path

from test_web_app import run_page

SEARCH = """
const found = { id: 7, mode: "dictation", status: "pasted", text: "Tell Priya the launch moved",
  words: 5, created_at: new Date().toISOString(), metadata: {},
  found: { where: "words", passage: ["Tell ", "Priya", " the ", "launch", " <moved>"] } };
H.routes["/api/history"] = ({ query }) => {
  const asked = query.get("query") || "";
  if (asked === "priya launch") return { ok: true, items: [found], has_more: true, total: 23 };
  if (asked === "priya <b>") return { ok: true, items: [], total: 0,
    held: [{ words: ["priya"], count: 4, anywhere: false },
      { words: ["<b> x"], count: 0, anywhere: false }] };
  if (asked === "gone") return { ok: true, items: [], total: 0 };
  return { ok: true, items: [{ ...found, found: undefined }] };
};
const click = (dataset) => onClick({
  target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
const list = () => nodes.page.querySelector('[data-region="list"]').innerHTML;
const type = async (value) => {
  onInput({ target: { dataset: { input: "hist-query" }, value } });
  await H.advance(300);
  return list();
};
go("history");
await H.advance(0);
"""


def test_a_search_says_how_many_and_marks_every_word(tmp_path: Path) -> None:
    result = run_page(
        tmp_path, SEARCH + 'const before = list(); return [before, await type("priya launch")];'
    )
    before, after = result
    assert "results" not in before
    assert '<p class="count" role="status">23 results</p>' in after
    assert (
        'Tell <mark class="at">Priya</mark> the <mark class="at">launch</mark> &lt;moved&gt;'
        in after
    )


def test_finding_nothing_says_which_word_is_there_and_looks_for_it(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SEARCH
        + """
const nothing = await type("priya <b>");
const plain = await type("gone");
await type("priya <b>");
await click({ action: "hist-look", query: "priya" });
await H.advance(300);
return { nothing, plain, query: S.hist.query };
""",
    )
    assert "Nothing has both words." in result["nothing"]
    assert 'data-action="hist-look" data-query="priya"' in result["nothing"]
    assert "4 results" in result["nothing"]
    assert "<span>&lt;b&gt; x</span>" in result["nothing"].replace("<b>", "").replace("</b>", "")
    assert "Nothing has “gone”." in result["plain"]
    assert result["query"] == "priya"


def test_the_item_opened_marks_every_word_found_not_only_the_first(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
return { apart: markQuote("The beta build is <up>.", ["The", "build"]),
  one: markQuote("The beta build is up.", "beta build"),
  gone: markQuote("The beta build.", ["The", "nothing"]) };
""",
    )
    mark = '<mark class="at">'
    assert result["apart"] == f"{mark}The</mark> beta {mark}build</mark> is &lt;up&gt;."
    assert result["one"] == f"The {mark}beta build</mark> is up."
    assert result["gone"] == f"{mark}The</mark> beta build."
