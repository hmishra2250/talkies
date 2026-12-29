"""Recover one missing permission without repeating the whole first-run flow."""

from pathlib import Path

import pytest
from test_web_app import NODE, run_page
from test_web_setup import SETUP

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")


def test_explicit_retry_after_removing_a_mac_permission(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
setup.can_reveal_app=true;
H.routes["/api/setup/access"]=()=>({ok:true});
H.routes["/api/setup/reveal-app"]=()=>({ok:true});
await open();
const key='accessibility';
await click({action:'setup-access-again',key});
const initial=H.sent("/api/setup/access").length;
await click({action:'setup-access',key});
const beforeHelp=part("step-main");
await click({action:"access-help"});
const responseRow=part("step-main");
await click({action:'setup-reveal-app'});
await click({action:'setup-access-again',key});
setup.access[1].state='allowed';
await loadSetup();updateSetup();
await click({action:'setup-access-again',key});
return {initial,beforeHelp,asked:responseRow,after:part("step-main"),
  requests:H.sent("/api/setup/access").map(r=>r.body),
  reveals:H.sent("/api/setup/reveal-app").map(r=>r.body)};
""",
    )
    assert result["initial"] == 0
    assert "Privacy_Accessibility" in result["asked"] and "Request again" in result["asked"]
    assert (
        "Show in Finder" not in result["beforeHelp"]
        and "Can’t find Talkies" in result["beforeHelp"]
    )
    assert "Show in Finder" in result["asked"] and result["reveals"] == [{}]
    assert result["requests"] == [{"key": "accessibility"}] * 2
    assert "Request again" not in result["after"]


def test_recheck_never_repairs_by_requesting_access_or_recording(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
await open();
const before=part('step-main');
setup.access.forEach(item=>item.state='allowed');
await click({action:"setup-check-access"});
return {before,after:part('step-main'),requests:H.sent('/api/setup/access').length,
 live:H.sent('/api/setup/live').filter(r=>r.body?.meter).length};
""",
    )
    assert "Check again" in result["before"] and "Show in Finder" not in result["before"]
    assert "Request access" not in result["after"]
    assert result["requests"] == 0 and result["live"] == 0


def test_onboarding_lets_the_user_hear_tones_without_changing_settings(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
H.routes["/api/setup/tones"]=()=>({ok:true});
await open();S.settings.switches={sound_cues:true,spoken_cues:false};
await step("key");
const before=part("step-main");
await click({action:'setup-tones'});
return {before,after:part('step-main'),tones:H.sent('/api/setup/tones').length,
 voices:H.sent('/api/setup/prompts').length,active:S.settings.switches.sound_cues};
""",
    )
    assert "Play tones" in result["before"] and "Hear voice prompts" in result["after"]
    assert result["active"] and result["tones"] == 1 and result["voices"] == 0


def test_a_slow_poll_cannot_undo_the_recheck_after_system_settings(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
await open();
let release;
const delayed=JSON.parse(JSON.stringify(setup));
H.routes["/api/setup"]=()=>new Promise(done=>{release=done;});
const old=loadSetup();
await H.settle();
setup.access.forEach(item=>item.state='allowed');
H.routes["/api/setup"]=()=>setup;
await loadSetup();
release(delayed);
await old;
updateSetup();
return {done:stepDone('access'),html:part('step-main')};
""",
    )
    assert result["done"] and "Request access" not in result["html"]


def test_linux_active_input_group_does_not_offer_an_unnecessary_command(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
root.dataset.skin="gnome";
setup.platform="wayland";
setup.access=[{key:"keyboards",state:"needed",command:"",detail:"Check <device> access."}];
await open();
await step("access");
return part("step-main");
""",
    )
    assert "Check &lt;device&gt; access." in result
    assert "setup-copy" not in result and "usermod" not in result
