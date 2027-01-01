"""The desktop shell can prove a process exit without waiting for a failed HTTP request."""

from pathlib import Path

import pytest
from test_web_app import MEETING, NODE, run_page
from test_web_meeting import TALK

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")


@pytest.mark.parametrize(
    "shell", ["?shell=native&skin=mac", "?shell=native&skin=gnome", "?shell=mac"]
)
def test_stopped_page_blocks_requests_and_keeps_a_selectable_draft(tmp_path: Path, shell):
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
await open(talk());
await press({action:"title-edit"});
const field = nodes.page.querySelector('[data-input="title-text"]');
field.value = S.titleEdit.text = "Keep my draft";
field.focus();
let sent = 0;
H.routes["/api/test"] = () => { sent++; return {ok:true}; };
const save = () => sendJson("/api/test","POST",{}).then(() => true, () => false);
window.talkiesBackendStopped();
window.talkiesBackendStopped();
await poll();
const stopped = {draft:hasUnsavedWork(), field:field.value, enabled:!field.disabled,
  save:await save(), sent, offline:S.offline, locked:root.dataset.stopped,
  banner:nodes.banner.innerHTML, reloads:H.reloads};
window.talkiesBackendRestored();
window.talkiesBackendRestored();
await loadHealth();
return {stopped, save:await save(), sent, offline:S.offline,
  locked:!!root.dataset.stopped, field:field.value, reloads:H.reloads};
""",
        shell,
    )
    stopped = result.pop("stopped")
    banner = stopped.pop("banner")
    if shell == "?shell=mac":
        assert "Talkies stopped" in banner
    assert stopped == {
        "draft": True,
        "field": "Keep my draft",
        "enabled": True,
        "save": False,
        "sent": 0,
        "offline": True,
        "locked": "1",
        "reloads": 0,
    }
    assert result == {
        "save": True,
        "sent": 1,
        "offline": False,
        "locked": False,
        "field": "Keep my draft",
        "reloads": 0,
    }


def test_stopped_page_rejects_late_health_and_allows_copy_only(tmp_path):
    result = run_page(
        tmp_path,
        """
let resolve;
H.routes["/api/health"] = () => new Promise(done => { resolve = done; });
const checking = loadHealth();
window.talkiesBackendStopped();
resolve({ok:true,service:{state:"recording"},build:"other"});
await checking;
function prevent(type, key="", metaKey=false, ctrlKey=false) {
  let blocked=false;
  guardStoppedPage({type,key,metaKey,ctrlKey,stopImmediatePropagation(){},preventDefault(){blocked=true;}});
  return blocked;
}
return {offline:S.offline, reloads:H.reloads,
  cuts:["click","beforeinput","cut","drop","submit","paste"].map(t => prevent(t)),
  keys:[prevent("keydown","Enter"),prevent("keydown","c",true),prevent("keydown","c",false,true),
    prevent("keydown","a",true),prevent("keydown","ArrowRight")]};
""",
    )
    assert result == {
        "offline": True,
        "reloads": 0,
        "cuts": [True] * 6,
        "keys": [True, False, False, False, False],
    }


def test_tab_still_retries_after_an_outage_and_never_loses_typing(tmp_path):
    result = run_page(
        tmp_path,
        """
S.titleEdit = {text:"Keep"};
S.offline = true;
S.awaySince = Date.now() - 30000;
const save = () => sendJson("/api/test","POST",{}).then(() => true, () => false);
const before = await save();
await loadHealth();
return {before,after:await save(),draft:S.titleEdit.text,reloads:H.reloads};
""",
    )
    assert result == {"before": False, "after": True, "draft": "Keep", "reloads": 0}


def test_command_panel_text_survives_backend_exit(tmp_path):
    result = run_page(
        tmp_path,
        """
await loadPanel();
const field = panelField();
field.value = "Unfinished instruction";
window.talkiesBackendStopped();
return {draft:hasUnsavedWork(),value:field.value,said:P.said};
""",
        "?panel=1",
    )
    assert result["draft"] and result["value"] == "Unfinished instruction"
    assert "Talkies stopped" in result["said"]


def test_look_edits_prevent_automatic_window_exit(tmp_path):
    result = run_page(
        tmp_path,
        """
lookHost.hidden = false;
L.before.push({rows:[]});
window.talkiesBackendStopped();
return {draft:hasUnsavedWork(),undo:L.before.length};
""",
        "?look=1",
    )
    assert result == {"draft": True, "undo": 1}
