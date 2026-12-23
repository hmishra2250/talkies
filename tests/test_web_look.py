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
const rows = () => L.rows.map((row) => lookStays(row).join("+") || `${row.of.join("+")} out`);
const foot = () => bare(lookPart("foot").innerHTML);
const mind = () => bare(lookPart("mind").innerHTML).replace(/\\s+/g, " ").trim();
const said = (text, title, start) => ({ text, title: title.length, start, end: start + 5 });
let view = {
  ok: true, id: 7, mode: "dictation", stamp: "abc", play: true, way: "paste", into: "Ghostty",
  there: "", waits: true, copies: 0, left: null,
  sentences: [
    said("The sync tool.", "The sync tool.", 0),
    said("It forgets <b>files</b>.", "It forgets <b>files</b>.", 5),
    said("Let's use Redis for that, one entry for each file.", "Let's use Redis for that,", 10),
    said("Another thing, the alerts.", "Another thing, the alerts.", 20),
    said("Not once.", "Not once.", 25),
    said("So no, not Redis, use Postgres.", "So no, not Redis,", 30),
  ],
  blocks: [0, 3, 5],
  changes: [{ old: [2], new: [5], sure: true }],
};
H.routes["/api/look?id=7"] = () => view;
H.routes["/api/look"] = () => view;
H.routes["/api/look/paste"] = () => ({ ok: true, copied: true });
H.routes["/api/look/keep"] = () => ({ ok: true });
H.routes["/api/transcripts/7"] = () => ({ ok: true, item: { id: 7 } });
const inCard = () => {
  window.webkit = { messageHandlers: { talkiesLook: { postMessage: (m) => asked.push(m) } } };
};
const posts = (path = "/api/look/paste") => H.requests
  .filter((one) => one.method === "POST" && one.path === path).map((one) => one.body);
"""


def look(tmp_path: Path, scenario: str, card: bool = True) -> object:
    search = "?shell=mac&look=1" if card else "?shell=mac"
    ready = "inCard();\nawait openLook(7);\n" if card else "await openLook(7);\n"
    return run_page(tmp_path, HANDS + ready + scenario, search=search, hash="#t=" + "k" * 40)


def test_each_block_has_its_title_and_its_words_and_no_bold_among_them(tmp_path: Path) -> None:
    seen = look(
        tmp_path,
        """return { list: lookPart("list").innerHTML, sum: lookPart("sum").textContent,
          box: lookHost.innerHTML, foot: foot(), asked: asked.map((m) => m.look) };""",
    )
    assert '<b class="lk-t"><span class="lk-s" data-s="0">The sync tool.</span></b>' in seen["list"]
    assert seen["list"].count("<b") == 3  # the three titles
    assert "&lt;b&gt;files&lt;/b&gt;" in seen["list"]  # words are never markup
    assert seen["sum"] == "3 blocks, 28 words"
    assert seen["foot"].startswith("Leave out|Play|Split|Join|")
    assert seen["foot"].endswith("Nothing is pasted yetPaste into Ghostty|")
    assert "Don’t paste" in seen["box"]
    assert seen["asked"] == ["size"]  # and the menu bar app shows it


def test_a_change_of_mind_shows_both_and_one_key_leaves_out_the_first_alone(
    tmp_path: Path,
) -> None:
    seen = look(
        tmp_path,
        """const first = mind();
        const marks = lookPart("list").innerHTML;
        LOOK_DOES.mind({ dataset: { s: "2" } });
        const led = [L.at, lookLit()];
        key("d");
        const after = [rows(), mind(), lookPart("list").innerHTML.includes('lk-gone" data-s="2"')];
        key("Enter");
        return { first, marks, led, after, sent: asked.at(-1).order };""",
    )
    assert seen["first"] == (
        "You changed your mindLeave out the first|Keep both| "
        "FirstLet&#39;s use Redis for that, one entry for each file."
        "ThenSo no, not Redis, use Postgres."
    )
    assert 'class="lk-s lk-took" data-s="2"' in seen["marks"]
    assert 'class="lk-s lk-now" data-s="5"' in seen["marks"]
    assert seen["led"] == [0, 2]  # to the words that were taken back, not to their block's others
    after, line, struck = seen["after"]
    assert after == ["0+1", "3+4", "5"]
    assert line == "You changed your mind once. What you took back is left out."
    assert struck  # still to be read, and to be put back
    assert seen["sent"] == [[0, 1], [3, 4], [5]]


def test_what_was_taken_back_is_not_sent_before_the_user_has_said_so(tmp_path: Path) -> None:
    seen = look(
        tmp_path,
        """key("ArrowDown"); key("Enter");
        const first = [asked.map((m) => m.look), L.said, L.at, lookLit()];
        key("Enter");
        return { first, sent: asked.at(-1) };""",
    )
    looks, said, at, lit = seen["first"]
    assert looks == ["size"]
    assert said.startswith("Something you took back is still in. D leaves it out.")
    assert (at, lit) == (0, 2)
    assert seen["sent"]["order"] == [[0, 1, 2], [3, 4], [5]]  # the second Return is an answer


def test_keeping_both_is_an_answer_too_and_return_sends_at_once(tmp_path: Path) -> None:
    seen = look(
        tmp_path,
        """key("k"); const line = mind(); key("Enter"); return [line, asked.at(-1).look];""",
    )
    assert seen == ["", "paste"]


def test_where_it_isnt_certain_it_asks(tmp_path: Path) -> None:
    seen = look(
        tmp_path,
        """view = { ...view, changes: [{ old: [2], new: [5], sure: false }] };
        await openLook(7); const asks = mind(); key("Enter"); return [asks, L.said];""",
    )
    assert seen[0].startswith("Did you change your mind?")
    assert seen[1].startswith("Something you may have taken back is still in.")


def test_leaving_out_the_new_one_by_mistake_is_said_even_when_both_were_to_stay(
    tmp_path: Path,
) -> None:
    seen = look(
        tmp_path,
        """key("k"); key("End"); key("x");
        const alone = mind(); key("Enter");
        const held = asked.map((m) => m.look);
        key("End"); key("x"); alt("ArrowUp"); alt("ArrowUp");
        return [alone, held, rows(), mind()];""",
    )
    alone, held, moved, last = seen
    assert alone.startswith("Only what you took back is still in")
    assert held == ["size"]
    assert moved == ["5", "0+1+2", "3+4"]
    assert last.startswith("What you took back now comes last")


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
        ["0+1+2", "3+4", "5"],
        ["0+1+2", "3+4 out", "5"],
        ["0+1+2", "5", "3+4 out"],
        ["0+1+2", "3+4 out", "5"],
        ["0+1+2", "3+4", "5"],
        ["0+1+2", "3+4+5"],
        ["3+4+5", "0+1+2"],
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
    assert seen == [
        ["0+1+2", "3+4", "5"],
        ["0+1+2", "3+4 out", "5"],
        ["0+1+2+5", "3+4 out"],
    ]


def test_a_sentence_is_left_out_and_a_block_begun_with_one_and_joined_again(
    tmp_path: Path,
) -> None:
    seen = look(
        tmp_path,
        """const steps = [];
        const after = () => steps.push([rows(), L.at, lookLit()]);
        key("ArrowRight"); key("ArrowRight"); after();
        key("x"); after(); key("x"); after();
        key("s"); after(); key("j"); after();
        key("s"); after(); key("ArrowLeft"); key("ArrowLeft"); after();
        return steps;""",
    )
    whole = ["0+1+2", "3+4", "5"]
    assert seen == [
        [whole, 0, 1],
        [["0+2", "3+4", "5"], 0, 1],
        [whole, 0, 1],
        [["0", "1+2", "3+4", "5"], 1, None],
        [whole, 0, None],
        [whole, 0, 1],  # with none lit it lights the second first, and shows where
        [whole, 0, None],
    ]


def test_the_card_is_as_it_was_left_and_undo_begins_again(tmp_path: Path) -> None:
    seen = look(
        tmp_path,
        """key("d"); await H.tick?.();
        const kept = posts("/api/look/keep").at(-1);
        view = { ...view, left: { rows: kept.rows, both: kept.both } };
        key("Escape"); closeLook(); await openLook(7);
        const back = [rows(), L.said];
        key("z", { metaKey: true });
        return { kept, back, undone: rows(), last: posts("/api/look/keep").at(-1).rows };""",
    )
    assert (seen["kept"]["transcript_id"], seen["kept"]["stamp"]) == (7, "abc")
    assert seen["kept"]["rows"][0] == {"of": [0, 1, 2], "gone": [2], "out": False}
    assert seen["back"] == [["0+1", "3+4", "5"], "As you left it. Undo begins again."]
    assert seen["undone"] == ["0+1+2", "3+4", "5"]
    assert seen["last"] == []  # nothing to keep


def test_what_becomes_of_the_words_already_pasted_is_said_before(tmp_path: Path) -> None:
    seen = look(
        tmp_path,
        """const say = (more) => { Object.assign(L.view, more); return lookFate(); };
        return [say({ way: "replace", into: "Slack" }), say({ way: "copy", there: "Ghostty" }),
          say({ way: "copy", there: "", into: "" })];""",
    )
    assert seen == [
        "Replaces what is in Slack",
        "Only copied: the first one stays in Ghostty",
        "Only copied, to paste where you like",
    ]


def test_return_sends_the_numbers_of_what_is_left_and_no_words(tmp_path: Path) -> None:
    seen = look(tmp_path, """key("x"); key("Enter"); return [asked.at(-1), posts()];""")
    assert seen == [
        {"look": "paste", "transcript_id": 7, "stamp": "abc", "order": [[3, 4], [5]]},
        [],
    ]


def test_nothing_is_sent_when_all_of_it_is_left_out(tmp_path: Path) -> None:
    seen = look(
        tmp_path,
        """for (const _ of [0, 1, 2]) { key("x"); key("ArrowDown"); }
        key("Enter"); return [asked.map((m) => m.look), rows()];""",
    )
    assert seen == [["size"], ["0+1+2 out", "3+4 out", "5 out"]]


def test_escape_leaves_it(tmp_path: Path) -> None:
    assert look(tmp_path, """key("Escape"); return asked.at(-1);""") == {"look": "leave"}


def test_in_the_window_it_is_copied_and_the_sheet_closes(tmp_path: Path) -> None:
    seen = look(
        tmp_path,
        """await openLook(7, { copy: true });
        const main = foot().split("|").at(-2);
        const open = lookOpen();
        key("k");
        await lookUse();
        return [main, open, lookOpen(), posts()];""",
        card=False,
    )
    sent = {"transcript_id": 7, "stamp": "abc", "order": [[0, 1, 2], [3, 4], [5]], "copy": True}
    assert seen[1:3] == [True, False] and seen[0].endswith("Copy")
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


def test_history_has_the_shorter_version_beside_the_whole(tmp_path: Path) -> None:
    seen = look(
        tmp_path,
        """const looked_over = { text: "Use <Go>.", how: "copied" };
        const item = { id: 1, words: 9, metadata: { looked_over } };
        return [lookUsed(item), lookUsed({ id: 1, metadata: {} })];""",
        card=False,
    )
    assert "You copied a shorter version, 2 of 9 words" in seen[0]
    assert "Use &lt;Go&gt;." in seen[0] and seen[1] == ""
