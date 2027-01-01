"""Starting in a window asks for this meeting. Automatic recording is a separate decision."""

from pathlib import Path

import pytest
from test_web_app import MEETING, run_page

RECORD = """
let settings = { switches: { keep_meeting_audio: true, remember_voices: false },
  options: { meeting_detection: "notify", always_record: "", system_audio_app: "",
    meeting_audio_retention_days: 7 },
  retention: { audio: { meeting: 7 }, voices: false } };
H.routes["/api/settings"] = () => ({ ok: true, settings });
S.settings = settings;
const recorded = () => H.sent("/api/meeting/start").length;
const notice = () => recordSheet.querySelector('[data-record="notice"]');
const cancel = () => recordSheet.close();
const recordAction = async (record) => {
  const target = { closest: () => ({ dataset: { record } }) };
  for (const callback of recordSheet.listeners.click) await callback({ target });
};
"""


@pytest.mark.parametrize("entry", ["click", "command"])
@pytest.mark.parametrize("platform", ["MacIntel", "Linux x86_64"])
def test_each_window_start_waits_for_this_meetings_confirmation(
    tmp_path: Path, entry: str, platform: str
) -> None:
    skin = "mac" if platform == "MacIntel" else "gnome"
    result = run_page(
        tmp_path,
        MEETING
        + RECORD
        + f'const entry = "{entry}"; root.dataset.skin = "{skin}";'
        + """
if (entry === "click") await click({ action: "mtg-start" });
else await startMeeting();
const before = { open: recordSheet.open, recorded: recorded(), html: recordSheet.innerHTML };
cancel();
const cancelled = { open: recordSheet.open, recorded: recorded() };
await click({ action: "mtg-start" });
await confirmRecordConsent();
await click({ action: "mtg-start" });
return { before, cancelled, after: { recorded: recorded(), open: recordSheet.open } };
""",
    )
    assert result["before"]["open"] is True
    assert result["before"]["recorded"] == 0
    for text in (
        "Before recording this meeting",
        "does not notify other participants or collect their consent",
        "Meeting audio is kept for 1 week",
        "Meeting text stays until you delete it",
        "all of this Mac’s sound" if platform == "MacIntel" else "computer playback",
        "I have permission — start recording",
    ):
        assert text in result["before"]["html"]
    assert result["cancelled"] == {"open": False, "recorded": 0}
    assert result["after"] == {"recorded": 1, "open": True}


def test_edited_participant_notice_is_copied_without_starting(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        RECORD
        + """
const copies = [];
navigator.clipboard = { writeText: async (text) => copies.push(text) };
await openRecordConsent();
notice().value = "I’d like to record for the project team. We delete it in a week. Do you agree?";
await recordAction("copy");
return { copies, recorded: recorded(), open: recordSheet.open,
  notice: notice().value, toast: nodes.toast.textContent };
""",
    )
    assert result["copies"] == [result["notice"]]
    assert "project team" in result["copies"][0]
    assert result["recorded"] == 0 and result["open"] is True
    assert "Tell participants before recording" in result["toast"]


@pytest.mark.parametrize("failure", ["settings", "start"])
def test_a_failure_keeps_the_notice_for_retry(tmp_path: Path, failure: str) -> None:
    result = run_page(
        tmp_path,
        RECORD
        + f'const failure = "{failure}";'
        + """
await openRecordConsent();
notice().value = "Only the project team can see it.";
let refused = true;
H.routes[failure === "settings" ? "/api/settings" : "/api/meeting/start"] = () =>
  refused ? { ok: false, error: "Temporarily unavailable" } : { ok: true, settings };
await confirmRecordConsent();
const failed = { open: recordSheet.open, notice: notice().value, html: recordSheet.innerHTML };
refused = false;
await confirmRecordConsent();
return { failed, open: recordSheet.open, sends: recorded() };
""",
    )
    assert result["failed"]["open"] is True
    assert result["failed"]["notice"] == "Only the project team can see it."
    assert "Temporarily unavailable" in result["failed"]["html"]
    assert result["open"] is False
    assert result["sends"] == (1 if failure == "settings" else 2)


def test_changed_settings_require_another_confirmation(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        RECORD
        + """
await openRecordConsent();
settings = { ...settings, options: { ...settings.options, system_audio_app: "us.zoom.xos" },
  retention: { ...settings.retention, audio: { meeting: null } } };
await confirmRecordConsent();
const changed = { recorded: recorded(), html: recordSheet.innerHTML };
await confirmRecordConsent();
return { changed, recorded: recorded() };
""",
    )
    assert result["changed"]["recorded"] == 0
    for text in ("recording settings changed", "us.zoom.xos", "Audio is removed", "kept for retry"):
        assert text in result["changed"]["html"]
    assert result["recorded"] == 1


def test_duplicate_confirmation_sends_one_start(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        RECORD
        + """
await openRecordConsent();
let finish;
H.routes["/api/meeting/start"] = () => new Promise((resolve) => { finish = resolve; });
const first = confirmRecordConsent();
await H.advance(0);
await confirmRecordConsent();
let blockedEscape = false;
for (const callback of recordSheet.listeners.cancel)
  callback({ preventDefault: () => { blockedEscape = true; } });
const waiting = { recorded: recorded(), html: recordSheet.innerHTML, blockedEscape };
finish({ ok: true });
await first;
return { waiting, recorded: recorded(), open: recordSheet.open };
""",
    )
    assert result["waiting"]["recorded"] == 1
    assert result["waiting"]["blockedEscape"] is True
    assert 'data-record="confirm" disabled' in result["waiting"]["html"]
    assert result["recorded"] == 1 and result["open"] is False


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("meeting_detection", "auto"),
        ("meeting_detection", "calendar"),
        ("meeting_detection", "zoom_meet"),
        ("always_record", "Zoom, Teams"),
    ],
)
def test_enabling_unattended_recording_waits_for_separate_confirmation(
    tmp_path: Path, key: str, value: str
) -> None:
    result = run_page(
        tmp_path,
        RECORD
        + f'const key = "{key}", value = "{value}";'
        + """
H.routes["/api/options"] = ({ body }) => ({ ok: true, settings: {
  ...settings, options: { ...settings.options, [body.key]: body.value } } });
await setValue(key, value);
const before = { sent: H.sent("/api/options").length, html: recordSheet.innerHTML };
cancel();
const cancelled = H.sent("/api/options").length;
await setValue(key, value);
await confirmRecordConsent();
return { before, cancelled, recorded: recorded(), sent: H.sent("/api/options").map((r) => r.body) };
""",
    )
    assert result["before"]["sent"] == 0 and result["cancelled"] == 0
    for text in ("Allow automatic recording?", "without asking each time", "before each recording"):
        assert text in result["before"]["html"]
    assert result["sent"] == [{"key": key, "value": value}]
    assert result["recorded"] == 0


def test_turning_automatic_recording_off_saves_immediately(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        RECORD
        + """
settings.options.meeting_detection = "auto";
await setValue("meeting_detection", "notify");
await setValue("always_record", "");
return { open: Boolean(recordSheet.open), sent: H.sent("/api/options").map((r) => r.body) };
""",
    )
    assert result == {
        "open": False,
        "sent": [
            {"key": "meeting_detection", "value": "notify"},
            {"key": "always_record", "value": ""},
        ],
    }


def test_settings_timeout_does_not_start_and_can_be_retried(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        RECORD
        + """
H.routes["/api/settings"] = () => new Promise(() => {});
const opening = openRecordConsent();
await H.advance(9000);
await opening;
const failed = { html: recordSheet.innerHTML, recorded: recorded() };
H.routes["/api/settings"] = () => ({ ok: true, settings });
await loadRecordConsent();
return { failed, ready: recordSheet.innerHTML, recorded: recorded() };
""",
    )
    assert result["failed"]["recorded"] == result["recorded"] == 0
    assert "Talkies isn’t answering" in result["failed"]["html"]
    assert 'data-record="confirm" disabled' in result["failed"]["html"]
    assert 'data-record="confirm" disabled' not in result["ready"]


def test_escape_and_modal_keys_do_not_start_or_reach_the_page(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        RECORD
        + """
await openRecordConsent();
let stopped = 0, cancelled = 0;
keyForSheet({ target: nodes.page, stopPropagation: () => stopped++ });
for (const callback of recordSheet.listeners.keydown)
  callback({ key: "Enter", stopPropagation: () => stopped++ });
for (const callback of recordSheet.listeners.cancel)
  callback({ preventDefault: () => cancelled++ });
cancel();
return { stopped, cancelled, recorded: recorded(), open: recordSheet.open };
""",
    )
    assert result == {"stopped": 2, "cancelled": 0, "recorded": 0, "open": False}


@pytest.mark.parametrize("automatic", [False, True])
def test_a_stalled_confirmation_restores_controls_and_preserves_the_notice(
    tmp_path: Path, automatic: bool
) -> None:
    result = run_page(
        tmp_path,
        RECORD
        + f"const automatic = {str(automatic).lower()};"
        + """
const option = automatic ? { key: "meeting_detection", value: "auto", was: "notify" } : null;
await openRecordConsent(option);
notice().value = "The team will get a transcript tomorrow.";
H.routes[automatic ? "/api/options" : "/api/meeting/start"] = () => new Promise(() => {});
const saving = confirmRecordConsent();
await H.advance(9000);
await saving;
return { open: recordSheet.open, html: recordSheet.innerHTML, notice: notice().value,
  sends: H.sent(automatic ? "/api/options" : "/api/meeting/start").length };
""",
    )
    assert result["open"] is True and result["sends"] == 1
    assert ("Talkies isn’t answering" if automatic else "didn’t show an active meeting") in result[
        "html"
    ]
    assert 'data-record="confirm" disabled' not in result["html"]
    assert result["notice"] == "The team will get a transcript tomorrow."


def test_default_notice_refreshes_with_changed_source_retention_and_voice_memory(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        RECORD
        + """
await openRecordConsent();
const before = notice().value;
settings = { ...settings, options: { ...settings.options, system_audio_app: "us.zoom.xos" },
  switches: { ...settings.switches, remember_voices: true },
  retention: { ...settings.retention, audio: { meeting: null } } };
await confirmRecordConsent();
return { before, after: notice().value, recorded: recorded() };
""",
    )
    assert "1 week" in result["before"]
    assert "1 week" not in result["after"]
    for text in ("us.zoom.xos", "Audio is removed", "voiceprints", "later meetings"):
        assert text in result["after"]
    assert result["recorded"] == 0


def test_an_edited_notice_must_be_updated_after_recording_settings_change(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        RECORD
        + """
await openRecordConsent();
notice().value = "Just the team, retained for one week.";
settings = { ...settings, retention: { ...settings.retention, audio: { meeting: 30 } } };
await confirmRecordConsent();
const changed = { html: recordSheet.innerHTML, notice: notice().value };
await confirmRecordConsent();
const blocked = recorded();
await recordAction("reset");
const reset = notice().value;
await confirmRecordConsent();
return { changed, blocked, reset, recorded: recorded() };
""",
    )
    assert result["changed"]["notice"] == "Just the team, retained for one week."
    assert "Your edited notice describes earlier settings" in result["changed"]["html"]
    assert 'data-record="confirm" disabled' in result["changed"]["html"]
    assert result["blocked"] == 0
    assert "1 month" in result["reset"]
    assert result["recorded"] == 1


@pytest.mark.parametrize("live_answer", ["active", "unavailable"])
def test_a_lost_start_response_checks_status_and_never_repeats_the_start(
    tmp_path: Path, live_answer: str
) -> None:
    result = run_page(
        tmp_path,
        RECORD
        + f'const liveAnswer = "{live_answer}";'
        + """
await openRecordConsent();
H.routes["/api/meeting/start"] = () => new Promise(() => {});
H.routes["/api/live"] = () => liveAnswer === "active"
  ? { ok: true, active: true, mode: "meeting", started_at: "A", segments: [] }
  : { ok: false, error: "Cannot read the live status" };
const confirming = confirmRecordConsent();
await H.advance(9000);
await confirming;
const checked = { open: recordSheet.open, html: recordSheet.innerHTML, sends: recorded() };
if (liveAnswer === "unavailable") await confirmRecordConsent();
return { checked, sends: recorded(), live: S.live, toast: nodes.toast.textContent };
""",
    )
    assert result["checked"]["sends"] == result["sends"] == 1
    if live_answer == "active":
        assert result["checked"]["open"] is False
        assert result["live"]["active"] is True
        assert "meeting is recording" in result["toast"]
    else:
        assert result["checked"]["open"] is True
        assert "recording status is unavailable" in result["checked"]["html"]
        assert "Check recording status" in result["checked"]["html"]


def test_cancelling_an_automatic_setting_discards_the_unconfirmed_text(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        RECORD
        + """
S.optDraft.always_record = "Zoom";
await setValue("always_record", "Zoom");
cancel();
return { draft: S.optDraft.always_record ?? null,
  saved: S.settings.options.always_record, sends: H.sent("/api/options").length };
""",
    )
    assert result == {"draft": None, "saved": "", "sends": 0}


def test_changed_spoken_prompts_are_disclosed_before_confirmation(tmp_path):
    result = run_page(
        tmp_path,
        MEETING
        + RECORD
        + """
await startMeeting();
const before = recordSheet.innerHTML;
settings.switches.meeting_prompts = true;
await confirmRecordConsent();
return { before, after: recordSheet.innerHTML, recorded: recorded() };
""",
    )
    assert "Spoken prompts are on" not in result["before"]
    assert "Spoken prompts are on" in result["after"]
    assert "does not notify other participants" in result["after"]
    assert result["recorded"] == 0


@pytest.mark.parametrize(
    ("more", "said"),
    [
        ('notes_provider: "local"', "Talkies writes the notes on my computer too."),
        (
            'notes_provider: "claude-cli", '
            'notes_providers: [{ id: "claude-cli", name: "Claude Code" }]',
            "If I ask for written notes, the transcript goes to Claude Code.",
        ),
        (
            'notes_provider: "claude-cli", switches: { ...settings.switches, never_send: true }',
            "Talkies is set to send nothing to other companies.",
        ),
    ],
)
def test_the_notice_says_where_the_words_go(tmp_path: Path, more: str, said: str) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + RECORD
        + f"settings = {{ ...settings, {more} }};"
        + """
await click({ action: "mtg-start" });
return recordConsent.notice;
""",
    )
    assert "It is transcribed on my computer. " + said in result
