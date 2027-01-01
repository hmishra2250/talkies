"""Shift and the talk key: what is said corrects the last dictation, and is never new text.

The recording is made, stopped and transcribed as every other (finishing.py); from there it comes
here. Which words it is for is respeak.py's to find. The change is made in the app by the means a
spoken edit has (injector.replace_typed), which checks first that the dictation is still where it
was put. When it isn't, or can't be checked there (a terminal, another app in front), the corrected
text goes to the clipboard. History keeps the text as it was first pasted beside the corrected one.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from . import finishing, modes, questions, respeak, second_pill
from .edits import SpokenEdit
from .injector import InjectionError
from .platform import disk_full
from .project_words import ProjectWords
from .store import recording_sidecar
from .text import learn_corrections, vocabulary_terms

if TYPE_CHECKING:
    from .daemon import TalkiesService
    from .recording import ActiveRecording, Typed

LOG = logging.getLogger("talkies.daemon")

COMMANDS = frozenset(second_pill.ACTIONS)
# A dictation is still taken to be where it was put for this long; the app is asked either way.
IN_APP_SECONDS = 600.0
ANSWER_SECONDS = 60.0  # to say "the second", or to take a change back
PROJECT_NAMES = 3_000  # compared with what was said, one by one
KEPT_WORDS = 6  # more words than this that fit nowhere were most likely meant as a dictation
FIRST = re.compile(r"(?:the )?(?:one|1|first|1st)(?: one)?", re.IGNORECASE)
SECOND = re.compile(r"(?:the )?(?:two|to|too|2|second|2nd|last|other)(?: one)?", re.IGNORECASE)

Response = dict[str, Any]


@dataclass(frozen=True, slots=True)
class Last:
    """The last dictation as it stands."""

    transcript_id: int
    text: str
    typed: Typed | None  # where it is in the app; None: it can only be copied


@dataclass(frozen=True, slots=True)
class Choice:
    """Two places that fit, waiting for 1 or 2."""

    last: Last
    changes: tuple[respeak.Change, ...]
    at: float = field(default_factory=time.monotonic)


@dataclass(frozen=True, slots=True)
class Fix:
    """The correction made last, for the pill's Undo and Remember."""

    transcript_id: int
    before: str
    after: str
    label: str  # as History has it: "Kriya → Priya"
    typed: Typed | None  # None: it was copied
    pair: dict[str, str] | None = None  # for the dictionary
    lists: tuple[str, ...] = ("",)  # those it may be added to, a client's first (modes.learns)
    asked: bool = False  # which of two, on the pill
    at: float = field(default_factory=time.monotonic)


class SecondKey:
    def __init__(self, service: TalkiesService) -> None:
        self._service = service
        self.choice: Choice | None = None
        self.fix: Fix | None = None

    # ---- before and while it records ---------------------------------------------------------

    def last(self) -> Last | None:
        """The last dictation; None when there is none to correct (it was deleted, say)."""

        service, row = self._service, self._service.store.last_dictation()
        if row is None or row["status"] == "cancelled":
            return None
        text, number, typed = str(row["text"]), int(row["id"]), service._typed
        if (
            typed is not None
            and typed.transcript_id == number
            and time.monotonic() - typed.at <= IN_APP_SECONDS
            # Corrected in History since: that is the text to go on from, and isn't in the app.
            and any(_same(text, version) for version in typed.versions)
        ):
            return Last(number, typed.versions[-1], typed)
        return Last(number, text, None)

    def refuse(self) -> Response | None:
        """Why nothing can be corrected now, said on the pill before anything is recorded."""

        if self._service._finishing or self._service.active or self.last() is not None:
            return None
        message = "Nothing to correct yet"
        self._service._say({"kind": "quiet", "message": message})
        return {"ok": False, "error": message}

    def recording(self, active: ActiveRecording) -> dict[str, Any]:
        """The pill while the key is held: the end of what is being corrected."""

        if active.warning:
            return {"kind": second_pill.FIXING, "message": active.warning}
        last = None if self._service._finishing else self.last()  # one more is on its way
        return {"kind": second_pill.FIXING, "message": last.text if last else None}

    # ---- what was said -----------------------------------------------------------------------

    def finish(self, run: finishing.Finish, capture: finishing.Capture) -> Response:
        active = run.active
        if run.cancelled:
            self._let_go(active, capture)
            cancelled = {"kind": "quiet", "message": "Cancelled"}
            run.publish({"status": "hidden"} if active.dropped else cancelled)
            return self._answer("cancelled")
        words = finishing.recognise(run, capture)
        if not words.raw.strip():
            self._let_go(active, capture)
            run.publish({"kind": "quiet", "message": finishing.NOTHING_HEARD})
            return self._answer("empty")
        # Cleaned as a dictation is, but every word of it is about the one before.
        profile = replace(questions.answer_profile(run.profile), snippets={})
        words = finishing.normalise(run, words, profile)
        said = words.text.strip()
        LOG.info("Correction id=%s words=%d", active.capture_id, len(said.split()))
        if finishing.part_unheard(run, capture, words):
            self._let_go(active, capture)
            return self._nothing("Not changed", "Say it once more")
        self._let_go(active, capture)
        if answered := self._chosen_aloud(said):
            return answered
        self.choice = None
        last = self.last()
        if last is None:
            return self._nothing("Nothing to correct yet")
        found = respeak.match(
            said,
            last.text,
            spellings=self._spellings(active, last),
            previous=self._before(last),
            raw=words.raw,
        )
        return self._act(found, last, active, words)

    def _act(
        self,
        found: respeak.Found,
        last: Last,
        active: ActiveRecording,
        words: finishing.Words,
    ) -> Response:
        said = second_pill.short(found.said)
        if found.kind == respeak.CHANGE:
            return self._change(last, found.changes[0])
        if found.kind == respeak.CHOOSE:
            with self._service._privacy_lock:
                if not self._source_exists(last.transcript_id):
                    return {"ok": False, "error": "That recording no longer exists"}
                self.choice = Choice(last, found.changes)
            places = [change.where for change in found.changes]
            self._service._say(
                {
                    "kind": second_pill.CHOOSE,
                    "places": places,
                    "action": "choose_1",
                    "second_action": "choose_2",
                }
            )
            return self._answer("choose", places=places)
        if found.kind == respeak.COMMAND:
            assert found.result is not None
            result = found.result
            if result.text == last.text:
                return self._nothing(result.message, result.detail)
            return self._make(last, result.text, found.command or said, shown=result.message)
        if found.kind == respeak.SAME:
            return self._nothing(f"“{said}” is there already")
        if not said:
            return self._nothing("Nothing changed")
        # Perhaps meant as a dictation, begun with the wrong keys: no word said is thrown away.
        # A few that were a try at a correction don't fill History: they are among the discarded.
        few = len(found.said.split()) <= KEPT_WORDS
        kept = self._keep(active, words, "cancelled" if few else "saved")
        where = (
            "" if kept is None else "In History, Discarded" if few else "Your words are in History"
        )
        if not few:
            return self._nothing("Not changed", where, transcript_id=kept)
        if fits := re.fullmatch(r"It (fits in \d+ places)", found.why):
            return self._nothing(f"“{said}” {fits.group(1)}", where, transcript_id=kept)
        return self._nothing(f"Nothing sounds like “{said}”", where, transcript_id=kept)

    def _chosen_aloud(self, said: str) -> Response | None:
        """ "The second", said with the same key while the pill asks which."""

        asked, plain = self.choice or self._asked(), said.strip(" .,!?")
        if asked is None or time.monotonic() - asked.at > ANSWER_SECONDS:
            return None
        for number, pattern in enumerate((FIRST, SECOND)):
            if pattern.fullmatch(plain):
                return self._choose(number)
        return None

    def _spellings(self, active: ActiveRecording, last: Last) -> list[str]:
        """How names are written, by who knows best: the dictionaries the dictation was spelled
        with, the project in front, then what its window showed."""

        config = self._service.config
        words, _lists = self._service.learns(last.transcript_id)
        terms = vocabulary_terms(config.transcription.initial_prompt, words)
        front = ProjectWords.front(active.project)
        if front is not None:
            names = [name.text for name in front.project.names if len(name.text) > 2]
            terms += names[:PROJECT_NAMES]
        if config.behavior.context_awareness:
            terms += self._service._context_terms(active)
        return list(dict.fromkeys(terms))

    def _before(self, last: Last) -> str | None:
        if last.typed is not None and len(last.typed.versions) > 1:
            return last.typed.versions[-2]
        fix = self.fix
        return fix.before if fix and fix.after == last.text else None

    # ---- the buttons -------------------------------------------------------------------------

    def handle(self, command: str) -> Response:
        if command in {"choose_1", "choose_2"}:
            return self._choose(int(command[-1]) - 1)
        return self._undo() if command == "undo_fix" else self._remember()

    def _asked(self) -> Fix | None:
        """The correction whose word waits for which of two dictionaries it goes to."""

        fix = self.fix
        return fix if fix is not None and fix.asked and fix.pair is not None else None

    def _choose(self, number: int) -> Response:
        if self.choice is None and (fix := self._asked()) is not None:
            return self._add(fix, fix.lists[number])
        choice, self.choice = self.choice, None
        if choice is None or number >= len(choice.changes):
            return {"ok": False, "error": "Nothing to choose between"}
        last = self.last()
        if last is None or last.text != choice.last.text:
            return self._nothing("Not changed", "The dictation has changed")
        return self._change(last, choice.changes[number])

    def _undo(self) -> Response:
        with self._service._privacy_lock:
            return self._undo_current()

    def _undo_current(self) -> Response:
        fix, self.fix = self.fix, None
        last = self.last()
        if fix is None or last is None or last.text != fix.after:
            return {"ok": False, "error": "Nothing to undo"}
        if time.monotonic() - fix.at > ANSWER_SECONDS:
            return {"ok": False, "error": "Nothing to undo"}
        in_app, failed = self._put(last, fix.before)
        if failed:
            return failed
        if in_app and last.typed is not None:
            last.typed.versions.pop()
        self._forget(fix)
        record = self._record_of(fix.transcript_id)
        edits = record.get("edits") or []
        if len(edits) > 1:
            record["edits"] = edits[:-1]
        else:
            record["undone"] = True  # History says that it was edited, then put back
        try:
            self._service.store.record_spoken_edit(fix.transcript_id, fix.before, record)
        except sqlite3.Error as exc:
            LOG.warning("Undo not saved in History: %s", exc)
        self._service._say(
            {
                "kind": "quiet",
                "message": "Change undone",
                "detail": "" if in_app else "On the clipboard",
            }
        )
        return self._answer("undone", text=fix.before, transcript_id=fix.transcript_id)

    def _remember(self) -> Response:
        fix = self.fix
        if fix is None or fix.pair is None:
            return {"ok": False, "error": "Nothing to remember"}
        if len(fix.lists) == 1:
            return self._add(fix, fix.lists[0])
        with self._service._privacy_lock:
            if self.fix is not fix or not self._source_exists(fix.transcript_id):
                if self.fix is fix:
                    self.fix = None
                return {"ok": False, "error": "That recording no longer exists"}
            if len(fix.lists) > 2:  # more than the pill has buttons for: the window has them all
                message = "Choose its dictionary"
                self._service._say(
                    {
                        "kind": "quiet",
                        "message": message,
                        "detail": "Talkies › Dictionary asks which",
                    }
                )
                return {"ok": True, "status": "choose", "lists": list(fix.lists)}
            self.choice, self.fix = None, replace(fix, asked=True, at=time.monotonic())
            places = [name or second_pill.PERSONAL for name in fix.lists]
            self._service._say(
                {
                    "kind": second_pill.CHOOSE,
                    "message": "Add it to",
                    "places": places,
                    "adding": True,
                    "action": "choose_1",
                    "second_action": "choose_2",
                }
            )
            return {"ok": True, "status": "choose", "lists": list(fix.lists)}

    def _add(self, fix: Fix, name: str) -> Response:
        with self._service._privacy_lock:
            if not self._source_exists(fix.transcript_id):
                return {"ok": False, "error": "That recording no longer exists"}
            return self._add_current(fix, name)

    def _add_current(self, fix: Fix, name: str) -> Response:
        """The corrected word into the client's dictionary ``name``, or the personal one ("")."""

        assert fix.pair is not None
        heard, written = fix.pair["heard"], fix.pair["written"]
        try:
            if name:
                self._service.change_list(name, {heard: written})
            else:
                self._service.update_replacement(heard, written)
        except (ValueError, OSError) as exc:
            self._service._say({"kind": "error", "message": "Not remembered", "detail": str(exc)})
            return {"ok": False, "error": str(exc)}
        self.fix = replace(fix, pair=None)
        where = second_pill.short(name) if name else "your dictionary"
        self._service._say({"kind": "done", "message": f"Added to {where}"})
        return {"ok": True, **fix.pair}

    # ---- making it ---------------------------------------------------------------------------

    def _change(self, last: Last, change: respeak.Change) -> Response:
        label = f"{change.old}{second_pill.ARROW}{change.new}" if change.old else change.new
        return self._make(last, change.text, label, old=change.old, shown=change.new, learn=True)

    def _make(
        self, last: Last, text: str, label: str, *, shown: str, old: str = "", learn: bool = False
    ) -> Response:
        with self._service._privacy_lock:
            if not self._source_exists(last.transcript_id):
                return {"ok": False, "error": "That recording no longer exists"}
            return self._make_current(last, text, label, shown=shown, old=old, learn=learn)

    def _source_exists(self, transcript_id: int) -> bool:
        row = self._service.store.get(transcript_id)
        return bool(
            row
            and row.get("status") != "cancelled"
            and transcript_id not in self._service._deleting
        )

    def _make_current(
        self,
        last: Last,
        text: str,
        label: str,
        *,
        shown: str,
        old: str = "",
        learn: bool = False,
    ) -> Response:
        """The dictation as corrected, in the app or on the clipboard, in History and on the
        pill."""

        service = self._service
        original = last.typed.versions[0] if last.typed else last.text
        in_app, failed = self._put(last, text)
        if failed:
            return failed
        if in_app and last.typed is not None:
            last.typed.versions.append(text)
        if not in_app or not text:
            # The app still has the old words, or none: nothing there is Talkies' to edit now.
            service._typed = None
        pair, lists = self._to_learn(last, text) if learn else (None, ("",))
        in_field = last.typed if in_app else None
        fix = Fix(last.transcript_id, last.text, text, label, in_field, pair, lists)
        self.fix = fix if text else None  # a deleted one is taken back with "undo" in History
        told = "" if in_app else "On the clipboard"
        try:
            service._record_edit(last.transcript_id, SpokenEdit("respeak", label), text, original)
        except sqlite3.Error as exc:
            LOG.warning("Correction not saved in History: %s", exc)
            told = "Not in History"
        offers = [
            *(["undo_fix"] if text and in_app else []),
            *(["remember_fix"] if pair else []),
        ]
        service._say(
            {
                "kind": second_pill.FIXED,
                "old": old,
                "message": shown,
                "detail": told,
                "action": offers[0] if offers else "",
                "second_action": offers[1] if len(offers) > 1 else "",
            }
        )
        return self._answer(
            "corrected",
            text=text,
            transcript_id=last.transcript_id,
            delivery="app" if in_app else "clipboard",
            metadata={"spoken_edit": label},
        )

    def _put(self, last: Last, text: str) -> tuple[bool, Response | None]:
        """Whether the corrected text is in the app; else it is on the clipboard. What to
        answer instead when it is neither."""

        injector, typed = self._service.injector, last.typed
        why = "It isn't where Talkies put it"
        if typed is not None:
            try:
                injector.replace_typed(last.text, text, target=typed.target, field=typed.field)
                return True, None
            except InjectionError as exc:
                why = str(exc)
        LOG.info("Correction not made in the app: %s", why)
        if not text:
            return False, self._nothing("Not deleted", why)
        try:
            injector.inject(text, paste=False)
        except InjectionError as exc:
            self._service._say({"kind": "error", "message": "Not changed", "detail": str(exc)})
            return False, {**self._answer("failed"), "ok": False, "error": str(exc)}
        return False, None

    def _to_learn(self, last: Last, text: str) -> tuple[dict[str, str] | None, tuple[str, ...]]:
        """The word to offer to the dictionary, if the change is one, and the dictionaries of the
        dictation's mode it may go to: kept with those that fixes made in the app suggest, so
        that the window offers it as well."""

        service = self._service
        source = service._begin_learning(last.transcript_id)
        if source is None:
            return None, ()
        try:
            replacements, lists = service.learns(last.transcript_id)
            known = vocabulary_terms(service.config.transcription.initial_prompt, replacements)
            pairs = modes.offered(learn_corrections(last.text, text, replacements, known), lists)
            if len(pairs) != 1:
                return None, lists
            if service.unwanted(pairs[0]):
                return None, lists
            pair = {"heard": pairs[0]["heard"], "written": pairs[0]["written"]}
            with service._learned_lock:
                if not service._learning_valid_locked(last.transcript_id, source):
                    return None, lists
                if not service._offers(pairs[0]):
                    item = {**pairs[0], "transcript_id": last.transcript_id, "app": None}
                    service._learned.append(item)
                    service._learned_revision += 1
            return pair, lists
        finally:
            service._end_learning(last.transcript_id, source[0])

    def _forget(self, fix: Fix) -> None:
        if fix.pair is not None:
            self._service.dismiss_learned(fix.pair["heard"], fix.pair["written"], list(fix.lists))

    def _record_of(self, transcript_id: int) -> dict[str, Any]:
        row = self._service.store.get(transcript_id) or {}
        metadata = json.loads(str(row.get("metadata_json") or "{}"))
        return dict(metadata.get("spoken_edit") or {})

    # ---- the rest ----------------------------------------------------------------------------

    def _keep(self, active: ActiveRecording, words: finishing.Words, status: str) -> int | None:
        """Words that fit nowhere: perhaps a dictation begun with the wrong keys."""

        try:
            number = self._service.store.save(
                mode="dictation",
                text=words.text,
                audio_path=None,
                note_path=None,
                metadata={**words.metadata, "not_a_correction": True},
                status=status,
                raw_text=words.raw,
                duration_seconds=active.recorded or 0.0,
                app_name=active.app_name,
            )
        except (sqlite3.Error, OSError) as exc:
            LOG.warning("Words not kept (disk full: %s): %s", disk_full(exc), exc)
            return None
        active.history_saved = True
        return number

    def _nothing(self, message: str, detail: str = "", **answer: Any) -> Response:
        self._service._say({"kind": "quiet", "message": message, "detail": detail})
        return self._answer("unchanged", reason=message, **answer)

    @staticmethod
    def _answer(status: str, **more: Any) -> Response:
        return {
            "ok": True,
            "state": "idle",
            "mode": "dictation",
            "text": "",
            "transcript_id": None,
            "audio_path": None,
            "note_path": None,
            "metadata": {},
            "error": None,
            "status": status,
            **more,
        }

    @staticmethod
    def _let_go(active: ActiveRecording, capture: finishing.Capture) -> None:
        """A correction is no dictation: its sound isn't kept."""

        active.let_go = True
        recording_sidecar(capture.path).unlink(missing_ok=True)
        capture.path.unlink(missing_ok=True)


def _same(one: str, other: str) -> bool:
    """A dictation as History has it and as it was pasted may differ in how it begins."""

    return one.strip().casefold() == other.strip().casefold()
