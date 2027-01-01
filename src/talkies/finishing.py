"""A recording from the key's release on: stopped, transcribed, cleaned, saved, pasted, said.

``finish`` is the whole of it, in order, with every way it can end early. Each stage below takes
the recording (``Finish``) and what the stages before it made, and gives back its own result; the
service (daemon.py) keeps the machinery they use: the recorder, the models, the store, the
injector.

Two places decide what a new way of dictating changes. ``CleanupProfile`` (cleanup.py) holds
every choice about the words, a dictation's as its mode has them (modes.py); the stages never
look those up themselves. ``choose_route`` alone says where the text goes.

Order matters here. The text is saved before it is pasted, so a paste that fails loses nothing.
A dictation that can't be saved is pasted all the same, and tried once more after (``save_late``).
The recording is let go (``active.let_go``) once its typed notes are read, and its sidecar
is deleted last: a quit before then still finds what the recording was set to. An exception from
any stage reaches ``TalkiesService.stop``, which keeps the audio in History.
"""

from __future__ import annotations

import contextlib
import logging
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import (
    cues,
    edits,
    heard,
    hearing,
    landing,
    modes,
    nano,
    outbound,
    own_words,
    place,
    questions,
    return_key,
    second_try,
    shortfall,
    typed,
    unheard,
    voice_route,
    while_talking,
)
from .audio import NothingRecorded
from .cleanup import CleanupProfile
from .edit_guard import KEPT
from .injector import (
    COPIED_MEANWHILE,
    FIELD_CHANGED,
    FOCUS_CHANGED,
    PARTLY_COPIED,
    PARTLY_PASTED,
    PASTE_UNCERTAIN,
    AccessibilityRequired,
    Destination,
    InjectionError,
    NewerBeganThere,
    NotWhereStarted,
)
from .platform import disk_full
from .project_words import ProjectWords
from .recording import (
    DISK_FULL,
    MIC_SILENT,
    SILENCE_CHECK_SECONDS,
    ActiveRecording,
    LastPaste,
    Typed,
    folder_gone,
)
from .store import EMPTY_WAV_BYTES, _wav_seconds, recording_sidecar
from .text import apply_backtrack, apply_snippets, take_submit_command
from .transforms import Rewrite

if TYPE_CHECKING:
    from .daemon import TalkiesService

# The service's own log: a recording's lines read on from "Capture started" there.
LOG = logging.getLogger("talkies.daemon")
NOTHING_HEARD = "Didn’t hear anything"  # the talk key touched: clicks and the room, no speech
WORDS_MISSING = "Words may be missing"  # short: beside Undo there is room for little more
NOT_SENT = "Not sent: press Return"  # "press enter" was said, and the user is to look first

# While something else holds History, a dictation waits this long to be saved before it is pasted,
# and, pasted, this much longer (for each of the two locks a save takes: one is usually all it
# meets). The operation lock is held meanwhile: the next dictation records and stops as ever, but
# is finished after it, so both are short.
SAVE_WAIT_SECONDS = 2.0
SAVE_LATE_SECONDS = 1.0
CANT_SAVE = (sqlite3.Error, OSError)  # locked, a full disk, a folder that can't be written to

# What became of a dictation that isn't in History, where the paste's own error says it is.
UNSAVED = {
    FOCUS_CHANGED: "Not pasted: another app came to the front",
    FIELD_CHANGED: "Not pasted: the selection moved",
    PASTE_UNCERTAIN: "Check it was pasted: you moved just then",
    COPIED_MEANWHILE: "Not pasted: something else was copied just then",
    PARTLY_PASTED: "Only the first part was pasted: you moved just then",
    PARTLY_COPIED: "Only the first part was pasted: something else was copied just then",
}
ALLOW_ACCESSIBILITY = {
    "kind": "error",
    "message": "Allow Accessibility",
    "detail": "Text is on the clipboard",
    "action": "open_permissions",
}

Response = dict[str, Any]  # what stop() answers the CLI, the window and the pill with


@dataclass(slots=True)
class Finish:
    """The recording being finished, and what every stage needs of its surroundings."""

    service: TalkiesService
    active: ActiveRecording
    cancelled: bool  # saved in History, never pasted
    publish: Callable[[dict[str, Any]], None]  # the pill
    notify: Callable[..., None]
    # What Settings said when the key was let go. It may be a while until this one's turn, and
    # a change made meanwhile is for the next recording.
    profile: CleanupProfile = field(init=False)
    pastes: bool = field(init=False)  # dictations are pasted, or only copied
    # Whether its audio stays in History. A cancelled one's does: Undo may want it.
    keeps_audio: bool = field(init=False)
    clock: float = field(default_factory=time.perf_counter)  # when the key was let go
    timing: dict[str, float] = field(default_factory=dict)  # seconds each part took
    queued: bool = False  # another recording was being finished, or a request was under way
    history_out: bool = False  # it couldn't be written to after the paste: not waited for again

    def since_last(self) -> float:
        """Seconds since the key was let go that no part has yet, so the parts add up."""

        return time.perf_counter() - self.clock - sum(self.timing.values())

    def __post_init__(self) -> None:
        behavior = self.service.config.behavior
        self.profile = modes.of_recording(self.active.chosen, self.service.config, self.mode)
        if self.active.question is not None:
            self.profile = questions.answer_profile(self.profile)
        self.pastes = behavior.paste
        self.keeps_audio = (
            self.cancelled
            or {
                "dictation": behavior.keep_dictation_audio,
                "note": behavior.keep_note_audio,
                "meeting": behavior.keep_meeting_audio,
            }[self.mode]
        )

    @property
    def mode(self) -> str:
        return self.active.mode


@dataclass(frozen=True, slots=True)
class Capture:
    """The audio, once the recorder has stopped."""

    path: Path
    recorded: float  # seconds of speaking time, without the transcription that follows
    endings: list[dict[str, Any]]  # inputs that ended before the stop
    missing: dict[str, float] | None = None  # sound that never reached the file (shortfall.py)


@dataclass(frozen=True, slots=True)
class Words:
    """What was said, as it goes from stage to stage."""

    raw: str  # as recognised
    metadata: dict[str, Any]  # the History row's
    text: str = ""  # as cleaned, then as rewritten: what is saved and pasted
    submit: bool = False  # "press enter" ended it, and Return is to follow the paste
    edit_refused: str | None = None  # why a spoken edit was taken as ordinary words
    engine_stats: dict[str, Any] | None = None  # the experimental Nano's counts and times
    named: landing.Named | None = None  # "Type in Slack, ...": the app, and the words for it
    elsewhere: bool = False  # an app was named and not found: Return isn't for this one
    copies: tuple[while_talking.Copied, ...] = ()  # made while it was said
    copied: str = ""  # those, as they stand at the end of ``text``
    cued: tuple[cues.Part, ...] = ()  # what was said for each cue, when two or more have words

    @property
    def said(self) -> str:
        """The text without what was copied: only that is counted, compared and learnt from."""

        return self.text.removesuffix(self.copied)

    @property
    def spoken(self) -> str:
        """The words to clean and paste: as recognised, less the app they were said for."""

        return self.named.text if self.named else self.raw

    def noting(self, **metadata: Any) -> Words:
        return replace(self, metadata={**self.metadata, **metadata})


@dataclass(frozen=True, slots=True)
class Saved:
    """The recording's row in History."""

    transcript_id: int | None  # None: it isn't in History (``unsaved``)
    audio: Path | None  # None: not kept
    note: Path | None  # a note's or meeting's Markdown file
    separating: bool  # its voices are told apart next, which still needs the audio
    unsaved: Exception | None = None  # why a dictation couldn't be saved: its audio stays
    tried: datetime | None = None  # ... and when that was tried first
    on_clipboard: bool = False  # ... and pasted nowhere either: left there
    clearing: bool = False  # ... as Talkies itself held History all the time (clear_remains)


@dataclass(frozen=True, slots=True)
class Route:
    """Where a dictation's text goes."""

    # The window or app it began in, or the one it named. Return goes only there; the paste
    # itself follows the focus, unless ``only_in`` or ``forward`` holds it back.
    target: str | None
    paste: bool = True  # False: copied to the clipboard and left there
    submit: bool = False  # Return after it
    only_in: Destination | None = None  # the field it began in: pasted there or held
    back: bool = False  # with only_in: go back there first, where that can be verified
    forward: bool = False  # bring ``target`` to the front first: the app it named
    strict: bool = False  # hold it when the field can't be checked
    # A coding agent's question this answers: the text is the agent's, and goes nowhere else.
    question: questions.Question | None = None


@dataclass(frozen=True, slots=True)
class Delivery:
    """What became of the text."""

    route: Route | None = None  # None: it stayed in History
    error: str | None = None  # why it couldn't be pasted
    held: landing.Held | None = None  # not pasted: the pill asks where it goes
    aside: bool = False  # not pasted but copied: a newer dictation is under way
    needs_accessibility: bool = False  # ... which macOS must allow first
    last: LastPaste | None = None  # pasted: what Undo acts on
    sent: bool = False  # ... and Return pressed after it
    metadata: dict[str, Any] = field(default_factory=dict)  # added to the row by the delivery

    @property
    def ungiven(self) -> bool:
        """An answer to an agent that had stopped waiting for it: no app has it either."""

        return self.metadata.get("answered_question", {}).get("given") is False


def finish(run: Finish, capture: Capture) -> Response:
    """Everything after the recorder has stopped (stop_capture), when it is this recording's turn
    (turns.py). The returns before the last are the ways a recording ends without a text to save
    and paste."""

    cancelled, profile = run.cancelled, run.profile
    if run.queued:
        run.timing["queued"] = run.since_last()  # its turn has come
    if run.active.correct:
        return run.service.second.finish(run, capture)  # never new text (second_key.py)
    recognised = take_app_name(run, recognise(run, capture))
    recognised = recognised.noting(**modes.kept(run.active.chosen))
    recognised = cues.divide(run, capture, recognised)
    words = normalise(run, recognised, profile)
    edited = edit_by_voice(run, capture, words, profile)
    if isinstance(edited, dict):
        return edited  # it changed the dictation before, or was kept because it couldn't safely
    words = cues.headed(expand(run, edited, profile), run.active.app_name)
    words = add_details(run, capture, words)
    if words.submit and words.text.strip() and _some_missing(run, words):
        # Never sent with some of it missing: the user reads it and presses Return themselves.
        words = replace(words, submit=False).noting(submitted=False, send_held=True)
    if not words.text.strip() and not cancelled:
        if words.submit:  # only "press enter"
            if part_unheard(run, capture, words):
                cut = run.active.cut_short
                why = run.active.cut_by if cut else "some speech gave no words"
                why = f"Return not pressed: {why}"
                return keep_for_retry(run, words, why, pill="Return not pressed")
            return press_return_only(run, capture, words)
        if _withdrawn(run, words, profile):  # "... never mind"
            if part_unheard(run, capture, words):
                return keep_for_retry(run, words, "Only part of what was said gave words")
            return take_back(run, capture, words)
        what = "Cleanup returned no text" if run.active.raw_words else "No speech recognized"
        if run.active.hearing is not None and not run.active.hearing.opened:
            what = hearing.NOT_OPEN
        else:
            if words.metadata.get("nothing_heard"):
                what = NOTHING_HEARD
            elif words.metadata.get("speech_without_words"):
                what = "Speech was heard, but no words came back"
            if run.active.cut_short:
                what += f". {run.active.cut_by[:1].upper()}{run.active.cut_by[1:]}"
            elif run.active.warning == MIC_SILENT:
                what += ". Check the microphone input"
        return keep_for_retry(run, words, what)
    words = while_talking.point(run, capture, words)
    rewrite = rewrite_for_app(run, words, profile)
    if rewrite is not None:
        if not rewrite.text.strip():
            return keep_for_retry(run, words, "Rewrite returned no text")
        words = take_rewrite(run, words, rewrite)
    words = while_talking.follow(words)  # after the rewrite: no model is given what was copied
    saved = save(run, capture, words)
    delivery = deliver(run, words, saved.transcript_id)
    words = words.noting(**delivery.metadata)
    if saved.tried is not None:
        saved = save_late(run, capture, words, delivery, saved.tried)
    record_timing(run, capture, words, saved)
    follow_up(run, capture, words, saved, delivery)
    announce(run, words, saved, delivery, rewrite)
    if delivery.sent:
        run.service.agents.sent()  # the answer to an agent they were taken to: and back
    return respond(run, words, saved, delivery)


# ---- the audio ---------------------------------------------------------------------------------


def stop_capture(run: Finish, *, at_once: bool = False) -> Capture | Response:
    """Stop the recorder and look at what it wrote (``at_once``: after a time limit, which waits
    for no last word). From here on another recording can start: what this one still needs is in
    ``run`` and ``run.active``, and the recorder may be the next one's. A recording long enough
    to matter that has no audio is answered with its History entry; a shorter one raises, and
    leaves nothing."""

    service, active = run.service, run.active
    paused = active.pauses.since is not None
    if not (at_once or run.cancelled or paused or run.mode == "meeting"):
        waited = hearing.last_word(service, active)
        if waited:
            run.timing["last_word"] = waited
    service._stop_words(active)  # at once: no words after the key is let go
    if active.copies is not None:
        active.copies.stop()
    if active.hearing is not None:
        active.hearing.stop()  # or the start sound could follow the stop
    with contextlib.suppress(RuntimeError):  # no thread to be had: the microphone still goes off
        service.speakers.restore()  # the user's audio comes back while Talkies transcribes
    # Speaking time: the recording up to now, before the transcription (and whatever
    # follows it) takes its time.
    recorded = active.pauses.finish(active.started_at)
    active.recorded = recorded
    active.wall_seconds = round(recorded, 3)
    if active.clock is not None:
        active.clock.stop()
    filled = None
    try:
        try:
            path = service.recorder.stop()
        except Exception as exc:
            stopped = getattr(service.recorder, "process", None) is None
            if active.mode != "dictation" or not (disk_full(exc) and stopped):
                raise
            # What was said until then is pasted, as when the microphone goes.
            path, filled = active.path, exc
        if active.mode == "meeting":
            if service.config.behavior.meeting_prompts:
                service.speakers.meeting_prompt("stopped")
        elif active.spoken_prompt:
            service.speakers.meeting_prompt("stopped")
        elif service.config.behavior.sound_cues or service.config.behavior.spoken_cues:
            with contextlib.suppress(RuntimeError):
                service.speakers.play("stop")
        captured = _wav_seconds(path)
        size = path.stat().st_size if filled is None or path.exists() else 0
        if size <= EMPTY_WAV_BYTES or captured == 0:
            raise filled or NothingRecorded("The recording was empty")
    except Exception as exc:
        if getattr(service.recorder, "process", None) is None:
            active.endings = service._input_endings()
            service.active = None
            if active.live is not None:
                with contextlib.suppress(Exception):
                    active.live.cancel()
            size = active.path.stat().st_size if active.path.exists() else 0
            if size <= EMPTY_WAV_BYTES or _wav_seconds(active.path) == 0:
                service._stop_speakers(active)
                # Keep a diagnostic entry for sustained attempts and typed meeting
                # notes, without filling History with accidental shortcut taps.
                gone = folder_gone(active.path)
                if not run.cancelled and (
                    recorded >= SILENCE_CHECK_SECONDS
                    or active.notes.strip()
                    or active.chat_thread
                    or gone
                ):
                    active.failure_stage = "folder_gone" if gone else "empty_capture"
                    return service._save_failed_recording(
                        active,
                        getattr(service.recorder, "refusal", None)
                        or (gone and gone[1])
                        or "No audio captured. Check the microphone before recording again.",
                        error_type=type(exc).__name__,
                        full=disk_full(exc),
                    )
                _drop_empty_capture(run, recorded, size, exc)
        raise
    # Inputs that ended before the stop (a microphone unplugged mid-call): History says so.
    endings = active.endings = service._input_endings()
    # The model may be replaced before this one's turn (Settings, a download): it keeps this one.
    active.transcriber = active.transcriber or service.transcriber
    service._finishing.append(active)
    service.active = None
    LOG.info(
        "Capture stopped id=%s mode=%s wall_s=%.3f audio_s=%s bytes=%d hands_free=%s "
        "inputs_ended=%d cancelled=%s",
        active.capture_id,
        active.mode,
        recorded,
        captured,
        size,
        active.hands_free,
        len(endings),
        run.cancelled,
    )
    if filled is not None:
        active.disk_filled = True
        if not run.cancelled:
            service._tell_disk_full(active)
    missing = shortfall.check(
        service, active, captured, endings, run.notify if not run.cancelled else None
    )
    active.failure_stage = "transcription_error"
    if endings and captured:
        # Every input may have ended long before the stop: only what was captured counts.
        recorded = min(recorded, captured)
    active.recorded = recorded  # for a spoken edit kept unedited (_keep_unedited)
    if active.speakers is not None:
        active.speakers.hear_the_rest()  # while the last words are transcribed
    run.timing["audio"] = run.since_last()
    return Capture(path, recorded, endings, missing)


def _drop_empty_capture(run: Finish, recorded: float, size: int, exc: Exception) -> None:
    active = run.active
    LOG.warning(
        "No audio captured id=%s mode=%s reason=empty_capture wall_s=%.3f "
        "audio_s=0 bytes=%d hands_free=%s exception=%s",
        active.capture_id,
        active.mode,
        recorded,
        size,
        active.hands_free,
        type(exc).__name__,
    )
    active.path.unlink(missing_ok=True)
    recording_sidecar(active.path).unlink(missing_ok=True)
    if disk_full(exc):
        run.publish({"kind": "error", "message": DISK_FULL, "detail": "Nothing recorded"})
        return
    say_nothing_came(run.service, active, run.publish)


def say_nothing_came(
    service: TalkiesService, active: ActiveRecording, publish: Callable[[dict[str, Any]], None]
) -> None:
    """The pill's word on a recording, or a command, that ended before any sound came."""

    if refusal := getattr(service.recorder, "refusal", None):  # asked just now: no
        publish({"kind": "error", "message": "Couldn’t record", "detail": refusal})
    elif active.hearing is not None and not active.hearing.opened:
        publish({"kind": "quiet", "message": hearing.NOT_OPEN})
    else:
        publish({"kind": "quiet", "message": "Didn’t catch that", "detail": "No audio captured"})


# ---- the words ---------------------------------------------------------------------------------


def recognise(run: Finish, capture: Capture) -> Words:
    """The words as the model heard them: the live transcript finished, else the whole file."""

    service, active = run.service, run.active
    engine = active.transcriber
    run.publish({"kind": "work", "message": "Transcribing"})  # a model still loading is waited for
    if active.unsaid or active.mode == "dictation" and heard.nothing_said(capture.path, engine):
        # Never shown to the model, which would make a word of it ("Yeah.") now and then.
        service._stop_words(active, wait=True)
        if active.live is not None:
            active.live.cancel()
        why = "no speech until it ended itself" if active.unsaid else "no sound in it lasts"
        LOG.info("Nothing said id=%s: %s", active.capture_id, why)
        run.timing["transcribe"] = run.since_last()
        return Words("", {"nothing_heard": True})
    run.notify("Transcribing locally…", service._name_of(engine), urgency="low")
    # The words so far never share the model with the final transcription: one under
    # way (a fraction of a second; it ran on while the recorder stopped) ends first.
    service._stop_words(active, wait=True)
    engine_stats = None  # what the experimental Nano did for this dictation (counts, times)
    live = active.live
    tries = getattr(live, "tries", None) or second_try.Tries(engine)
    if run.cancelled:
        tries.give_up()  # nobody waits for the text
    try:
        live_result = service._finish_live(active)
        if live_result is not None and live_result[0]:
            raw_text, metadata = live_result
        elif (
            tries.unheard
            and live_result is not None
            and (live.chunks, live.silent_chunks) == (1, 0)
        ):
            # The file is that one piece: given to the model as it is, it gives nothing again.
            raw_text, metadata = "", {**live_result[1], "speech_without_words": True}
        else:
            with own_words.listening_for(service._words_to_hear(active)):
                raw_text, metadata = engine.transcribe(capture.path)
                nothing = active.mode == "dictation" and not raw_text.strip()
                again = tries.whole_file(capture.path) if nothing else None
            if again is not None:
                raw_text, metadata = again[0], {**metadata, **again[1]}
        notice = active.model_notice or getattr(engine, "notice", None)
        if notice:
            metadata = {**metadata, "model_notice": notice}
            if not active.model_notice:  # it couldn't load once the meeting began
                LOG.warning("Meeting model: %s", notice)
                if service._nano_dictation():
                    title = (
                        "Voice note transcription switched models"
                        if active.mode == "note"
                        else "Meeting transcription switched models"
                    )
                else:
                    title = "Transcribed this meeting with dictation’s model"
                run.notify(title, notice)
        run.timing["transcribe"] = run.since_last()
        take_stats = getattr(engine, "take_stats", None)
        if active.mode == "dictation" and take_stats is not None:
            taken = take_stats()
            engine_stats = taken if isinstance(taken, dict) else None
            if engine_stats and active.overlapped:
                engine_stats["overlapped"] = True  # some of it was for the one beside it
    except Exception as exc:
        missing = service._model_missing(exc)
        if missing is not exc:
            raise missing from exc
        raise
    finally:
        service._last_model_activity = time.monotonic()
    active.failure_stage = "processing_error"
    active.raw_words = len(raw_text.split())
    LOG.info("Recognition finished id=%s raw_words=%d", active.capture_id, active.raw_words)
    return Words(raw_text, metadata, engine_stats=engine_stats)


def take_app_name(run: Finish, words: Words) -> Words:
    """ "Type in Slack, running late": the rest is for Slack, as if it had been dictated there.
    Before the cleanup, which would take the name for part of the sentence. A name that no
    running app has, or that two have, is typed as said."""

    behavior = run.service.config.behavior
    if not (behavior.voice_routing and run.mode == "dictation" and run.pastes) or run.cancelled:
        return words
    if run.active.question is not None:
        return words  # an answer goes to the agent that asked, whole
    named = landing.named_app(words.raw, behavior.app_aliases)
    if isinstance(named, voice_route.Ambiguous):
        LOG.info("Two apps or more have the name said: typed as said")
        return replace(words, elsewhere=True).noting(app_unclear=named.said)
    if named is None:
        return replace(words, elsewhere=voice_route.names_an_app(words.raw))
    active = run.active
    # Its style, its rewrite and its name on the pill are the app's it is for.
    active.app_name, active.target_window_id, active.place = named.app, named.target, None
    return replace(words, named=named)


def normalise(run: Finish, words: Words, profile: CleanupProfile) -> Words:
    """Fillers, corrections, punctuation, spelling and the app's style, as the profile says."""

    changed: list[tuple[str, str]] = []
    front = ProjectWords.front(run.active.project) if profile.project_names else None
    clean = partial(
        run.service._normalised,
        profile=profile,
        app_name=run.active.app_name,
        context=run.service._context_terms(run.active) if profile.context_awareness else None,
        front=front,
        changed=changed,
        meeting=run.active,
    )
    if words.cued:
        words = cues.each(words, clean, raw=True)
    else:
        words = replace(words, text=clean(words.spoken))
    text = words.text
    # History marks these, and offers to leave them as said from then on. None are noted too, so
    # that how often a project's names help can be counted (store.project_word_counts).
    named = [pair for pair in dict.fromkeys(changed) if pair[1] in text]
    return words.noting(project_words=named) if front and front.project else words


def edit_by_voice(
    run: Finish, capture: Capture, words: Words, profile: CleanupProfile
) -> Words | Response:
    """The whole dictation is "delete that", "change X to Y"...: an edit of the one before,
    made only when it is safe (see TalkiesService._spoken_edit), else pasted as said."""

    if not (profile.spoken_edits and run.pastes) or run.cancelled or words.named or words.cued:
        return words
    spoken = edits.parse(words.raw)
    if spoken:
        own = run.service._words_for(run.active, profile.replacements)
        own = own if profile.spell_vocabulary else []
        spoken = edits.spelled(spoken, profile.replacements, own)
    outcome = (
        run.service._spoken_edit(
            run.active, spoken, capture.path, (words.text, words.raw, words.metadata)
        )
        if spoken
        else None
    )
    if isinstance(outcome, dict):
        return outcome
    if outcome:
        words = replace(words, edit_refused=outcome).noting(spoken_edit_refused=outcome)
    return words


def expand(run: Finish, words: Words, profile: CleanupProfile) -> Words:
    """Take a closing "press enter" off, then put saved snippets in. In that order: a saved
    text that mentions "press enter" never sends a message by itself."""

    if profile.press_enter_command or run.active.send is not None:
        text, submit = words.text, False
        if profile.press_enter_command and words.cued:
            words, submit = cues.closing(words, take_submit_command)
            text = words.text
        elif profile.press_enter_command:
            text, submit = take_submit_command(text)
        submit = return_key.asked(run.active, submit, text)  # the Return key can have ended it
        submit = submit and run.pastes and not run.cancelled
        words = replace(
            words,
            text=text,
            submit=voice_route.may_submit(
                asked=submit,
                routed=words.named is not None or words.elsewhere,
                allowed=run.service.config.behavior.voice_routing_return and not words.elsewhere,
            ),
        )
        if words.submit:
            words = words.noting(submitted=True)
        elif submit:
            words = words.noting(submitted=False, send_held=True)
    if profile.snippets:
        # normalize_text's last step, here after the command is taken off.
        if words.cued:
            words = cues.each(words, lambda text: apply_snippets(text, profile.snippets))
        else:
            words = replace(words, text=apply_snippets(words.text, profile.snippets))
    return words


def add_details(run: Finish, capture: Capture, words: Words) -> Words:
    """What History keeps beside the words: the timed lines, the voices told apart live, what
    the user typed and chose while it recorded. The recording is let go here."""

    service, active, metadata = run.service, run.active, words.metadata
    if metadata.get("segments"):
        segments, text = service._kept(
            active.mode, words.raw, metadata["segments"], active, words.text
        )
        words, metadata = replace(words, text=text), {**metadata, "segments": segments}
        if not segments:
            del metadata["segments"]
    if active.speakers is not None:
        metadata = service._live_voices(active, metadata)
    active.let_go = True
    if active.notes.strip():
        metadata = {**metadata, "notes": active.notes.strip()}
        if typed.known(active.note_times):
            metadata = {**metadata, typed.KEPT: active.note_times}
    if active.private:
        metadata = {**metadata, "private": True}
    if active.chat_thread:  # the chat goes on with the saved meeting
        metadata = {**metadata, "chat_thread": active.chat_thread}
    if calendar := active.calendar:  # read once: the row and the note name it alike
        metadata = {**metadata, "calendar": calendar}
    if metadata.get("voices"):  # told apart live: what to suggest, until told apart after
        hints = service._voice_hints(metadata, known=active.known_voices or {})
        metadata = {**metadata, "voice_hints": hints}
    if active.cut_short:
        metadata = {**metadata, "cut_short": True}
    if capture.endings:
        metadata = {**metadata, "inputs_ended": capture.endings}
    if active.pauses.gaps:
        metadata = {**metadata, "pauses": active.pauses.gaps}
    if capture.missing:
        metadata = {**metadata, "audio_missing": capture.missing}
    if active.call:  # a meeting's: how the call ended, and the one it may be the rest of
        metadata = {**metadata, **service.calls.facts(active, metadata)}
    LOG.info("Cleanup finished id=%s cleaned_words=%d", active.capture_id, len(words.text.split()))
    return replace(words, metadata=metadata)


# ---- nothing to paste --------------------------------------------------------------------------


def _some_missing(run: Finish, words: Words) -> bool:
    """Whether some of what was said may not be among the words."""

    return bool(run.active.cut_short or words.metadata.get("words_missing"))


def _withdrawn(run: Finish, words: Words, profile: CleanupProfile) -> bool:
    """Whether a dictation is empty because the speaker took it all back."""

    return bool(
        run.mode == "dictation"
        and profile.backtrack
        and words.raw.strip()
        and not apply_backtrack(words.raw)
    )


def part_unheard(run: Finish, capture: Capture, words: Words) -> bool:
    """Whether speech without words came with the command heard, which is then not done: the
    recording holds more than the command, and doing it would throw that away."""

    known = bool(words.metadata.get("words_missing"))  # from the pieces, as it was spoken
    return (
        run.active.cut_short
        or known
        or unheard.missing(capture.path, words.raw, run.active.transcriber)
    )


def keep_for_retry(run: Finish, words: Words, message: str, *, pill: str | None = None) -> Response:
    """An empty recognition (or rewrite) is a failure, even with retention off: the audio stays
    in History, to transcribe again. ``pill``: what it says, if not that this couldn't be
    transcribed."""

    run.active.failure_stage = "no_output"
    return run.service._save_failed_recording(
        run.active,
        message,
        raw_text=words.raw,
        pill=pill,
        # The key touched, not a recording that went wrong: the pill says so and no more.
        quietly=NOTHING_HEARD if message.startswith(NOTHING_HEARD) else None,
        full=run.active.disk_filled and run.active.cut_short,
    )


def press_return_only(run: Finish, capture: Capture, words: Words) -> Response:
    """Only "press enter": the user is sending what they typed themselves, in the window they
    dictated into, never one focus moved to meanwhile. A keypress, not something to keep."""

    service = run.service
    LOG.info("Capture id=%s outcome=submit", run.active.capture_id)
    capture.path.unlink(missing_ok=True)
    recording_sidecar(capture.path).unlink(missing_ok=True)
    service._typed = None  # sent: nothing there to edit
    active, extra = run.active, {}
    if active.place is not None:
        extra = {
            "field": landing.started(active.place, active.target_window_id),
            "strict": service.config.behavior.paste_where != landing.FOLLOW,
        }
    try:
        if service.injector.press_return(active.target_window_id, **extra) is False:
            run.publish({"kind": "quiet", "message": "Return not pressed", "detail": "Focus moved"})
        else:
            run.publish({"kind": "quiet", "message": "Pressed Return"})
            service.agents.sent()
    except InjectionError as exc:
        run.notify("Couldn’t press Return", str(exc), urgency="critical")
    return _nothing_pasted(run, words)


def take_back(run: Finish, capture: Capture, words: Words) -> Response:
    """Words were heard and then taken back ("... never mind"). When the user keeps dictation
    audio, it stays in History, as a cancelled dictation would."""

    LOG.info("Capture id=%s outcome=withdrawn", run.active.capture_id)
    kept = None
    if run.keeps_audio:
        kept = run.service.store.save(
            mode=run.mode,
            text="",
            audio_path=capture.path,
            note_path=None,
            metadata=words.metadata,
            status="cancelled",
            raw_text=words.raw,
            duration_seconds=capture.recorded,
            app_name=run.active.app_name,
        )
        run.active.history_saved = True
    else:
        capture.path.unlink(missing_ok=True)
    recording_sidecar(capture.path).unlink(missing_ok=True)
    if words.edit_refused:
        # "Delete that" alone, which backtrack takes back, when it couldn't be an edit.
        run.publish({"kind": "quiet", "message": "Not edited", "detail": words.edit_refused})
    else:
        run.publish({"kind": "quiet", "message": "Taken back", "detail": "Nothing pasted"})
    return _nothing_pasted(run, words, kept, capture.path if kept is not None else None)


def _nothing_pasted(
    run: Finish, words: Words, transcript_id: int | None = None, audio: Path | None = None
) -> Response:
    return {
        "ok": True,
        "state": "idle",
        "mode": run.mode,
        "text": "",
        "transcript_id": transcript_id,
        "audio_path": str(audio) if audio else None,
        "note_path": None,
        "metadata": words.metadata,
        "error": None,
        "status": "empty",
    }


# ---- the rewrite -------------------------------------------------------------------------------


def rewrite_for_app(run: Finish, words: Words, profile: CleanupProfile) -> Rewrite | None:
    """The transform held, else the mode's own instruction, the user's for this app or Polished,
    applied by the edit provider before the text is saved and pasted; as spoken if that fails
    (transforms.py)."""

    if run.mode != "dictation" or not words.text or run.cancelled:
        return None
    active, service = run.active, run.service
    ask = partial(
        service._rewrite_for_app,
        active.app_name,
        transform=active.transform,
        profile=profile,
        item=outbound.recording(active.started_at),
    )
    if words.cued:
        asked = service._rewrite_asked(active.app_name, profile, transform=active.transform)
        return cues.rewritten(words, asked, ask)
    return ask(words.text, keep=while_talking.markers(words.copies))


def take_rewrite(run: Finish, words: Words, rewrite: Rewrite) -> Words:
    words = replace(words, text=rewrite.text).noting(transform=rewrite.metadata)
    run.timing["transform"] = rewrite.metadata["seconds"]
    if words.submit and rewrite.fallback is None:
        # "Press enter" said over a rewrite: the model's words are pasted, never
        # sent unseen. The user reads them and presses Return themselves.
        words = replace(words, submit=False).noting(submitted=False, send_held=True)
    return words


# ---- History -----------------------------------------------------------------------------------


def save(
    run: Finish,
    capture: Capture,
    words: Words,
    *,
    status: str | None = None,
    tried: datetime | None = None,
) -> Saved:
    """The recording's row in History, and a note's or meeting's Markdown file. A dictation that
    can't be written there comes back ``unsaved``: its words are there to be pasted. ``tried``: when
    that was, for the second try, which makes no second row if the first got that far."""

    service, active, metadata = run.service, run.active, words.metadata
    keep_audio = run.keeps_audio
    audio = capture.path if keep_audio else None
    note = None
    if active.mode in {"note", "meeting"} and words.text:
        note = service._write_transcript_note(
            active.mode,
            words.text,
            metadata,
            audio,
            active.started_at,
            voices=metadata.get("voices"),
            notes=active.notes,
            calendar=metadata.get("calendar"),
        )
    # Voices on the call are told apart after the meeting is saved; the audio stays until
    # that is done, even when the user keeps no meeting audio. The row names that audio, so
    # a restart meanwhile doesn't take it for a recording never saved (a second copy).
    separating = active.mode == "meeting" and service._can_separate_voices(
        metadata.get("segments") or []
    )
    temporary = {"voices_audio": str(capture.path)} if separating and not keep_audio else {}
    pasted_next = active.mode == "dictation" and bool(words.text) and not run.cancelled
    patience: dict[str, Any] = {}
    if tried is not None:
        patience = {"wait": SAVE_LATE_SECONDS, "again_since": tried}
    elif pasted_next:
        patience = {"wait": SAVE_WAIT_SECONDS}
    now = datetime.now().astimezone()
    try:
        transcript_id = service._put_in_history(
            active,
            {**metadata, **temporary},
            text=words.text,
            audio_path=audio,
            note_path=note,
            status=status
            or ("cancelled" if run.cancelled else "saved" if words.text else "failed"),
            raw_text=words.raw,
            duration_seconds=capture.recorded,
            **patience,
        )
    except CANT_SAVE as exc:
        if not pasted_next:
            raise
        LOG.warning("Not in History id=%s: %s", active.capture_id, exc)
        sound = capture.path if capture.path.is_file() else None
        return Saved(None, sound, None, False, unsaved=exc, tried=now)
    LOG.info(
        "Capture saved id=%s history=%d final_words=%d audio_kept=%s",
        active.capture_id,
        transcript_id,
        len(words.text.split()),
        bool(audio),
    )
    if active.mode == "meeting":
        service._file_meeting(transcript_id)
        ok = bool(words.text) and not run.cancelled
        service.calls.saved(active, transcript_id, metadata, ok)
    return Saved(transcript_id, audio, note, separating)


def save_late(
    run: Finish, capture: Capture, words: Words, delivery: Delivery, tried: datetime
) -> Saved:
    """A dictation that couldn't be saved before it was pasted (at ``tried``), once more, as it
    ended. Words that still have no place, neither in an app nor in History, are left on the
    clipboard."""

    service, route = run.service, delivery.route
    unplaced = bool(delivery.error or delivery.held or delivery.aside or delivery.ungiven)
    pasted = route is not None and route.paste and route.question is None and not unplaced
    status = "failed" if delivery.error else "pasted" if pasted else "saved"
    if delivery.error:
        words = words.noting(
            delivery={"state": "failed", "at": datetime.now().astimezone().isoformat()}
        )
    # Talkies may be clearing History's file itself: that has a firm limit, and then a try as ever.
    cleared = service.store.wait_for_clearing()
    saved = save(run, capture, words, status=status, tried=tried)
    held, last, error = delivery.held, delivery.last, delivery.error
    if saved.transcript_id is not None:
        # What the paste left waiting for a row has one now.
        if held is not None:
            held.transcript_id = saved.transcript_id
        if last is not None:
            last.transcript_id = saved.transcript_id
            if last.unasked:  # which was known before there was a row to say it on
                note_on_row(service.store.set_delivery, saved.transcript_id, "failed")
        if error:
            _tell_failed(run, error)
        return saved
    # There already, unless what is there is the user's own copy.
    copied = delivery.aside or delivery.needs_accessibility
    copied = copied or error in {PASTE_UNCERTAIN, PARTLY_PASTED}
    if unplaced and not copied and error not in {COPIED_MEANWHILE, PARTLY_COPIED}:
        with contextlib.suppress(InjectionError):
            service.injector.inject(words.text, paste=False)
            copied = True
    if held is not None:
        held.copied = copied
    return replace(saved, on_clipboard=copied, clearing=not cleared)


def note_on_row(write: Callable[..., Any], transcript_id: int | None, what: Any) -> bool:
    """Add how it went to a recording's row (``write``: a method of the store), if it has one. The
    words are where they belong by now: a History that can't be written stops nothing. False when
    it couldn't."""

    if transcript_id is not None:
        try:
            write(transcript_id, what)
        except CANT_SAVE as exc:
            LOG.warning("Couldn't add to History item %d: %s", transcript_id, exc)
            return False
    return True


def why_unsaved(exc: Exception | None, *, clearing: bool = False) -> str:
    said = str(exc).casefold()
    if "locked" in said or "busy" in said:
        return "Talkies was tidying up its History" if clearing else "another program is using it"
    if disk_full(exc):
        return "the disk is full"
    if "readonly" in said or "read-only" in said or isinstance(exc, PermissionError):
        return "its folder can’t be written to"
    return str(exc) or type(exc).__name__


# ---- where the text goes -----------------------------------------------------------------------


def choose_route(run: Finish, words: Words) -> Route | None:
    """Where the text goes: the one place that decides it. None keeps it in History only (a
    note, a meeting, a cancelled recording, no words)."""

    if run.mode != "dictation" or run.cancelled or not words.text:
        return None
    if run.active.question is not None:
        return Route(None, paste=False, question=run.active.question)
    active, where = run.active, run.service.config.behavior.paste_where
    route = Route(active.target_window_id, paste=run.pastes, submit=words.submit)
    strict = run.pastes and where != landing.FOLLOW
    if words.named:
        return replace(route, forward=True, strict=strict)
    if not strict:
        return route
    start = landing.started(active.place, active.target_window_id)
    # Not back to the app before while the next dictation is for another: that one has the user.
    back = where == landing.RETURN and not _dictating_elsewhere(run)
    return replace(route, only_in=start, back=back, strict=True)


def _dictating_elsewhere(run: Finish) -> bool:
    own = run.active.target_window_id
    return any(later.target_window_id != own for later in run.service.newer(run.active))


def _begun_there(run: Finish, target: str | None) -> bool:
    """Whether a newer dictation began in the app in front, and this one in another: what is
    pasted there now would be taken for that one's words."""

    return target != run.active.target_window_id and any(
        later.target_window_id == target for later in run.service.newer(run.active)
    )


def _put(run: Finish, text: str, route: Route) -> bool:
    """Paste (or copy) the text as the route says; whether Return was pressed after it.
    NotWhereStarted, with nothing pasted, when it has to be held."""

    injector = run.service.injector
    if route.forward:
        # Brought to the front, the app would take the newer one's words too.
        if injector.capture_target() != route.target and run.service.newer(run.active):
            raise NewerBeganThere
        return landing.paste_into_app(
            injector, text, str(route.target), submit=route.submit, strict=route.strict
        )
    if route.only_in is not None:
        return landing.paste_where_started(
            injector, text, route.only_in, submit=route.submit, back=route.back
        )
    if not route.paste:
        return injector.inject(text, paste=False, target_window_id=route.target)
    return injector.inject(
        text,
        paste=True,
        target_window_id=route.target,
        submit=route.submit,
        not_into=lambda target: _begun_there(run, target),
    )


def deliver(run: Finish, words: Words, transcript_id: int | None) -> Delivery:
    """Send the text, already saved as ``transcript_id`` if it could be, where ``choose_route``
    says, and remember the paste for Undo, spoken edits and fixes made in the app. A paste that
    fails is reported, never raised; one that would land somewhere else is held, for the pill to
    ask."""

    route = choose_route(run, words)
    if route is None:
        return Delivery()
    service, delivery = run.service, Delivery(route)
    if route.question is not None:
        # The answer to ask_user_by_voice: handed to the agent waiting for it, not typed.
        record = service.questions.answer(
            route.question, words.text, words_missing=_some_missing(run, words)
        )
        note_on_row(service.store.update_metadata, transcript_id, record)
        return replace(delivery, metadata=record)
    if route.paste and transcript_id is not None and service.look.first(run, words):
        # Pasted once it has been looked over, and Return is then the user's own to press.
        start = Destination(route.target) if route.forward else route.only_in
        held = service._held = service.look.held(run, words, transcript_id, start)
        noted = {"submitted": False} if route.submit else {}
        note_on_row(service.store.update_metadata, transcript_id, noted)
        run.timing["paste"] = run.since_last()
        return replace(delivery, held=held, metadata=noted)
    if route.paste:
        service._edit_watch.set()  # the paste before this one: one last look at its field
    text = _fitted(run, words, route)
    try:
        pressed = _put(run, text, route)
        if route.submit and pressed is False:
            # You moved before Return, or the words weren't seen to arrive: pasted, not sent.
            delivery = replace(delivery, metadata={"submitted": False})
            note_on_row(service.store.update_metadata, transcript_id, {"submitted": False})
            run.notify(
                "Return not pressed",
                "You moved, or the words weren’t seen in the field",
                urgency="low",
            )
        if route.paste:
            delivery = replace(delivery, sent=bool(route.submit and pressed))
            run.history_out = not note_on_row(service.store.set_delivery, transcript_id, "pasted")
            paste = remember_paste(
                service, text, transcript_id, submit=route.submit, copied=words.copied
            )
            delivery = replace(delivery, last=paste)
            # A message sent: nothing left to fix. No row: nothing to learn a fix for.
            if transcript_id is not None and not (route.submit and pressed):
                about = {"said": words.said} if words.copied else {}
                service._watch_edits(
                    text, transcript_id, run.active.app_name, paste.target, **about
                )
    except NotWhereStarted as exc:
        service._typed = None
        if isinstance(exc, NewerBeganThere) or service.newer(run.active):
            return _set_aside(run, words, transcript_id, delivery)
        start = Destination(route.target) if route.forward else route.only_in
        held = landing.Held(
            transcript_id,
            words.text,
            start,
            exc.verdict,
            app=run.active.app_name,
            named=route.forward,
            words_missing=_some_missing(run, words),
        )
        service._held = held
        noted = {"held": exc.verdict, **({"submitted": False} if route.submit else {})}
        delivery = replace(delivery, held=held, metadata=noted)
        note_on_row(service.store.update_metadata, transcript_id, noted)
        LOG.info("Not pasted: the field is %s", exc.verdict)
    except InjectionError as exc:
        service._typed = None
        delivery = replace(
            delivery, error=str(exc), needs_accessibility=isinstance(exc, AccessibilityRequired)
        )
        note_on_row(service.store.set_delivery, transcript_id, "failed")
        LOG.warning("Injection failed: %s", delivery.error)
        if transcript_id is not None:  # else once it is known whether it is in History
            _tell_failed(run, str(exc))
    run.timing["paste"] = run.since_last()
    return delivery


def _tell_failed(run: Finish, error: str) -> None:
    run.notify(
        "Check it was pasted" if error == PASTE_UNCERTAIN else "Couldn’t paste",
        f"Saved in History. {error}",
        urgency="critical",
    )


def _set_aside(
    run: Finish, words: Words, transcript_id: int | None, delivery: Delivery
) -> Delivery:
    """Not pasted, with a newer dictation under way: the pill is that one's, so it can't ask
    where these words go. They are left on the clipboard, and in History."""

    service, noted = run.service, {"aside": True}
    if words.submit:
        noted["submitted"] = False
    try:
        service.injector.inject(words.text, paste=False)
        delivery = replace(delivery, aside=True, metadata=noted)
        LOG.info("Not pasted: a newer dictation is under way. Left on the clipboard")
    except InjectionError as exc:
        delivery = replace(delivery, error=str(exc), metadata=noted)
        note_on_row(service.store.set_delivery, transcript_id, "failed")
        LOG.warning("Not pasted, nor copied: %s", exc)
    note_on_row(service.store.update_metadata, transcript_id, noted)
    run.timing["paste"] = run.since_last()
    return delivery


def _fitted(run: Finish, words: Words, route: Route) -> str:
    """The text as it is pasted: to fit the words around the cursor, if Settings says so, and
    never in Exact mode. What History keeps is the dictation by itself."""

    behavior = run.service.config.behavior
    if not (behavior.fit_cursor and route.paste) or route.forward or words.cued:
        return words.text  # with cues it begins with a heading: no words to join
    chosen = run.active.chosen
    if chosen is not None and chosen.mode.level == "exact":
        return words.text
    keep = [*run.service.config.replacements.values(), *run.service._context_terms(run.active)]
    injector = run.service.injector
    target = injector.capture_target()
    if words.copied:
        return landing.fitted(injector, words.said, target, keep, followed=True) + words.copied
    return landing.fitted(injector, words.text, target, keep)


def remember_paste(
    service: TalkiesService,
    text: str,
    transcript_id: int | None,
    *,
    submit: bool = False,
    copied: str = "",
) -> LastPaste:
    """What Undo and spoken edits act on, until the next recording starts: that can be at once,
    so the answer is what to read here. A spoken edit changes the row too: without one, none."""

    paste = service._last_paste = LastPaste(
        at=time.monotonic(),
        target=service.injector.capture_target(),
        transcript_id=transcript_id,
    )
    # What a spoken edit may change next (not text sent with "press enter"):
    # where the paste was sent, not what is in front after the clipboard wait.
    into = getattr(service.injector, "pasted_into", None) or paste.target
    focused = getattr(service.injector, "focused_field", None)
    service._typed = (
        Typed(
            at=time.monotonic(),
            target=into,
            transcript_id=transcript_id,
            versions=[text],
            field=focused(into) if focused else None,
            copied=copied,
        )
        if into and not submit and transcript_id is not None
        else None
    )
    return paste


# ---- after the paste ---------------------------------------------------------------------------


def record_timing(run: Finish, capture: Capture, words: Words, saved: Saved) -> None:
    """Where the wait went, from key release: kept with the item and in the log."""

    timing = {key: round(value, 3) for key, value in run.timing.items()}
    timing["total"] = round(time.perf_counter() - run.clock, 3)
    parts = ", ".join(f"{key} {value:.2f} s" for key, value in timing.items() if key != "total")
    quiet = None
    if run.mode == "dictation":  # "last_word": recorded after the release, for a word under way
        quiet = heard.quiet_at_end(capture.path, run.timing.get("last_word", 0.0))
    if quiet is not None:
        timing["quiet"] = quiet  # before the key came up: no part of the wait
        parts += f"; let go {quiet:.2f} s after the last word"
    # The experimental Nano's numbers for this dictation go beside its timing (counts
    # and times only, never words): see nano.Stats.
    nano_stats = {"nano": words.engine_stats} if words.engine_stats else {}
    if not run.history_out:
        note_on_row(
            run.service.store.update_metadata,
            saved.transcript_id,
            {"timing": timing, **nano_stats},
        )
    LOG.info(
        "%s of %.1f s ready in %.2f s (%s)",
        run.mode.capitalize(),
        capture.recorded,
        timing["total"],
        parts,
    )
    if words.engine_stats:
        label = "Large" if words.engine_stats.get("candidate") == "large-4bit" else "Nano"
        LOG.info("%s (experimental): %s", label, nano.stats_line(words.engine_stats))


def follow_up(
    run: Finish, capture: Capture, words: Words, saved: Saved, delivery: Delivery
) -> None:
    """What goes on in the background, and the files not kept."""

    if saved.transcript_id is None:
        return  # its audio is all there is to bring it back from at the next start
    service = run.service
    if run.active.speakers is not None:
        # Forgotten while the meeting was being saved: its row didn't say so yet.
        for name in list(run.active.speakers.forgotten):
            service.store.forget_typed_name(name, saved.transcript_id)
    route = delivery.route
    placed = route is not None and route.question is None and not delivery.held
    if placed and not delivery.error:
        # Pasted (or copied): the shadow cleanup, if on, writes its own version in the
        # background. Queued and left; it never touches what was pasted.
        service.shadow.submit(
            saved.transcript_id,
            words.raw,
            words.said,
            private=bool(run.active.private or words.metadata.get("private")),
        )
    if saved.separating:
        service._separate_voices_later(
            saved.transcript_id, capture.path, delete_audio=saved.audio is None
        )
    elif saved.audio is None:
        capture.path.unlink(missing_ok=True)
    # Last, so a quit before here still finds what the recording was set to.
    recording_sidecar(capture.path).unlink(missing_ok=True)
    if run.mode == "meeting" and words.text.strip() and not run.cancelled:
        try:
            # Queued after voices begin, so the writer can wait for their final attribution.
            service._auto_analyze_meeting(saved.transcript_id)
        except Exception:  # a background nicety must not turn a saved meeting into a failure
            LOG.exception("Could not queue automatic meeting analysis")


def _offer_back(run: Finish, words: Words, saved: Saved) -> bool:
    """Keep a cancelled dictation at hand for the pill's Undo; whether there is one to offer."""

    active, service = run.active, run.service
    if run.mode != "dictation" or active.question is not None or saved.transcript_id is None:
        return False
    if service.newer(active):
        return False  # the pill is the next one's
    service._held = landing.Held(
        saved.transcript_id,
        words.text,
        landing.started(active.place, active.target_window_id),
        place.MOVED,
        app=active.app_name,
        words_missing=_some_missing(run, words),
        cancelled=True,
    )
    return True


def announce(
    run: Finish, words: Words, saved: Saved, delivery: Delivery, rewrite: Rewrite | None
) -> None:
    """How it ended, on the pill and in a notification."""

    publish, notify = run.publish, run.notify
    count = words_label(len(words.said.split()))
    if words.copies:
        copies = len(words.copies)
        count += f", {copies} {'copy' if copies == 1 else 'copies'}"
    if saved.unsaved is not None:
        _announce_unsaved(run, words, delivery, saved)
    elif not words.text:
        notify("No speech detected", "Try again and speak closer to the microphone")
        publish({"kind": "quiet", "message": "Didn’t catch that"})
    elif run.cancelled:
        notify("Recording cancelled", "In History, under Discarded", urgency="low")
        if _offer_back(run, words, saved):
            publish(landing.cancelled_pill(run.active.recorded or 0.0))
        else:
            publish({"kind": "quiet", "message": "Cancelled", "detail": "In History, Discarded"})
    elif delivery.needs_accessibility:
        publish(dict(ALLOW_ACCESSIBILITY))
    elif delivery.aside:
        # An error's kind, which the pill shows for a moment while the next one is recorded.
        why = "You had begun another dictation"
        notify("Copied, not pasted", f"{why}. The words are on the clipboard and in History")
        publish({"kind": "error", "message": "Copied, not pasted", "detail": why})
    elif delivery.held and delivery.held.look:
        run.service.look.ask(delivery.held)
    elif delivery.held:
        notify("Not pasted", "Say where on the pill, or find it in History", urgency="low")
        publish(landing.held_pill(delivery.held))
    elif delivery.error == PASTE_UNCERTAIN:
        publish(
            {"kind": "error", "message": "Check it was pasted", "detail": "You moved just then"}
        )
    elif delivery.error:
        publish({"kind": "error", "message": "Couldn’t paste", "detail": "Saved in history"})
    elif delivery.route is not None and delivery.route.question is not None:
        publish(questions.outcome(delivery.route.question))
    elif delivery.route is not None:
        _announce_dictation(run, words, saved, delivery.route, rewrite, count)
    else:
        notify(
            "Transcript saved",
            str(saved.note) if saved.note else f"History item {saved.transcript_id}",
            urgency="low",
        )
        label = "Note saved" if run.mode == "note" else "Meeting saved"
        if run.active.cut_short:
            label, count = WORDS_MISSING, label  # first: a detail goes when there is no room
        publish({"kind": "done", "message": label, "detail": count})


def _announce_unsaved(run: Finish, words: Words, delivery: Delivery, saved: Saved) -> None:
    """One message: what became of the words, that they aren't in History, and why."""

    why = why_unsaved(saved.unsaved, clearing=saved.clearing)
    why = why[:1].upper() + why[1:]
    error, last = delivery.error or "", delivery.last
    title, became = (
        "Not in History",
        "Not pasted" if saved.on_clipboard else "Not pasted, nor copied",
    )
    if delivery.held:
        became += ": say where on the pill"
    elif delivery.needs_accessibility:
        became += ": that needs the Accessibility permission"
    elif delivery.metadata.get("aside"):
        became += ": you had begun another dictation"
    elif error in UNSAVED:
        became = UNSAVED[error]
    elif error and "History" not in error:  # those say it is in there
        became += f": {error}"
    elif last is not None and last.unasked:
        became = "Not pasted: no app took it"  # where the words are was said then
    elif not error:
        route = delivery.route
        if route is not None and route.question is not None:
            became = questions.outcome(route.question)["message"]  # whether the agent got it
        else:
            did = "Pasted" if route is None or route.paste else "Copied"
            title, became = f"{did}, but not in History", ""
    parts = [became, why]
    some_missing = _some_missing(run, words)
    if some_missing:
        parts.append(WORDS_MISSING)
    if saved.on_clipboard:
        parts.append("The words are on the clipboard")
    if saved.audio is not None:
        parts.append("The sound is kept")
    run.notify(title, ". ".join(filter(None, parts)), urgency="critical")
    if delivery.held:
        run.publish(landing.held_pill(delivery.held))  # it can still be pasted from there
    elif delivery.needs_accessibility:
        run.publish(dict(ALLOW_ACCESSIBILITY))
    else:
        detail = became.partition(":")[0]
        if detail == "Not pasted" and saved.on_clipboard:
            detail = "Not pasted. It’s on the clipboard"
        detail = detail or (WORDS_MISSING if some_missing else why)
        run.publish({"kind": "error", "message": title, "detail": detail})


def command_not_pasted(
    service: TalkiesService,
    exc: InjectionError,
    result: str,
    unsaved: str | None,
    publish: Callable[[dict[str, Any]], None],
    notify: Callable[..., None],
) -> str:
    """The end of a command whose result couldn't be pasted: where it is, said on the pill and in
    a notification, and answered. ``unsaved``: why History doesn't have it, which leaves it on the
    clipboard, unless what is there is the user's own copy."""

    error, allow = str(exc), isinstance(exc, AccessibilityRequired)
    copied = allow or "on the clipboard" in error
    where = "It’s on the clipboard"
    if unsaved is None:
        title, text = "Couldn’t paste the result", error
        pill = {"message": "Couldn’t paste", "detail": where if copied else "Saved in history"}
        if error == PASTE_UNCERTAIN:
            title = "Check it was pasted"
            pill = {"message": title, "detail": "You moved just then"}
    else:
        if not copied and error not in {COPIED_MEANWHILE, PARTLY_COPIED}:
            with contextlib.suppress(InjectionError):
                service.injector.inject(result, paste=False)
                copied = True
        became = UNSAVED.get(error) or "Not pasted"
        if allow:
            became += ": that needs the Accessibility permission"
        elif error not in UNSAVED and "History" not in error:
            became += f": {error}"
        kept = "The result is on the clipboard" if copied else "The result is lost: ask again"
        title = "Not in History"
        text = f"{became}. {unsaved[:1].upper()}{unsaved[1:]}. {kept}"
        detail = became.partition(":")[0]
        if copied and detail == "Not pasted":
            detail = f"{detail}. {where}"
        pill = {"message": title, "detail": detail}
        error = f"{title}. {text}"
    notify(title, text, urgency="critical")
    publish(dict(ALLOW_ACCESSIBILITY) if allow else {"kind": "error", **pill})
    return error


def _announce_dictation(
    run: Finish, words: Words, saved: Saved, route: Route, rewrite: Rewrite | None, count: str
) -> None:
    refused = words.edit_refused
    fallback = rewrite.fallback if rewrite else None
    if (unclear := words.metadata.get("app_unclear")) and not fallback:
        fallback = f"“{unclear}” could be more than one app"
    if refused and not fallback:
        # Said as an edit, but the text before can't be checked: pasted as said.
        fallback = f"Not edited: {refused[:1].lower()}{refused[1:]}"
    undo = {"action": "undo_paste"} if route.paste else {}
    if _some_missing(run, words):
        # Before a rewrite that didn't happen: History says that too, and there the words are all
        # there. It also offers to transcribe the recording again. That a message wasn't sent
        # comes before both; History says that it was held for the words.
        done = "pasted" if route.paste else "copied"
        held = route.paste and words.metadata.get("send_held")  # copied, there is nothing to send
        run.notify(WORDS_MISSING, f"{count} {done}{', not sent' if held else ''}", urgency="low")
        message = count if route.paste else "Copied"
        detail = NOT_SENT if held else WORDS_MISSING
        if run.service.active is not None:
            undo = {}  # that has to wait until the recording under way is done
        # For a moment also while the next one records, as a failure is: nothing else says it then.
        run.service._say_now({"kind": "done", "message": message, "detail": detail, **undo})
        return
    if fallback:
        # The rewrite didn't happen: the pill says the text went in as spoken, and why.
        verb = "Pasted as spoken" if route.paste else "Copied as spoken"
        if rewrite is not None and rewrite.held:
            verb = KEPT  # the model answered, but its version is no edit (edit_guard)
        run.notify(verb, fallback, urgency="low")
        run.publish({"kind": "done", "message": verb, "detail": fallback, **undo})
        return
    run.notify("Dictation pasted", count, urgency="low")
    app = app_label(run.active.app_name)
    if not route.paste:
        detail = "Copied"
    elif words.metadata.get("send_held"):
        detail = NOT_SENT
    elif rewrite:
        detail = _rewrite_label(rewrite.metadata, app)
    else:
        detail = f"→ {app}" if app else ""
    look = run.service.look.offer(run, words, saved) if undo else {}
    run.publish({"kind": "done", "message": count, "detail": detail, **undo, **look})
    if route.paste and not look:  # the pill says one thing at a time
        return_key.pasted(run.service, run.active, run.publish)


def respond(run: Finish, words: Words, saved: Saved, delivery: Delivery) -> Response:
    """The answer to whoever asked for the stop."""

    if run.cancelled:
        status = "cancelled"
    elif delivery.held:
        status = "held"
    elif delivery.error:
        status = "failed"
    elif delivery.route is not None and delivery.route.paste and not delivery.aside:
        status = "pasted"
    else:
        status = "saved"
    return {
        "ok": not delivery.error,
        "state": "idle",
        "mode": run.mode,
        "text": words.text,
        "transcript_id": saved.transcript_id,
        "audio_path": str(saved.audio) if saved.audio else None,
        "note_path": str(saved.note) if saved.note else None,
        "metadata": _without_voiceprints(words.metadata),
        "error": delivery.error,
        "status": status,
    }


# ---- wording -----------------------------------------------------------------------------------


def words_label(count: int) -> str:
    return "1 word" if count == 1 else f"{count} words"


def length_label(seconds: float, *, short: bool = False) -> str:
    """About how long: "2 seconds", "25 minutes"; ``short``, for the pill: "2 s", "25 min"."""

    count, unit, brief = max(1, round(seconds)), "second", "s"
    if count >= 90:
        count, unit, brief = round(seconds / 60), "minute", "min"
    if short:
        return f"{count} {brief}"
    return unit if count == 1 else f"{count} {unit}s"


def app_label(name: str | None) -> str:
    """A readable app name for the overlay: X11 class names are often lower case."""

    if not name:
        return ""
    return name[:1].upper() + name[1:] if name.islower() else name


def _rewrite_label(record: dict[str, Any], app: str) -> str:
    """What the done pill says of a dictation the edit provider rewrote."""

    if record.get("kind") in {"transform", "mode"}:
        return str(record.get("name") or "Transformed")
    if record.get("kind") == "polish":
        return "Polished"
    return f"Rewritten for {app}" if app else "Rewritten"


def _without_voiceprints(metadata: dict[str, Any]) -> dict[str, Any]:
    """Metadata to hand back to a client: voices without their voiceprints."""

    voices = metadata.get("voices")
    if not isinstance(voices, dict):
        return metadata
    return {
        **metadata,
        "voices": {
            key: {k: v for k, v in value.items() if k != "embedding"}
            for key, value in voices.items()
        },
    }
