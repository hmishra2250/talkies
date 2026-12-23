"""A long dictation looked over, its page (web/js/look.js), run in node (see test_web_app.py): the
card over any app (?look=1, macos_look.py) and the same in the window."""

from pathlib import Path

from test_web_app import run_page

HANDS = """
const asked = []; // of the window it is in
const key = (name, extra = {}) => {
  const event = {
    key: name, code: "", metaKey: false, ctrlKey: false, shiftKey: false, altKey: false,
    prevented: false, preventDefault() { event.prevented = true; }, stopPropagation() {},
    target: { closest: () => null }, ...extra,
  };
  lookHost.listeners.keydown.forEach((heard) => heard(event));
  return event.prevented;
};
const alt = (name) => key(name, { altKey: true });
const bare = (html) => html.replace(/<kbd.*?<\\/kbd>/g, "|").replace(/<[^>]+>/g, "");
const rows = () => L.rows.map((row) => `${row.of.join("+")}${row.out ? " out" : ""}`);
const foot = () => bare(lookPart("foot").innerHTML);
const block = (title, rest, keys, start) => ({ title, rest, keys, start, end: start + 5 });
let view = {
  ok: true, id: 7, mode: "dictation", stamp: "abc", play: true, way: "paste", into: "Ghostty",
  waits: true, copies: 0,
  blocks: [
    block("The sync tool.", "It forgets <b>files</b>, so use Redis.", ["Redis"], 0),
    block("Another thing, the alerts.", "Not once.", [], 10),
    block("So no, not Redis,", "use Postgres.", ["Postgres"], 20),
  ],
  changes: [{ old: "Redis", new: "Postgres", block: 2 }],
};
H.routes["/api/look?id=7"] = () => view;
H.routes["/api/look"] = () => view;
H.routes["/api/look/paste"] = () => ({ ok: true, copied: true });
const inCard = () => {
  window.webkit = { messageHandlers: { talkiesLook: { postMessage: (m) => asked.push(m) } } };
};
const posts = () => H.requests.filter((one) => one.method === "POST").map((one) => one.body);
"""


def look(tmp_path: Path, scenario: str, card: bool = True) -> object:
    search = "?shell=mac&look=1" if card else "?shell=mac"
    ready = "inCard();\nawait openLook(7);\n" if card else "await openLook(7);\n"
    return run_page(tmp_path, HANDS + ready + scenario, search=search, hash="#t=" + "k" * 40)


def test_each_block_has_its_title_its_words_and_its_key_words(tmp_path: Path) -> None:
    seen = look(
        tmp_path,
        """return { list: lookPart("list").innerHTML, sum: lookPart("sum").textContent,
          box: lookHost.innerHTML, mind: bare(lookPart("mind").innerHTML), foot: foot(),
          asked: asked.map((m) => m.look) };""",
    )
    assert '<b class="lk-t">The sync tool.</b>' in seen["list"]
    assert "so use <b>Redis</b>." in seen["list"]
    assert "&lt;b&gt;files&lt;/b&gt;" in seen["list"]  # words are never markup
    assert seen["sum"] == "3 blocks, 21 words"
    assert seen["mind"] == "You changed your mind once: “Redis”, then “Postgres”"
    assert seen["foot"].startswith("Paste into Ghostty|Leave out|Play|")
    assert "Don’t paste" in seen["box"]
    assert seen["asked"] == ["size"]  # and the menu bar app shows it


def test_the_keys_leave_out_move_and_join_and_undo_goes_back(tmp_path: Path) -> None:
    seen = look(
        tmp_path,
        """const steps = [rows()];
        const after = (...did) => steps.push(rows());
        key("ArrowDown"); key("x"); after();
        alt("ArrowDown"); after();
        key("z", { metaKey: true }); after();
        key("z", { metaKey: true }); after();
        key("ArrowDown"); key("j"); after();
        alt("ArrowUp"); after();
        return steps;""",
    )
    assert seen == [
        ["0", "1", "2"],
        ["0", "1 out", "2"],
        ["0", "2", "1 out"],
        ["0", "1 out", "2"],
        ["0", "1", "2"],
        ["0", "1+2"],
        ["1+2", "0"],
    ]


def test_a_block_joins_the_one_above_it_that_is_kept(tmp_path: Path) -> None:
    seen = look(
        tmp_path,
        """key("j"); // the first has none above
        const first = rows();
        key("ArrowDown"); key("x"); key("j"); // nor does one that is left out
        const out = rows();
        key("ArrowDown"); key("j");
        return [first, out, rows()];""",
    )
    assert seen == [["0", "1", "2"], ["0", "1 out", "2"], ["0+2", "1 out"]]


def test_return_sends_the_numbers_of_what_is_left_and_no_words(tmp_path: Path) -> None:
    seen = look(tmp_path, """key("x"); key("Enter"); return [asked.at(-1), posts()];""")
    assert seen == [{"look": "paste", "transcript_id": 7, "stamp": "abc", "order": [[1], [2]]}, []]


def test_nothing_is_sent_when_all_of_it_is_left_out(tmp_path: Path) -> None:
    seen = look(
        tmp_path,
        """for (const _ of [0, 1, 2]) { key("x"); key("ArrowDown"); }
        key("Enter"); return [asked.map((m) => m.look), rows()];""",
    )
    assert seen == [["size"], ["0 out", "1 out", "2 out"]]


def test_escape_leaves_it_and_the_line_leads_to_the_change_of_mind(tmp_path: Path) -> None:
    seen = look(
        tmp_path,
        """LOOK_DOES.mind({ dataset: { n: "0" } });
        const at = L.at; key("Escape"); return [at, asked.at(-1)];""",
    )
    assert seen == [2, {"look": "leave"}]


def test_in_the_window_it_is_copied_and_the_sheet_closes(tmp_path: Path) -> None:
    seen = look(
        tmp_path,
        """await openLook(7, { copy: true });
        const main = foot().split("|")[0];
        const open = lookOpen();
        await lookUse();
        return [main, open, lookOpen(), posts()];""",
        card=False,
    )
    sent = {"transcript_id": 7, "stamp": "abc", "order": [[0], [1], [2]], "copy": True}
    assert seen[:3] == ["Copy", True, False]
    assert sent in seen[3]


def test_history_offers_it_for_a_long_one_only(tmp_path: Path) -> None:
    seen = look(
        tmp_path,
        """const item = (more) =>
          ({ id: 1, mode: "dictation", status: "pasted", words: 200, ...more });
        return [{}, { mode: "note" }, { words: 40 }, { mode: "meeting" },
          { status: "cancelled" }]
          .map((more) => Boolean(canLook(item(more))));""",
        card=False,
    )
    assert seen == [True, True, False, False, False]
