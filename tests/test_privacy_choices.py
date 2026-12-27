"""What the window promises about accounts, meeting notice, deletion and saved voices."""

from pathlib import Path

from test_web_app import run_page

from talkies.store import TranscriptStore


def test_forgetting_a_person_uses_the_same_unicode_names_as_recognition(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "h.sqlite3")
    for n, name in enumerate(("LÉA", "Léa", "Lea")):
        meeting = store.save(mode="meeting", text="x", audio_path=None, note_path=None, metadata={})
        store.remember_voice(
            name=name,
            transcript_id=meeting,
            voice="them-1",
            seconds=40,
            embedding=[1.0, 0.0],
            source="named",
        )
        if n == 0:
            discarded = meeting
            store.set_status(meeting, "cancelled")
    assert store.forget_person(" léa ") == 2
    store.set_status(discarded, "saved")
    assert [s["name"] for s in store.voice_samples()] == ["Lea"]


def test_help_distinguishes_local_use_from_optional_accounts(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const account = helpCommands().find(c => c.id === "help account");
S.help.open = "account";
return { labels: account?.also, html: helpQuestions() };
""",
    )
    assert {"login", "sign up", "signup", "sign in"} <= set(result["labels"])
    assert "No Talkies account" in result["html"] and "Codex" in result["html"]
    assert 'data-setting="notes_provider"' in result["html"]


def test_retention_help_says_what_expires_and_what_survives(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
S.settings = null;
const unavailable = keepSentence();
S.settings = { retention: { words: 7, days: 30, preset: "custom", voices: false,
  audio: { dictation: null, note: 14, meeting: 0 } } };
S.help.open = "kept";
return { unavailable, help: helpQuestions(), choices: keepChoices(), row: keepRow()[0],
  note: keepNote(S.settings.retention) };
""",
    )
    assert "until you delete" not in result["unavailable"]
    assert "1 week" in result["help"] and "folder" in result["help"]
    assert "Voice note audio" in result["help"] and "2 weeks" in result["help"]
    assert "Meeting audio stays" in result["help"]
    assert "try again" in result["help"] and "delete it for good" in result["help"]
    assert "1 week" in result["note"] and "folder" in result["note"]
    for html in (result["choices"], result["row"]):
        assert "All text" not in html and "Everything" not in html


def test_record_button_warns_about_notice_even_after_meeting_setup(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
go("meetings");
await H.advance(0);
S.settings = { options: { meeting_detection: "off" } };
S.live = { active: false };
updateMeetings();
return region("mtg-cap").textContent;
""",
    )
    assert "doesn’t notify" in result and "before recording" in result
    assert "watches for" not in result


def test_voice_and_provider_explanations_include_limits(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const off = privacyNote({switches: { never_send: true }});
const on = privacyNote({switches: {}, notes_provider: "codex-cli"});
S.help.open = "voice-memory";
return { off, on, help: helpQuestions() };
""",
    )
    assert "paste" in result["off"] and "nothing leaves" not in result["off"]
    assert "OpenAI" in result["on"] and "chat" in result["on"]
    assert "voiceprint" in result["help"] and "Forget voice" in result["help"]
    assert 'data-setting="remember_voices"' in result["help"]


def test_custom_retention_shows_voice_memory_and_nonstandard_audio_expiry(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const on = keepNote({ preset: "custom", voices: true });
const off = keepNote({ preset: "custom", voices: false });
S.settings = { retention: { preset: "audio_days", words: 7, days: 17, voices: true } };
return { on, off, row: keepRow()[0] };
""",
    )
    assert "Voice memory is on" in result["on"] and "permission" in result["on"]
    assert "Voice memory is off" in result["off"]
    assert "All text" not in result["row"]
    assert "Keep audio for 17 days" in result["row"]


def test_voice_memory_is_an_independent_setup_choice_and_skipping_does_not_enable_it(
    tmp_path: Path,
) -> None:
    from test_web_setup import SETUP

    result = run_page(
        tmp_path,
        SETUP
        + """
kept.voices = false;
const settings = H.routes["/api/settings"];
H.routes["/api/settings"] = () => ({...settings(), settings: {...settings().settings,
  switches: { remember_voices: false } }});
await open();
await step("keep");
const choices = part("step-main");
await click({ action: "setup-leave" });
return { choices, options: H.sent("/api/options").map(r => r.body),
  memory: S.settings.switches.remember_voices };
""",
    )
    assert 'data-key="remember_voices"' in result["choices"]
    assert 'aria-checked="false"' in result["choices"]
    assert "Off by default" in result["choices"] and "permission" in result["choices"]
    assert "Turn off voice memory" not in result["choices"]
    assert "Voice memory is a separate choice" in result["choices"]
    assert result["options"] == [] and result["memory"] is False


def test_forgetting_your_voice_requires_confirmation_and_reloads_the_independent_switch(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        """
let remember = true;
let own = {samples: 1, seconds: 40};
H.routes["/api/people"] = () => ({ok: true, remember, your_voice: own, people: []});
H.routes["/api/people/forget-own"] = () => {
  remember = false;
  own = {samples: 0, seconds: 0};
  return {ok: true, remember, your_voice: own, people: []};
};
H.routes["/api/settings"] = () => ({ok: true, settings: { switches: {remember_voices: remember}}});
await loadSettings();
await loadPeople();
const press = (action) => onClick({ target: {closest: (selector) =>
  selector === "[data-action]" ? {dataset: {action}} : null }});
const before = peopleGroup()[1].join("");
await press("forget-own");
const confirmation = peopleGroup()[1].join("");
const sentBefore = H.sent("/api/people/forget-own").length;
await press("forget-own-no");
const cancelled = H.sent("/api/people/forget-own").length;
await press("forget-own");
await press("forget-own-yes");
return {before, confirmation, sentBefore, cancelled, sent: H.sent("/api/people/forget-own").length,
  memory: S.settings.switches.remember_voices, samples: S.yourVoice.samples};
""",
    )
    assert "Your voice profile" in result["before"] and "40" in result["before"]
    assert "turn off voice memory" in result["confirmation"]
    assert "stops it being learned again" in result["confirmation"]
    assert result["sentBefore"] == result["cancelled"] == 0
    assert result["sent"] == 1 and result["memory"] is False and result["samples"] == 0
