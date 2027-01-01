"""Settings, Meetings: "Transcribe meetings with", a speech model for meetings apart from
dictation's (Whisper on the GPU for quick dictation, Parakeet for meetings, say). Used while a
meeting records, when it is saved and when it is transcribed again; voice notes keep
dictation's. Every model here is a fake."""

from __future__ import annotations

import threading
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest
from mac_keyboard import eventually
from test_pickers import V2, V3, _have, _resolve
from test_service import FakeTranscriber, service
from test_web_app import NODE, SPEECH, run_page

from talkies import daemon, notefile
from talkies.config import DEFAULT_CONFIG, TranscriptionConfig, load_config, save_setting
from talkies.live import speech_finder

SMALL = "whisper:small.en"


class Engine(FakeTranscriber):
    """A transcriber made for a configuration, saying which model transcribed what."""

    made: list[Engine] = []

    def __init__(self, config) -> None:
        self.config = SimpleNamespace(model=_resolve(config), language=config.language)
        self.loaded = False
        self.closed = False
        self.heard: list[str] = []
        Engine.made.append(self)

    def load(self) -> None:
        self.loaded = True

    def close(self) -> None:
        self.closed = True

    def transcribe(self, path: Path):
        self.load()
        self.heard.append(path.name)
        return f"heard by {self.config.model}", {"model": self.config.model, "backend": "cpu"}


def _service(tmp_path: Path, monkeypatch, *have: str, dictation: str = SMALL):
    """Dictation on Whisper small.en; v3 and v2 downloaded unless ``have`` says otherwise."""

    _have(monkeypatch, *(have or (V3, V2, "small.en")))
    Engine.made = []
    monkeypatch.setattr(daemon, "resolve_model", _resolve)
    monkeypatch.setattr(daemon, "make_transcriber", lambda config, **_: Engine(config))
    monkeypatch.setattr(daemon, "publish", lambda _event: None)
    notices: list[tuple] = []
    monkeypatch.setattr(daemon, "notify", lambda *args, **_: notices.append(args))
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(daemon, "notify", lambda *args, **_: notices.append(args))
    instance.config.transcription.model = dictation
    instance.transcriber = Engine(instance.config.transcription)
    instance.transcriber.loaded = True
    instance._built_for = instance._speech_key()
    monkeypatch.setattr(instance, "warm_model_in_background", lambda: None)
    Engine.made = []  # dictation's, made above, is not counted
    return instance, notices


def _set(instance, key: str, value) -> dict:
    return instance.handle({"command": "set_option", "key": key, "value": value})


def _record(instance, mode: str) -> dict:
    instance.handle({"command": "start", "mode": mode})
    return instance.handle({"command": "stop"})


def _model(instance, finished: dict) -> str:
    import json

    row = instance.store.get(finished["transcript_id"])
    return json.loads(row["metadata_json"])["model"]


# --- config ---------------------------------------------------------------------------------------


def test_the_meeting_model_round_trips_and_is_empty_by_default(tmp_path: Path) -> None:
    assert TranscriptionConfig().meeting_model == ""
    assert tomllib.loads(DEFAULT_CONFIG)["transcription"]["meeting_model"] == ""
    path = tmp_path / "config.toml"
    path.write_text(DEFAULT_CONFIG)
    save_setting("transcription", "meeting_model", V3, path)
    assert load_config(path).transcription.meeting_model == V3
    assert load_config(path).transcription.model == "auto"  # dictation's is left alone
    # A file from before the setting: meetings use dictation's model, as they did.
    old = tmp_path / "old.toml"
    old.write_text('[transcription]\nmodel = "whisper:small.en"\n')
    assert load_config(old).transcription.meeting_model == ""


def test_speech_is_looked_for_by_the_model_that_has_the_meeting(monkeypatch) -> None:
    """In its own process. What a meeting was given at its start follows a model that fails."""

    monkeypatch.setattr("talkies.live.find_speech", lambda *_: pytest.fail("loaded here"))
    monkeypatch.setattr("talkies.chunks.speech_chances", lambda _: pytest.fail("loaded here"))

    class Asked:
        def __init__(self, name: str) -> None:
            self.config, self.fails = SimpleNamespace(model=name), False

        def load(self) -> None:
            if self.fails:
                raise RuntimeError("no runtime")

        def close(self) -> None: ...

        def speech(self, _samples, _rate):
            return self.config.model

        def speech_chances(self, _samples):
            return self.config.model

    own, dictation = Asked(V3), Asked("small.en")
    engine = daemon.MeetingEngine(own, lambda: dictation)
    speech, chances = speech_finder(engine), engine.speech_chances
    assert speech([], 16000) == chances([]) == V3
    own.fails = True
    assert speech([], 16000) == chances([]) == "small.en"


def test_settings_saves_the_choice_to_config_toml(tmp_path: Path, monkeypatch) -> None:
    instance, _notices = _service(tmp_path, monkeypatch)
    assert _set(instance, "meeting_model", V3) == {
        "ok": True,
        "key": "meeting_model",
        "value": V3,
        "pending": False,
    }
    assert load_config().transcription.meeting_model == V3
    assert _set(instance, "meeting_model", "")["ok"] is True
    assert load_config().transcription.meeting_model == ""


def test_choices_that_dont_run_here_or_dont_know_the_language_are_refused(
    tmp_path: Path, monkeypatch
) -> None:
    instance, _notices = _service(tmp_path, monkeypatch)
    assert "Not a speech model" in _set(instance, "meeting_model", "whisper:huge")["error"]
    assert "Not a speech model" in _set(instance, "meeting_model", "auto")["error"]
    assert "name" in _set(instance, "meeting_model", 3)["error"]
    instance.config.transcription.language = "de"
    assert _set(instance, "meeting_model", V2)["error"] == (
        "Parakeet v2 doesn’t know German: choose another language first"
    )
    assert instance.config.transcription.meeting_model == ""


# --- which model transcribes what -----------------------------------------------------------------


def test_meetings_use_the_meeting_model_and_dictation_and_notes_dont(
    tmp_path: Path, monkeypatch
) -> None:
    instance, notices = _service(tmp_path, monkeypatch)
    dictation = instance.transcriber
    _set(instance, "meeting_model", V3)
    assert Engine.made == []  # nothing made, nor loaded, until a meeting needs it
    meeting = _record(instance, "meeting")
    assert _model(instance, meeting) == V3
    assert _model(instance, _record(instance, "dictation")) == "small.en"
    assert _model(instance, _record(instance, "note")) == "small.en"
    assert instance.transcriber is dictation and len(dictation.heard) == 2
    parakeet = instance._meeting[1]._engine
    assert parakeet.heard and parakeet.loaded  # loaded by the meeting, and kept for the next
    assert _model(instance, _record(instance, "meeting")) == V3
    assert len(Engine.made) == 1  # the same one again
    assert notices and not any("dictation’s model" in str(args) for args in notices)
    # The Markdown note says which model it was.
    note = Path(meeting["note_path"]).read_text()
    assert f"{notefile.MODEL_FACT}Parakeet v3\n" in note
    assert note.index(notefile.MODEL_FACT) < note.index(notefile.TRANSCRIPT_MARKER)


def test_live_transcription_of_a_meeting_uses_the_meeting_model(
    tmp_path: Path, monkeypatch
) -> None:
    instance, _notices = _service(tmp_path, monkeypatch)
    instance.config.behavior.dictation_text = "pieces"  # what is replaced below hears both
    _set(instance, "meeting_model", V3)
    started: list = []
    previews: list = []
    meeting_cuts: list[bool] = []

    class Live:
        def __init__(
            self,
            _path,
            transcribe,
            *,
            fill_holes=None,
            by_channel=False,
            adaptive_channels=False,
            preview=None,
            poll_seconds=2.0,
            tries=None,
            speech=None,
            meeting=False,
        ) -> None:
            meeting_cuts.append(meeting)
            transcribe([])  # whose it is shows in who hears it (a dictation's is wrapped)
            started.append(heard.pop())
            if preview:
                preview([])
            previews.append((heard.pop() if preview else None, poll_seconds))

        def start(self) -> None:
            pass

        def cancel(self) -> None:
            pass

    heard: list = []

    def hears(self, _samples, **_options) -> list:
        heard.append(self)
        return [(0.0, 1.0, "words")]

    Engine.transcribe_samples = Engine.transcribe_words = hears
    try:
        monkeypatch.setattr(daemon, "LiveTranscript", Live)
        instance.handle({"command": "start", "mode": "meeting"})
        instance.handle({"command": "cancel"})
        instance.handle({"command": "start", "mode": "dictation"})
        instance.handle({"command": "cancel"})
    finally:
        del Engine.transcribe_samples, Engine.transcribe_words
    assert [engine.config.model for engine in started] == [V3, "small.en"]
    assert previews == [(started[0], 0.25), (None, 2.0)]
    assert meeting_cuts == [True, False]


def test_a_change_during_a_meeting_applies_at_the_next_meeting(tmp_path: Path, monkeypatch) -> None:
    instance, _notices = _service(tmp_path, monkeypatch)
    _set(instance, "meeting_model", V3)
    instance.handle({"command": "start", "mode": "meeting"})
    first = instance.active.transcriber._engine
    answer = _set(instance, "meeting_model", V2)
    assert answer["ok"] is True and answer["pending"] is True  # "It applies at the next meeting"
    assert load_config().transcription.meeting_model == V2
    finished = instance.handle({"command": "stop"})
    assert _model(instance, finished) == V3  # the meeting under way kept its model
    instance.switch_to_downloaded_model(now=0.0)
    assert not first.closed  # nothing replaced it yet
    assert _model(instance, _record(instance, "meeting")) == V2
    instance.switch_to_downloaded_model(now=0.0)
    assert eventually(lambda: first.closed)  # let go once the next meeting had its own


def test_the_same_model_for_both_is_shared_not_loaded_twice(tmp_path: Path, monkeypatch) -> None:
    # A Mac with Parakeet v3 for dictation (Automatic) and chosen for meetings too.
    instance, _notices = _service(tmp_path, monkeypatch, dictation="auto")
    assert instance.transcriber.config.model == V3
    _set(instance, "meeting_model", V3)
    instance.handle({"command": "start", "mode": "meeting"})
    assert instance.active.transcriber is instance.transcriber  # dictation's own
    finished = instance.handle({"command": "stop"})
    assert _model(instance, finished) == V3
    assert instance._meeting is None and Engine.made == []


def test_a_missing_meeting_model_falls_back_to_dictations_with_a_notice(
    tmp_path: Path, monkeypatch
) -> None:
    instance, notices = _service(tmp_path, monkeypatch, V2, "small.en")  # no v3
    monkeypatch.setattr(daemon.speech_model, "approximate_size", lambda _name: 670_480_039)
    assert _set(instance, "meeting_model", V3)["ok"] is True  # saved; the download is offered
    settings = instance.handle({"command": "speech_settings"})
    assert settings["meeting_notice"] == "Parakeet v3 isn’t downloaded"
    assert settings["meeting_needed"] == V3
    finished = _record(instance, "meeting")
    assert _model(instance, finished) == "small.en"
    said = "Parakeet v3 isn’t downloaded, so meetings use Whisper small.en"
    assert ("Transcribing this meeting with dictation’s model", said) in notices
    import json

    row = instance.store.get(finished["transcript_id"])
    assert json.loads(row["metadata_json"])["model_notice"] == said
    assert instance._meeting is None


def test_transcribe_again_uses_the_meeting_model_for_a_meeting_only(
    tmp_path: Path, monkeypatch
) -> None:
    instance, _notices = _service(tmp_path, monkeypatch)
    meeting = _record(instance, "meeting")
    note = _record(instance, "note")
    assert _model(instance, meeting) == "small.en"
    _set(instance, "meeting_model", V3)
    again = instance.handle(
        {"command": "retry_transcript", "transcript_id": meeting["transcript_id"]}
    )
    assert again["ok"] is not False
    assert _model(instance, {"transcript_id": meeting["transcript_id"]}) == V3
    text = Path(meeting["note_path"]).read_text()
    assert f"{notefile.MODEL_FACT}Parakeet v3\n" in text
    assert "Whisper small.en" not in text  # the line replaced, not added again
    instance.handle({"command": "retry_transcript", "transcript_id": note["transcript_id"]})
    assert _model(instance, {"transcript_id": note["transcript_id"]}) == "small.en"


def test_a_meeting_begun_while_another_is_transcribed_again_leaves_its_model(
    tmp_path: Path, monkeypatch
) -> None:
    instance, _notices = _service(tmp_path, monkeypatch)
    _set(instance, "meeting_model", V3)
    meeting = _record(instance, "meeting")
    model = instance._meeting[1]
    engine = model._engine
    transcribe = engine.transcribe
    seen: list[tuple[bool, bool]] = []

    def start() -> None:  # as the window or a detected call does, on a thread of its own
        assert instance.handle({"command": "record_meeting"})["ok"]

    def meanwhile(path: Path):
        _have(monkeypatch, "small.en")  # its files were deleted: the next meeting can't use it
        starting = threading.Thread(target=start)
        starting.start()
        starting.join(10)
        # Set aside, not only not closed yet.
        seen.append((engine.closed, model in instance._retired))
        return transcribe(path)

    engine.transcribe = meanwhile
    instance.handle({"command": "retry_transcript", "transcript_id": meeting["transcript_id"]})
    assert seen == [(False, True)]
    assert instance.active.transcriber is instance.transcriber
    instance.handle({"command": "stop"})
    instance.switch_to_downloaded_model(now=0.0)
    assert eventually(lambda: engine.closed)


def test_a_language_the_meeting_model_doesnt_know_puts_meetings_back_on_dictations(
    tmp_path: Path, monkeypatch
) -> None:
    instance, _notices = _service(tmp_path, monkeypatch, dictation="auto")
    _set(instance, "meeting_model", V2)
    answer = _set(instance, "language", "de")
    assert answer["meeting_model"] == ""
    assert load_config().transcription.meeting_model == ""


def test_the_meeting_model_is_downloaded_when_asked(tmp_path: Path, monkeypatch) -> None:
    instance, _notices = _service(tmp_path, monkeypatch, V2, "small.en")
    _set(instance, "meeting_model", V3)
    started: list = []
    monkeypatch.setattr(
        instance.download, "start", lambda name, done: started.append((name, done)) or True
    )
    assert instance.handle({"command": "download_model", "for": "meetings"})["started"] is True
    assert started[0][0] == V3
    assert started[0][1] == instance._meeting_model_downloaded  # loads at the next meeting
    # Home's Download button is still dictation's (small.en is here: nothing to fetch).
    assert instance.handle({"command": "download_model"})["started"] is False


def test_a_loaded_meeting_model_alone_is_released_when_idle(tmp_path: Path, monkeypatch) -> None:
    instance, _notices = _service(tmp_path, monkeypatch)
    _set(instance, "meeting_model", V3)
    _record(instance, "meeting")
    instance.transcriber.loaded = False  # dictation's let go; the meeting's still held
    instance._last_model_activity = 0.0
    timeout = instance.config.transcription.model_idle_timeout_seconds
    assert instance.should_release_model(now=timeout + 1.0)


def test_a_meeting_model_that_cant_load_hands_the_meeting_to_dictations(
    tmp_path: Path, monkeypatch
) -> None:
    instance, notices = _service(tmp_path, monkeypatch)

    class Broken(Engine):
        def load(self) -> None:
            raise RuntimeError("Metal is unavailable")

    made: list = []
    monkeypatch.setattr(
        daemon,
        "make_transcriber",
        lambda config, **kwargs: made.append(kwargs) or Broken(config),
    )
    _set(instance, "meeting_model", V3)
    finished = _record(instance, "meeting")
    assert made == [{}]  # without a Whisper stand-in of its own: no third model
    assert _model(instance, finished) == "small.en"
    said = "Parakeet v3 couldn’t load, so meetings use Whisper small.en"
    import json

    row = instance.store.get(finished["transcript_id"])
    assert json.loads(row["metadata_json"])["model_notice"] == said
    assert ("Transcribed this meeting with dictation’s model", said) in notices
    assert instance.handle({"command": "speech_settings"})["meeting_notice"] == (
        "Parakeet v3 couldn’t load"
    )
    assert _model(instance, _record(instance, "meeting")) == "small.en"  # not tried again
    assert len(made) == 1


def test_sharing_says_so_when_dictations_model_fell_back(tmp_path: Path, monkeypatch) -> None:
    instance, _notices = _service(tmp_path, monkeypatch, dictation="auto")
    _set(instance, "meeting_model", V3)
    instance.transcriber.config.model = "small.en"  # v3 couldn't load; Whisper stands in
    engine, notice = instance._meeting_engine()
    assert engine is instance.transcriber
    assert notice == "Parakeet v3 couldn’t load, so meetings use Whisper small.en"


def test_a_meeting_keeps_dictations_model_it_started_with(tmp_path: Path, monkeypatch) -> None:
    instance, _notices = _service(tmp_path, monkeypatch)
    started_with = instance.transcriber
    instance.handle({"command": "start", "mode": "meeting"})
    instance.transcriber = Engine(TranscriptionConfig(model=V3))  # a download finished
    finished = instance.handle({"command": "stop"})
    assert _model(instance, finished) == "small.en" and started_with.heard


def test_choosing_dictations_model_to_match_meetings_lets_the_meeting_copy_go(
    tmp_path: Path, monkeypatch
) -> None:
    instance, _notices = _service(tmp_path, monkeypatch)
    _set(instance, "meeting_model", V3)
    _record(instance, "meeting")
    meeting = instance._meeting[1]._engine
    _set(instance, "model", V3)
    assert instance._meeting is None
    instance.switch_to_downloaded_model(now=0.0)
    assert eventually(lambda: meeting.closed)  # one v3 in memory, dictation's
    instance.handle({"command": "start", "mode": "meeting"})
    assert instance.active.transcriber is instance.transcriber


def test_compare_is_against_the_model_that_transcribed_the_recording(
    tmp_path: Path, monkeypatch
) -> None:
    instance, _notices = _service(tmp_path, monkeypatch)
    _set(instance, "meeting_model", V3)
    meeting = _record(instance, "meeting")
    refused = instance.handle(
        {"command": "compare_transcript", "transcript_id": meeting["transcript_id"], "model": V3}
    )
    assert refused["ok"] is False and "already" in refused["error"]
    assert instance._meeting is not None  # compare never makes or lets go of it


def test_a_download_for_meetings_says_what_it_is_for_and_refuses_what_cant_run(
    tmp_path: Path, monkeypatch
) -> None:
    instance, _notices = _service(tmp_path, monkeypatch, V2, "small.en")
    assert instance.download_model(meetings=True) == {
        "ok": False,
        "error": "Meetings use the dictation model",
    }
    _set(instance, "meeting_model", V3)
    monkeypatch.setattr(instance.download, "start", lambda _name, _done: True)
    assert instance.download_model(meetings=True)["model_download_for"] == "meetings"
    monkeypatch.setattr(daemon.speech_model, "runs_here", lambda _model: False)
    assert instance.download_model(meetings=True) == {
        "ok": False,
        "error": "Parakeet v3 can’t run on this computer",
    }


def test_the_note_names_a_compared_whisper_without_its_prefix() -> None:
    assert daemon._model_label("whisper:small.en") == "Whisper small.en"
    assert daemon._model_label("small.en") == "Whisper small.en"
    assert daemon._model_label(V3) == "Parakeet v3"


def test_notefile_names_the_model_among_the_facts() -> None:
    note = "# Meeting transcript\n\n- Recorded: x\n- Audio: `a.wav`\n\n## Transcript\n\nhi\n"
    once = notefile.with_model(note, "Whisper small.en")
    assert once == (
        "# Meeting transcript\n\n- Recorded: x\n- Audio: `a.wav`\n"
        "- Transcribed with: Whisper small.en\n\n## Transcript\n\nhi\n"
    )
    assert notefile.with_model(once, "Parakeet v3") == once.replace(
        "Whisper small.en", "Parakeet v3"
    )
    bare = "# Meeting transcript\n\n## Transcript\n\nhi\n"
    assert notefile.with_model(bare, "Parakeet v3") == bare  # the user took the facts out
    # A line like it further up, outside the facts (an example in the user's code block).
    mine = "# Meeting\n\nMy intro\n\n```\n- Transcribed with: X\n```\n\n## Transcript\n\nhi\n"
    assert notefile.with_model(mine, "Parakeet v3") == mine


# --- the window -----------------------------------------------------------------------------------

needs_node = pytest.mark.skipif(NODE is None, reason="node runs the window's script")

MEETINGS = """
speech = { ...speech, in_use: "small.en", meeting_model: "", meeting_needed: null,
  meeting_notice: null,
  meeting_models: [
    { value: "", label: "Same as dictation", description: "The speech model above",
      downloaded: true, size: null, speaks: true },
    { value: "parakeet-tdt-0.6b-v3", label: "Parakeet v3",
      description: "Most accurate, 25 European languages", downloaded: false,
      size: 670480039, speaks: true },
    { value: "parakeet-tdt-0.6b-v2", label: "Parakeet v2",
      description: "English only, the default before v3", downloaded: true,
      size: 661191781, speaks: true },
  ] };
H.routes["/api/options"] = ({ body }) => {
  speech = { ...speech, [body.key]: body.value };
  const pending = body.value === "parakeet-tdt-0.6b-v2";
  return { ok: true, settings: { replacements: [], snippets: [], pending } };
};
const heads = () => [...page().matchAll(/<h2>([^<]*)<\\/h2>/g)].map((m) => m[1]);
"""


@needs_node
def test_settings_meetings_offers_the_model_for_meetings(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SPEECH
        + MEETINGS
        + """
go("settings");
await H.advance(0);
const at = page().indexOf("<h2>Meetings</h2>");
const row = page().indexOf("Transcribe meetings with");
const before = options("meeting-model");
pick("meeting-model", "parakeet-tdt-0.6b-v2");
await H.advance(0);
const toast = nodes.toast.textContent;
pick("meeting-model", "parakeet-tdt-0.6b-v3");
await H.advance(0);
const asked = page().includes("Parakeet v3 isn’t downloaded yet (670 MB).");
const sentBefore = H.sent("/api/options").length;
await click({ action: "speech-confirm" });
await H.advance(0);
return { under: at > 0 && row > at, before, toast, asked, sentBefore,
  sent: H.sent("/api/options").map((r) => r.body),
  downloads: H.sent("/api/model/download").map((r) => r.body),
  transcription: options("speech-model").length };
""",
    )
    assert result["under"] is True
    assert result["before"] == [
        ["", "Same as dictation (Whisper small.en)", True, False],
        ["parakeet-tdt-0.6b-v3", "Parakeet v3 (not downloaded, 670 MB)", False, False],
        ["parakeet-tdt-0.6b-v2", "Parakeet v2", False, False],
    ]
    assert result["toast"] == "Saved. It applies at the next meeting"
    assert result["asked"] is True
    assert result["sentBefore"] == 1  # nothing saved until the click
    assert result["sent"] == [
        {"key": "meeting_model", "value": "parakeet-tdt-0.6b-v2"},
        {"key": "meeting_model", "value": "parakeet-tdt-0.6b-v3"},
    ]
    assert result["downloads"] == [{"for": "meetings"}]
    assert result["transcription"] == 3  # dictation's picker is as it was


@needs_node
def test_settings_says_when_meetings_fall_back_and_offers_the_download(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SPEECH
        + MEETINGS
        + """
speech = { ...speech, meeting_model: "parakeet-tdt-0.6b-v3",
  meeting_needed: "parakeet-tdt-0.6b-v3", meeting_notice: "Parakeet v3 isn’t downloaded" };
go("settings");
await H.advance(0);
const said = page().includes("Parakeet v3 isn’t downloaded, so meetings use Whisper small.en.");
const offered = page().includes('data-action="meeting-model-download">Download<');
await click({ action: "meeting-model-download" });
await H.advance(0);
return { said, offered, downloads: H.sent("/api/model/download").map((r) => r.body) };
""",
    )
    assert result == {"said": True, "offered": True, "downloads": [{"for": "meetings"}]}


@needs_node
def test_a_download_for_meetings_shows_under_meetings_only(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SPEECH
        + MEETINGS
        + """
speech = { ...speech, meeting_model: "parakeet-tdt-0.6b-v3",
  meeting_needed: "parakeet-tdt-0.6b-v3", meeting_notice: "Parakeet v3 isn’t downloaded" };
const download = { state: "downloading", model: "parakeet-tdt-0.6b-v3", done: 100000000,
  total: 670480039, percent: 15 };
H.routes["/api/health"] = () => ({ ok: true, service: { ok: true, state: "idle",
  model: "small.en", model_ready: false, model_needed: "small.en", model_download: download,
  model_download_for: "meetings" } });
await loadHealth();
go("settings");
await H.advance(0);
const settingsPage = page();
const meetingsAt = settingsPage.indexOf("<h2>Meetings</h2>");
const bar = settingsPage.indexOf("Downloading Parakeet v3");
pick("meeting-model", "parakeet-tdt-0.6b-v2");
await H.advance(0);
const bars = (settingsPage.match(/Downloading Parakeet v3/g) || []).length;
// Home's Download step is dictation's: it offers its own download, not the meetings' progress.
const home = modelStep(S.service, false);
const dictation = modelStep({ ...S.service, model_download_for: "dictation" }, false);
return { under: bar > meetingsAt && meetingsAt > 0, bars, home: home.includes("15%"),
  dictation: dictation.includes("15%") };
""",
    )
    assert result == {"under": True, "bars": 1, "home": False, "dictation": True}


@needs_node
def test_a_meeting_choice_waiting_for_its_download_asks_once(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SPEECH
        + MEETINGS
        + """
go("settings");
await H.advance(0);
pick("meeting-model", "parakeet-tdt-0.6b-v3");
await H.advance(0);
return { asks: (page().match(/data-action="speech-confirm"/g) || []).length };
""",
    )
    assert result == {"asks": 1}


def test_settings_says_which_models_leave_a_line_of_two_speakers_whole(monkeypatch) -> None:
    from talkies import parakeet, speech_model, transcriber

    def notes(**about) -> dict[str, str]:
        config = TranscriptionConfig(**about)
        choices = speech_model.meeting_model_choices(config)
        return {choice["value"]: choice.get("note", "") for choice in choices}

    monkeypatch.setattr(parakeet, "runtime_installed", lambda: True)
    monkeypatch.setattr(transcriber, "nvidia_gpu", lambda _config: False)
    plain = notes()
    assert plain[""] == "" == plain[parakeet.DEFAULT]
    assert "Parakeet can" in notes(model="whisper:small.en")[""]
    # English on an NVIDIA GPU: dictation, and so meetings, go to Whisper.
    monkeypatch.setattr(transcriber, "nvidia_gpu", lambda _config: True)
    monkeypatch.setattr(transcriber, "room_for_accurate", lambda: True)
    gpu = notes()
    assert "Whisper can’t split a line" in gpu[""] and gpu[parakeet.DEFAULT] == ""
    # Nor does it name Parakeet for a language it doesn't know.
    hindi = notes(model="whisper:small", language="hi")[""]
    assert "can’t split a line" in hindi and "Parakeet" not in hindi


@needs_node
def test_settings_shows_the_limit_of_the_model_chosen_for_meetings(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SPEECH
        + MEETINGS
        + """
speech.meeting_models[0].note = "Whisper can’t split a line";
go("settings");
await H.advance(0);
const told = page().includes("use the dictation model. Whisper can’t split a line");
pick("meeting-model", "parakeet-tdt-0.6b-v2");
await H.advance(0);
return { told };
""",
    )
    assert result == {"told": True}
