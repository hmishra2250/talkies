"""Help (web/js/help.js): it looks for why nothing appeared, says the first thing that is wrong with
the one button that mends it, and is found in the words of somebody who doesn't know the app's."""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest
from test_web_app import NODE, run_page

from talkies import cli

DOCS = Path(__file__).parents[1] / "docs"
GUIDE = "https://github.com/hmishra2250/talkies/blob/main/docs/"

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")

READY = """
const access = ["input_monitoring", "accessibility", "microphone"]
  .map((key) => ({ key, state: "allowed" }));
const setup = { ok: true, state: "done", platform: "macos", steps: ["microphone", "keep"],
  access, talk_key: { on: true, works: true, needs_restart: false } };
let service = { state: "idle", model_ready: true, model: "parakeet", hold_key: "Fn" };
let paste = true, last = [], cancelled = [];
H.routes["/api/health"] = () => ({ ok: true, service, build: "b1" });
H.routes["/api/setup"] = () => setup;
H.routes["/api/settings"] = () => ({ ok: true, settings: { switches: { paste }, options: {} } });
H.routes["/api/speech"] = () => ({ ok: true, microphone: "auto", microphones: [],
  automatic: { label: "MacBook Pro Microphone" } });
H.routes["/api/history"] = ({ query }) => ({ ok: true,
  items: query.get("status") === "cancelled" ? cancelled : last });
const said = (id, status, text, more = {}) => ({ id, mode: "dictation", status, text, metadata: {},
  created_at: new Date().toISOString(), app_name: "Mail", audio_path: "x.wav", ...more });
const BUTTON = /data-(?:step|setting)="([a-z_]+)"|setup-restart|open-item/;
const look = async () => {
  S.settings = null;
  await poll();
  go("help");
  await H.advance(0);
  await H.settle();
  const html = region("help-nothing").innerHTML;
  const under = html.split("</h2>")[1];
  return [html.match(/<h2 class="big">([^<]*)/)?.[1], (under.match(BUTTON) || [""])[0]];
};
"""


def test_help_says_the_first_thing_that_is_wrong_and_the_button_that_mends_it(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        READY
        + """
const out = {};
last = [said(9, "pasted", "Dear parents")];
out.fine = await look();
service = { ...service, model_ready: false, model_size: 2.5e9 };
out.model = await look();
service = { ...service, model_ready: true };
access[1].state = "needed";
setup.talk_key.works = false;
out.access = await look();
access[1].state = "allowed";
out.keys = await look();
Object.assign(setup.talk_key, { works: true, needs_restart: true });
out.again = await look();
setup.talk_key.needs_restart = false;
access[2].state = "needed";
out.microphone = await look();
access[2].state = "allowed";
setup.talk_key.on = false;
out.off = await look();
Object.assign(setup.talk_key, { on: true, works: true });
paste = false;
out.paste = await look();
paste = true;
const recovery = { reason: "no_output", signal: "silent" };
last = [said(10, "failed", "", { metadata: { recovery } })];
out.silent = await look();
last = [said(11, "failed", "Dear parents")];
out.blocked = await look();
last = [said(11, "saved", "Dear parents")];
out.nowhere = await look();
last = [said(11, "saved", "Dear parents", { metadata: { retried: true } })];
out.triedAgain = await look();
last = [said(11, "pasted", "Dear parents")];
cancelled = [said(12, "cancelled", "Dear")];
out.cancelled = await look();
cancelled = [said(3, "cancelled", "Dear")];
out.longAgo = await look();
return out;
""",
    )
    assert result == {
        "fine": ["Everything Talkies needs is in place", 'data-step="try"'],
        "model": [
            "The part that turns speech into text isn’t here yet",
            'data-step="model"',
        ],
        "access": [
            "macOS isn’t letting Talkies hear your key or write for you yet",
            'data-step="access"',
        ],
        "keys": ["Talkies isn’t listening to your keys", "setup-restart"],
        "again": ["Talkies has to start again once", "setup-restart"],
        "microphone": ["macOS isn’t letting Talkies use the microphone yet", 'data-step="access"'],
        "off": ["The talk key is turned off", 'data-setting="hold_hotkey"'],
        "paste": ["Writing into other apps is turned off", 'data-setting="paste"'],
        "silent": ["Your last dictation was silent", 'data-step="microphone"'],
        "blocked": ["Your last dictation couldn’t be written into Mail", "open-item"],
        "nowhere": ["Your last dictation had nowhere to go", "open-item"],
        "triedAgain": ["Everything Talkies needs is in place", 'data-step="try"'],
        "cancelled": ["Your last dictation was cancelled or discarded", "open-item"],
        "longAgo": ["Everything Talkies needs is in place", 'data-step="try"'],
    }


def test_help_is_found_in_the_words_of_somebody_new(tmp_path: Path) -> None:
    """ "nothing appears", "how to dictate", "mistake" and "teach" found nothing, and Return on
    "dictate" discarded the day's dictations."""

    result = run_page(
        tmp_path,
        READY
        + """
await poll();
const first = (typed) => rowsNow(typed)[0]?.name;
const words = ["nothing appears", "not working", "help", "how to dictate", "dictate", "mistake",
  "teach", "lost", "discard", "discard everything"];
return Object.fromEntries(words.map((typed) => [typed, first(typed)]));
""",
    )
    assert result == {
        "nothing appears": "Nothing appears when I talk",
        "not working": "Nothing appears when I talk",
        "help": "Help",
        "how to dictate": "How do I dictate?",
        "dictate": "How do I dictate?",
        "mistake": "A word came out wrong",
        "teach": "How do I teach it a name?",
        "lost": "Where did my words go?",
        "discard": "Discard everything I dictated today",
        "discard everything": "Discard everything I dictated today",
    }


def test_a_question_opens_and_back_goes_where_one_was(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        READY
        + """
await poll();
go("history");
await H.advance(0);
const going = goHelp("names");
await H.advance(0);
await going;
const says = (words) => region("help-asked").innerHTML.includes(words);
const out = { page: S.page, open: says("From then on it is spelled so") };
const press = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
await press({ action: "help-ask", id: "cancel" });
out.other = [says("From then on it is spelled so"), says("to throw it away")];
await press({ action: "help-ask", id: "cancel" });
out.shut = says("to throw it away");
goBack();
await H.advance(0);
out.back = S.page;
return out;
""",
    )
    assert result == {
        "page": "help",
        "open": True,
        "other": [False, True],
        "shut": False,
        "back": "history",
    }


TEN = {
    "captions",
    "clip",
    "collection",
    "crm",
    "draft",
    "format",
    "inbox",
    "reply",
    "shared-words",
    "visual",
}


def test_help_leads_to_what_has_a_command_and_no_page_of_its_own(tmp_path: Path) -> None:
    """Nothing in the window led to these ten, nor to the guide: the README alone had them."""

    result = run_page(
        tmp_path,
        READY
        + """
await look();
const more = () => region("help-more").innerHTML;
const ids = [...more().matchAll(/data-id="(more-[a-z-]+)"/g)].map((one) => one[1]);
const out = { ids, shut: more(), open: {} };
for (const id of ids) {
  openQuestion(id);
  const html = more();
  out.open[id] = {
    command: html.match(/data-text="([^"]*)"/)?.[1].replaceAll("&quot;", '"').replaceAll("&#39;", "'"),
    page: html.match(/class="qa-a"[\\s\\S]*?href="([^"]*)"/)?.[1],
  };
}
return out;
""",
    )
    assert {name.removeprefix("more-") for name in result["ids"]} == TEN
    parser = cli.build_parser()
    for name, shown in result["open"].items():
        words = shlex.split(shown["command"].split(" | ")[0])
        assert words[:2] == ["talkies", name.removeprefix("more-")]
        parser.parse_args(words[1:])  # it can be typed as it stands
        assert shown["page"].startswith(GUIDE)
        assert (DOCS / shown["page"].removeprefix(GUIDE)).is_file()
    links = re.findall(r'<a [^>]*href="([^"]*)" target="_blank" rel="noopener', result["shut"])
    assert links == [f"{GUIDE}guide.md", f"{GUIDE}workflows.md"]
    assert 'data-setting="talkies_command"' in result["shut"]
