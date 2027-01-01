"""The Dictionary page's list of misspelled names: when Talkies looks, and what an answer does."""

import errno
import json
import stat
import threading
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest
from test_misspelled import TOMASZ, said, word_list  # noqa: F401 - the same few words everywhere
from test_service import service

from talkies import daemon, dictionary_offers
from talkies.config import Config, load_config
from talkies.dictionary_offers import DictionaryOffers
from talkies.text import normalize_text


def until(done, seconds: float = 20.0) -> None:
    end = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < end, "too long"
        time.sleep(0.01)


class Offers(DictionaryOffers):
    def __init__(self, folder: Path, rows=TOMASZ) -> None:
        self.settings = Config()
        self.rows, self.looks, self.times = list(rows), 0, 0
        super().__init__(
            self.read,
            lambda: len(self.rows),
            lambda: self.settings,
            lambda entries: self.settings.replacements.update(entries),
            self.told,
            path=folder / "state/dictionary-offers.json",
        )

    def read(self):
        self.looks += 1
        return self.rows

    def told(self) -> None:
        self.times += 1

    def listed(self) -> list[dict]:
        self.status()
        until(lambda: not self._looking)
        return self.status()["offers"]

    @property
    def kept(self) -> dict:
        return json.loads(self._path.read_text())


class TestTheList:
    def test_it_is_looked_for_when_asked_and_again_only_when_something_changed(
        self, tmp_path: Path
    ) -> None:
        offers = Offers(tmp_path)
        first = offers.status()
        assert first["looking"] or first["offers"]  # a short look may be over already
        (offer,) = offers.listed()
        assert (offer["name"], offer["source"], offer["right"]) == ("Tomash", "guess", 2)
        assert offer["forms"] == [
            {"written": "Tomaz", "count": 2, "ordinary": False},
            {"written": "Tomasch", "count": 1, "ordinary": False},
        ]
        offers.listed()
        assert offers.looks == 1
        offers.rows.append(TOMASZ[0])
        offers.listed()
        assert offers.looks == 2

    def test_a_look_that_ends_while_the_list_is_asked_for_is_not_done_again(
        self, tmp_path: Path
    ) -> None:
        class Slow(Offers):
            finish = threading.Event()

            def read(self):
                self.finish.wait(20)
                return super().read()

            def _start(self, *asked, **how) -> None:
                if self._looking:  # it ends just as the page asks
                    self.finish.set()
                    until(lambda: not self._looking)
                super()._start(*asked, **how)

        offers = Slow(tmp_path)
        assert offers.status()["looking"]
        assert not offers.status()["looking"]
        assert offers.looks == 1

    def test_the_guess_corrected_is_one_of_the_misspellings(self, tmp_path: Path) -> None:
        offers = Offers(tmp_path)
        offers.listed()
        offers.command(
            {"do": "add", "offered": "Tomash", "name": " Tomasz ", "forms": ["Tomaz", "Tomasch"]}
        )
        words = dict.fromkeys(("Tomash", "Tomaz", "Tomasch", "Tomasz"), "Tomasz")
        assert offers.settings.replacements == words
        assert offers.listed() == []

    def test_a_form_left_unticked_is_not_added_nor_offered_again(self, tmp_path: Path) -> None:
        offers = Offers(tmp_path)
        offers.listed()
        offers.accept("Tomash", "Tomash", ["Tomaz", "never offered"])
        assert offers.settings.replacements == {"Tomaz": "Tomash", "Tomash": "Tomash"}
        assert offers.kept["refused"] == ["tomasch"]
        offers.rows.append(TOMASZ[3])
        assert offers.listed() == []

    def test_a_name_put_right_says_how_it_did_on_the_days_since(self, tmp_path: Path) -> None:
        offers = Offers(tmp_path)
        offers.listed()
        assert offers.status()["added"] == []
        offers.accept("Tomash", "Tomasz", ["Tomaz", "Tomasch"])
        (one,) = offers.status()["added"]
        assert (one["name"], one["before"], one["wrong"], one["right"]) == ("Tomasz", 3, 0, 0)
        # Two days pass, with the name said again: twice right, once still wrong.
        file = offers.kept
        file["added"][0]["at"] -= 2 * 86400
        offers._path.write_text(json.dumps(file))
        today = datetime.now().date().isoformat()
        said_since = ("Ask Tomasz.", "Tomasz agrees.", "Tomaz wrote it.", "Tomazs isn’t him.")
        offers.rows += [replace(TOMASZ[0], text=text, day=today) for text in said_since]
        (one,) = offers.status()["added"]
        assert (one["before"], one["wrong"], one["right"]) == (3, 1, 2)
        file["added"].append({"name": 3})  # edited by hand
        offers._path.write_text(json.dumps(file))
        assert len(offers.status()["added"]) == 1

    def test_not_this_one_sticks(self, tmp_path: Path) -> None:
        offers = Offers(tmp_path)
        offers.listed()
        assert offers.command({"do": "refuse", "offered": "Tomash"})["offers"] == []
        assert stat.S_IMODE(offers._path.stat().st_mode) == 0o600
        again = Offers(tmp_path)  # Talkies restarted
        assert again.listed() == []
        assert again.settings.replacements == {}

    def test_an_answer_that_cant_be_kept_is_not_taken(self, tmp_path: Path, monkeypatch) -> None:
        offers = Offers(tmp_path)
        offers.listed()
        offers.refuse_fix("kriya", "Priya", [""])

        def full(*_args) -> None:
            raise OSError(errno.ENOSPC, "No space left on device")

        with monkeypatch.context() as disk:
            disk.setattr(dictionary_offers.os, "replace", full)
            for answer in (
                lambda: offers.refuse("Tomash"),
                lambda: offers.refuse_fix("zephyr in", "Zephyrine", [""]),
                offers.offer_fixes_again,
            ):
                with pytest.raises(OSError):
                    answer()
            offers._change(looked=1.0)  # not an answer: nobody is told
        assert [offer["name"] for offer in offers.status()["offers"]] == ["Tomash"]
        assert offers.refused_fixes() == [["kriya", "Priya", ""]]

    def test_answers_that_make_no_sense(self, tmp_path: Path) -> None:
        offers = Offers(tmp_path)
        offers.listed()
        for request in (
            {"do": "add", "offered": "Tomash", "name": "  ", "forms": []},
            {"do": "add", "offered": "Nobody", "name": "Nobody", "forms": []},
            {"do": "add", "offered": "Tomash", "name": "Tomasz"},
            {"do": "refuse", "offered": "Nobody"},
            {"do": "everything"},
        ):
            with pytest.raises(ValueError):
                offers.command(request)
        assert offers.settings.replacements == {} and len(offers.status()["offers"]) == 1

    def test_a_damaged_file_is_started_again(self, tmp_path: Path) -> None:
        offers = Offers(tmp_path)
        offers._path.parent.mkdir(parents=True)
        for broken in ("{", "[]", '{"refused": 3, "looked": "x", "told": {}}'):
            offers._path.write_text(broken)
            assert offers._read() == {}
        assert len(offers.listed()) == 1


class TestByItself:
    @pytest.fixture(autouse=True)
    def at_once(self, monkeypatch) -> None:
        monkeypatch.setattr(DictionaryOffers, "_give_way", lambda _: None)

    def dictate(self, offers: Offers) -> None:
        offers.after_dictation()
        until(lambda: not offers._looking)

    def test_once_a_day_and_the_user_is_told_once(self, tmp_path: Path) -> None:
        offers = Offers(tmp_path, [*TOMASZ, *TOMASZ])
        self.dictate(offers)
        self.dictate(offers)
        assert (offers.looks, offers.times) == (1, 1)
        offers._change(looked=0)  # the next day
        self.dictate(offers)
        assert (offers.looks, offers.times) == (2, 1)
        offers._change(looked=0, told_at=0)  # and weeks later, with nothing new
        self.dictate(offers)
        assert (offers.looks, offers.times) == (3, 1)

    def test_a_few_words_are_not_worth_a_notification(self, tmp_path: Path) -> None:
        offers = Offers(tmp_path)
        self.dictate(offers)
        assert (offers.looks, offers.times) == (1, 0)
        assert len(offers.status()["offers"]) == 1  # the page has them all the same

    def test_not_when_learning_is_off(self, tmp_path: Path) -> None:
        offers = Offers(tmp_path)
        offers.settings.behavior.learn_from_edits = False
        self.dictate(offers)
        assert offers.looks == 0 and not offers._path.exists()

    def test_a_failure_is_only_logged_without_words(self, tmp_path: Path, caplog) -> None:
        offers = Offers(tmp_path, [None])
        with caplog.at_level("INFO"):
            self.dictate(offers)
        assert "Looking for misspelled words failed: AttributeError" in caplog.text
        assert offers.status()["offers"] == []

    def test_a_dictation_goes_first(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.undo()
        slept = []
        monkeypatch.setattr(dictionary_offers.time, "sleep", slept.append)
        offers = Offers(tmp_path)
        busy = iter([True, True, False])
        offers._busy = lambda: next(busy)
        offers._give_way()
        assert slept == [0.01, 0.5, 0.5]


def test_through_the_service(tmp_path: Path, monkeypatch) -> None:
    told = []
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(daemon, "notify", lambda *args, **_: told.append(args))
    kept = {"mode": "dictation", "audio_path": None, "note_path": None, "metadata": {}}
    from datetime import datetime, timedelta

    now = datetime.now().astimezone()
    for index, item in enumerate(TOMASZ):
        instance.store.save(text=item.text, created_at=now - timedelta(days=9 - index), **kept)
    instance.store.save(text="Tomosh Tomosh Tomosh", **{**kept, "metadata": {"private": True}})
    learned = {"heard": "Tomaz", "written": "Tomasz", "transcript_id": 1, "app": None}
    instance._learned = [learned, {**learned, "heard": "Kriya"}]
    assert instance.handle({"command": "misspelled"})["ok"]
    until(lambda: not instance.handle({"command": "misspelled"})["looking"])
    (offer,) = instance.handle({"command": "misspelled"})["offers"]
    assert [form["written"] for form in offer["forms"]] == ["Tomaz", "Tomasch"]
    before = instance.status()["misspelled_revision"]
    answer = instance.handle(
        {
            "command": "misspelled",
            "do": "add",
            "offered": "Tomash",
            "name": "Tomasz",
            "forms": ["Tomaz", "Tomasch"],
        }
    )
    assert answer["ok"] and answer["offers"] == []
    assert instance.status()["misspelled_revision"] > before
    assert load_config().replacements["Tomasch"] == "Tomasz"
    assert [item["heard"] for item in instance._learned] == ["Kriya"]
    refused = instance.handle({"command": "misspelled", "do": "refuse", "offered": "Tomash"})
    assert not refused["ok"] and "no longer on the list" in refused["error"]
    instance._tell_of_misspelled()
    assert "Tomas" not in str(told)  # a notification is seen by others


class TestWhatCouldGoWrong:
    def test_a_look_that_fails_is_not_tried_again_and_again(self, tmp_path: Path) -> None:
        offers = Offers(tmp_path, [None])
        for _ in range(3):  # the page asks after every change of the revision
            assert offers.listed() == []
        assert offers.looks == 1

    def test_an_answer_given_during_a_look_stays(self, tmp_path: Path) -> None:
        offers = Offers(tmp_path)
        offers.listed()
        reading, answered = threading.Event(), threading.Event()
        rows = offers.rows

        class Slow(list):
            def __iter__(self):
                reading.set()
                assert answered.wait(10)
                return super().__iter__()

        offers.rows = Slow([*rows, rows[0]])
        assert offers.status()["looking"]
        assert reading.wait(10)
        offers.refuse("Tomash")
        answered.set()
        assert offers.listed() == []

    def test_no_word_from_history_is_kept_on_disk_unless_turned_down(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        monkeypatch.setattr(DictionaryOffers, "_give_way", lambda _: None)
        offers = Offers(tmp_path, [*TOMASZ, *TOMASZ])
        offers.after_dictation()
        until(lambda: not offers._looking)
        assert offers.times == 1
        assert "tomas" not in offers._path.read_text().casefold()


def test_a_longer_name_accepted_wins_over_the_one_it_begins_with(tmp_path: Path) -> None:
    heard = ("Look at grafanna clout again.", "Then open grafanna clout.", "Open grafanna here.")
    heard += ("Restart grafanna clout today.",)
    offers = Offers(tmp_path, said(*heard))
    offers.settings.replacements = {"Grafana": "Grafana", "Grafana Cloud": "Grafana Cloud"}
    for offer in offers.listed():
        offers.accept(offer["name"], offer["name"], [form["written"] for form in offer["forms"]])
    written = [normalize_text(text, replacements=offers.settings.replacements) for text in heard]
    assert written == [
        "Look at Grafana Cloud again.",
        "Then open Grafana Cloud.",
        "Open Grafana here.",
        "Restart Grafana Cloud today.",
    ]
