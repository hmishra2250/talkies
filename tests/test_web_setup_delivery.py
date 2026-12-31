"""Setup certifies the current observed insertion and keeps recovery distinct."""

from pathlib import Path

import pytest
from test_web_app import NODE, run_page
from test_web_setup import REHEARSAL, SETUP

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")


@pytest.mark.parametrize("skin", ["mac", "gnome"])
def test_observed_insertion_is_labelled_as_local_proof_only(tmp_path: Path, skin: str) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + REHEARSAL
        + f'root.dataset.skin = "{skin}";'
        + """
await dictate();
field().value = heard.text;
await H.advance(1000);
const local = { state: part("step-state"), external: pasteChecked(),
  progress: [...setup.steps], proof: S.trial.pastedHere };
await click({ action: "setup-again" });
return { local, after: { state: part("step-state"), proof: S.trial.pastedHere } };
""",
    )
    assert "Pasted into this box" in result["local"]["state"]
    assert result["local"]["proof"] == 7
    assert result["local"]["external"] is False
    assert "paste-verified" not in result["local"]["progress"]
    assert result["after"] == {"state": "", "proof": None}


@pytest.mark.parametrize("status", ["saved", "failed", "cancelled"])
def test_recovered_or_cancelled_words_never_receive_local_paste_proof(
    tmp_path: Path, status: str
) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + REHEARSAL
        + f'heard.status = "{status}";'
        + """
await dictate();
await H.advance(1000);
return { state: part("step-state"), proof: S.trial.pastedHere,
  external: pasteChecked(), value: field().value, progress: setup.steps };
""",
    )
    assert result["proof"] is None
    assert result["external"] is False
    assert "Pasted into this box" not in result["state"]
    if status == "cancelled":
        assert result["value"] == "" and "try" not in result["progress"]
        assert "cancelled" in result["state"]


@pytest.mark.parametrize("leave", ["new-recording", "other-step"])
def test_old_transcript_response_cannot_complete_a_later_attempt(
    tmp_path: Path, leave: str
) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + REHEARSAL
        + f'const leave = "{leave}";'
        + """
let answer;
H.routes["/api/transcripts/7"] = () => new Promise(resolve => {
  answer = () => resolve({ok: true, item: {id: 7, ...heard}});
});
const before = S.trial;
const pending = trialFinished(7);
await H.advance(0);
if (leave === "new-recording") await followTrial({...live, recording: "dictation"});
else await step("microphone");
const phase = S.trial.phase;
answer();
await H.advance(1000);
await pending;
return { same: S.trial === before, phase, after: S.trial.phase,
  item: S.trial.item, proof: S.trial.pastedHere, progress: setup.steps };
""",
    )
    assert result["same"] is True
    assert result["after"] == result["phase"]
    assert result["item"] is None and result["proof"] is None
    assert "try" not in result["progress"]


def test_selected_text_replacement_counts_only_when_the_whole_result_matches(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + REHEARSAL
        + """
field().value = "Before OLD after.";
field().setSelectionRange(7, 10);
await dictate();
field().value = "Before " + heard.text + " after.";
await H.advance(1000);
const received = { value: field().value, proof: S.trial.pastedHere };
field().blur();
updateSetup();
return { received, value: field().value, state: part("step-state") };
""",
    )
    assert result["received"] == {"value": "Before Let's move lunch. after.", "proof": 7}
    assert result["value"] == result["received"]["value"]
    assert "Pasted into this box" in result["state"]


def test_old_formatting_details_cannot_attach_to_a_new_recording(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + REHEARSAL
        + """
let answer;
H.routes["/api/setup/did"] = () => new Promise(resolve => {
  answer = () => resolve({ok: true, left_out: ["old words"]});
});
const pending = trialFinished(7);
await H.advance(0);
await followTrial({...live, recording: "dictation"});
answer();
await H.advance(1000);
await pending;
return { phase: S.trial.phase, did: S.trial.did, item: S.trial.item,
  proof: S.trial.pastedHere, progress: setup.steps };
""",
    )
    assert result == {
        "phase": "listening",
        "did": None,
        "item": None,
        "proof": None,
        "progress": [],
    }


def test_failed_paste_offers_restart_when_the_service_reports_stale_access(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + REHEARSAL
        + """
root.dataset.skin = "mac";
setup.talk_key.needs_restart = true;
heard.status = "failed";
await dictate();
await H.advance(1000);
return { state: part("step-state"), proof: S.trial.pastedHere, progress: setup.steps };
""",
    )
    assert "Automatic pasting still needs a check" in result["state"]
    assert 'data-action="setup-restart"' in result["state"]
    assert result["proof"] is None and result["progress"] == []
