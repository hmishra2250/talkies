"""The list on the Dictionary page: "Talkies keeps misspelling these. Add them?".

misspelled.py finds them in History; this decides when to look, keeps what the user turned down, and
adds what they accept. It looks when the page is opened, and at most once a day after a dictation,
so that it can say that there is something to answer (not when "Learns from your fixes" is off).
Nothing is added without a click.

It also keeps which fixes the user doesn't want offered again ("Don't suggest again", daemon.py).

What was turned down is kept in a private file on this computer, with when Talkies last looked. The
names it has told the user about are kept there as digests: History can be deleted, and nothing from
it should stay behind that the user didn't answer. The log gets counts and never a word.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from . import words
from .config import Config, state_dir
from .misspelled import DICTIONARY, FORMS, Dictated, Offer, find, squashed
from .text import vocabulary_terms

LOG = logging.getLogger(__name__)

LOOK_AGAIN_SECONDS = 24 * 3600.0  # by itself, after a dictation
TELL_AGAIN_SECONDS = 7 * 24 * 3600.0
WORTH_TELLING = 5  # words that would have been right with what is on the list
REFUSED_KEPT = 5000
# How long Insights says how a name that was added has done since, and of how many.
ADDED_DAYS = 30
ADDED_KEPT = 20


class DictionaryOffers:
    """``rows`` reads History, newest last, ``mark`` tells cheaply whether it has changed,
    ``add`` puts entries in the dictionary, ``tell`` says there is something to answer, and
    ``busy`` is whether a recording should have the computer to itself."""

    def __init__(
        self,
        rows: Callable[[], Iterable[Dictated]],
        mark: Callable[[], object],
        config: Callable[[], Config],
        add: Callable[[Mapping[str, str]], object],
        tell: Callable[[], object] = lambda: None,
        busy: Callable[[], bool] = lambda: False,
        path: Path | None = None,
    ) -> None:
        self._rows, self._mark, self._config = rows, mark, config
        self._add, self._tell, self._busy = add, tell, busy
        self._path = path or state_dir() / "dictionary-offers.json"
        self._lock = threading.Lock()
        self._offers: list[Offer] = []
        self._looked_at: object = None  # what History and the dictionary were, last time
        self._looking = False
        self._answers = 0  # given so far: a look that one came in during is done again
        self.revision = 0  # changes when the list does
        self._counted: tuple[object, list[dict[str, Any]]] | None = None  # _since(), and of what

    # ---- looking ---------------------------------------------------------------------------------

    def after_dictation(self) -> None:
        """Look once a day, in the background, and tell the user if it is worth their while."""

        if not self._config().behavior.learn_from_edits:
            return
        kept = self._read()
        if 0 <= time.time() - _number(kept.get("looked")) < LOOK_AGAIN_SECONDS:
            return
        self._start(self._look_and_tell)

    def _start(self, look: Callable[[], None], *, when_stale: bool = False) -> None:
        with self._lock:
            # Asked together: a look that ends between the two questions would be done again.
            if self._looking or (when_stale and self._looked_at == self._now()):
                return
            self._looking = True

        def work() -> None:
            try:
                look()
            except Exception as exc:  # noqa: BLE001 - a list of suggestions is optional
                LOG.warning("Looking for misspelled words failed: %s", type(exc).__name__)
                with contextlib.suppress(Exception):  # not again until something has changed
                    now = self._now()
                    with self._lock:
                        self._looked_at = now
            finally:
                with self._lock:
                    self._looking = False
                    self.revision += 1

        threading.Thread(target=work, name="talkies-misspelled", daemon=True).start()

    def _look(self, *, gently: bool = False) -> None:
        while not self._looked(gently):
            pass

    def _looked(self, gently: bool) -> bool:
        """Look once; False when an answer came in meanwhile, which this look knew nothing of."""

        with self._lock:
            answers = self._answers
        config = self._config()
        now = self._now()
        refused = set(map(str, self._read().get("refused") or ()))
        vocabulary = vocabulary_terms(config.transcription.initial_prompt, config.replacements)
        started = time.monotonic()
        offers = find(
            self._rows(),
            config.replacements,
            vocabulary,
            refused,
            pause=self._give_way if gently else lambda: None,
        )
        with self._lock:
            if self._answers != answers:
                return False
            self._offers, self._looked_at = offers, now
        LOG.info(
            "Looked for misspelled words: %d to offer, %.1fs",
            len(offers),
            time.monotonic() - started,
        )
        return True

    def _give_way(self) -> None:
        """Nobody waits for this: a dictation goes first."""

        time.sleep(0.01)
        until = time.monotonic() + 600
        while self._busy() and time.monotonic() < until:
            time.sleep(0.5)

    def _look_and_tell(self) -> None:
        self._change(looked=time.time())
        self._look(gently=True)
        kept = self._read()
        told = set(map(str, kept.get("told") or ()))
        new = [offer for offer in self._offers if _digest(offer.name) not in told]
        if sum(offer.repairs for offer in new) < WORTH_TELLING:
            return
        if 0 <= time.time() - _number(kept.get("told_at")) < TELL_AGAIN_SECONDS:
            return
        named = list(told | {_digest(offer.name) for offer in self._offers})
        self._change(told=named[-REFUSED_KEPT:], told_at=time.time())
        self._tell()

    def _now(self) -> object:
        config = self._config()
        return self._mark(), dict(config.replacements), config.transcription.initial_prompt

    # ---- the window ------------------------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        """The list, and whether Talkies is still looking. Asked for by the Dictionary page, which
        is what starts a look when there is something new to look at."""

        self._start(self._look, when_stale=True)
        with self._lock:
            return {
                "ok": True,
                "looking": self._looking,
                "revision": self.revision,
                "offers": [
                    {
                        "name": offer.name,
                        "source": offer.source,
                        "right": offer.right,
                        "forms": [
                            {
                                "written": form.written,
                                "count": form.count,
                                "ordinary": form.ordinary,
                            }
                            for form in offer.forms
                        ],
                    }
                    for offer in self._offers
                ],
                "added": self._since(),
            }

    def _remember(self, name: str, forms: list[str], wrong: int) -> None:
        """A name was added, and how often it had been wrong: Insights says how it did since."""

        with self._lock:
            kept = self._read()
            added = [each for each in kept.get("added") or () if _added(each)]
            added = [each for each in added if each["name"] != name]
            added.append({"name": name, "forms": forms[:FORMS], "wrong": wrong, "at": time.time()})
            self._write({**kept, "added": added[-ADDED_KEPT:]})

    def _since(self) -> list[dict[str, Any]]:
        """The names added in the last ADDED_DAYS, newest first: how often each was wrong before,
        and how often it was written wrong and right on the days since. Under the lock."""

        begun = time.time() - ADDED_DAYS * 86400
        added = [each for each in self._read().get("added") or () if _added(each)]
        added = [each for each in added if each["at"] >= begun]
        if not added:
            return []
        mark = (self._mark(), [each["at"] for each in added])
        if self._counted and self._counted[0] == mark:
            return self._counted[1]
        rows = list(self._rows())
        counted = []
        for each in reversed(added):
            day = datetime.fromtimestamp(each["at"]).date().isoformat()
            text = "\n".join(row.text for row in rows if row.day > day)
            wrong = sum(_times(form, text) for form in each["forms"])
            counted.append(
                {
                    "name": each["name"],
                    "before": each["wrong"],
                    "day": day,
                    "wrong": wrong,
                    "right": _times(each["name"], text),
                }
            )
        self._counted = (mark, counted)
        return counted

    def accept(self, offered: str, name: str, forms: Iterable[str]) -> None:
        """Add ``name`` with the forms ticked. The others are not offered again."""

        offer = self._offer(offered)
        name = " ".join(name.split())
        if not name or len(name) > 100:
            raise ValueError("Type how it is spelled (up to 100 characters)")
        ticked = {form for form in forms if any(form == each.written for each in offer.forms)}
        entries = {form: name for form in ticked if form != name}
        # The guess was itself one of the misspellings: "Tomash", which the user made "Tomasz".
        if offer.right and offer.source != DICTIONARY and squashed(offer.name) != squashed(name):
            entries[offer.name] = name
        # On its own too: its capitals and spacing, and what sounds near it, are put right.
        entries[name] = name
        self._add(entries)
        wrong = sum(form.count for form in offer.forms if form.written in ticked)
        if wrong:
            self._remember(name, sorted(ticked), wrong)
        words.remember(entries, words.FOUND, self._config().replacements)
        self._refuse(form.written for form in offer.forms if form.written not in ticked)
        self._drop(offer)

    def refuse(self, offered: str) -> None:
        """ "Leave it", for good."""

        offer = self._offer(offered)
        said = [form.written for form in offer.forms]
        if offer.source != DICTIONARY:  # a word of theirs can still get other forms
            said.append(offer.name)
        self._refuse(said, sure=True)
        self._drop(offer)

    def command(self, request: Mapping[str, Any]) -> dict[str, Any]:
        """A request from the window: the list, after what it asks to change."""

        do = request.get("do")
        offered = str(request.get("offered") or "")
        if do == "add":
            forms = request.get("forms")
            if not isinstance(forms, list) or not all(isinstance(form, str) for form in forms):
                raise ValueError("Which forms to add is missing")
            self.accept(offered, str(request.get("name") or ""), forms)
        elif do == "refuse":
            self.refuse(offered)
        elif do is not None:
            raise ValueError("Unknown request")
        return self.status()

    def _offer(self, name: str) -> Offer:
        with self._lock:
            for offer in self._offers:
                if offer.name == name:
                    return offer
        raise ValueError("That word is no longer on the list")

    def _drop(self, offer: Offer) -> None:
        now = self._now()
        with self._lock:
            self._offers = [each for each in self._offers if each.name != offer.name]
            self._answers += 1
            # Looked at as it is now: the rest of the list stays as the user is reading it.
            self._looked_at = now
            self.revision += 1

    # ---- what is kept ----------------------------------------------------------------------------

    def _refuse(self, words: Iterable[str], *, sure: bool = False) -> None:
        with self._lock:
            kept = self._read()
            refused = [str(word) for word in kept.get("refused") or ()]
            refused += [word for word in map(squashed, words) if word and word not in refused]
            self._write({**kept, "refused": refused[-REFUSED_KEPT:]}, sure=sure)

    def refuse_fix(self, heard: str, written: str, lists: Iterable[str]) -> None:
        """A fix made in an app that isn't to be offered for these dictionaries again."""

        fix = [heard.casefold(), written, *lists]
        with self._lock:
            kept = self._read()
            fixes = [each for each in kept.get("fixes") or () if each != fix]
            self._write({**kept, "fixes": [*fixes, fix][-REFUSED_KEPT:]}, sure=True)

    def refused_fixes(self) -> list[list[str]]:
        """Each as [heard, written, dictionary, ...]."""

        return self._read().get("fixes") or []

    def offer_fixes_again(self) -> None:
        with self._lock:
            self._write({**self._read(), "fixes": []}, sure=True)

    def _change(self, **values: object) -> None:
        with self._lock:
            self._write({**self._read(), **values})

    def _read(self) -> dict[str, Any]:
        with contextlib.suppress(OSError, ValueError):
            kept = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(kept, dict):
                return {
                    key: value
                    for key, value in kept.items()
                    if isinstance(
                        value,
                        list if key in ("refused", "told", "added", "fixes") else (int, float),
                    )
                }
        return {}

    def _write(self, kept: Mapping[str, Any], *, sure: bool = False) -> None:
        """``sure``: an answer of the user's, who is told when it can't be kept."""

        self._path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = self._path.with_suffix(".tmp")
        with contextlib.nullcontext() if sure else contextlib.suppress(OSError):
            handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                json.dump(dict(kept), file, ensure_ascii=False)
            os.replace(temporary, self._path)


def _digest(name: str) -> str:
    """Tells whether a name was among those told of, without the file saying which they were."""

    return hashlib.sha256(squashed(name).encode()).hexdigest()[:16]


def _added(each: object) -> bool:
    """Whether an entry of the kept list can be read: the file may have been edited by hand."""

    return (
        isinstance(each, dict)
        and isinstance(each.get("name"), str)
        and isinstance(each.get("forms"), list)
        and all(isinstance(form, str) for form in each["forms"])
        and isinstance(each.get("wrong"), int)
        and isinstance(each.get("at"), (int, float))
    )


def _times(word: str, text: str) -> int:
    """How often ``word`` stands in ``text`` as it is written: "ghostty" isn't "Ghostty"."""

    return len(re.findall(rf"(?<!\w){re.escape(word)}(?!\w)", text))


def _number(value: object) -> float:
    return float(value) if isinstance(value, (int, float)) else 0.0
