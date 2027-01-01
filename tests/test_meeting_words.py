"""The names of the people on a call are spelled right in that meeting, and nowhere else."""

from __future__ import annotations

import json
import threading
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from test_calendars import event
from test_service import (
    FakeTranscriber,
    TurnsTranscriber,
    _HeardSpeakers,
    _live_meeting,
    service,
)
from test_service_calendar import sync_event, wait_for, with_calendar

from talkies import calendars, meeting_words
from talkies.ics import Attendee
from talkies.meeting_words import names_on
from talkies.text import known_word

OKSANNE = Attendee("Oksanne Tavrin", "ot@example.com")
HEARD = "I think Tavrine and then Oksanna will send it to KESTREVO."
SPELLED = "I think Tavrin and then Oksanne will send it to KESTREVO."


class Says(FakeTranscriber):
    """Hears ``said`` in a whole file."""

    def __init__(self, said: str) -> None:
        self.said = said

    def transcribe(self, _path: Path):
        return self.said, {"model": "fake"}


class SaysLive(Says, TurnsTranscriber):
    """And in each stretch of sound while the meeting records."""

    def transcribe_samples(self, mono):
        return [(start, end, self.said) for start, end, _ in super().transcribe_samples(mono)]


def invited(*attendees: Attendee, title: str = "Weekly sync") -> dict:
    return calendars.as_meta(event(title, 0, attendees=attendees), source="ics")


# ---- which names -----------------------------------------------------------------------------


def test_a_person_gives_their_full_first_and_last_name() -> None:
    assert names_on(invited(OKSANNE)) == ["Oksanne Tavrin", "Oksanne", "Tavrin"]
    assert names_on(None) == [] and names_on({"attendees": "damaged", "title": 3}) == []


@pytest.mark.parametrize(
    ("name", "words"),
    [
        ("Tavrin, Oksanne", ["Oksanne Tavrin", "Oksanne", "Tavrin"]),
        ("Dr. Oksanne B. Tavrin, PhD", ["Oksanne Tavrin", "Oksanne", "Tavrin"]),
        ("Oksanne Tavrin (Kestrevo)", ["Oksanne Tavrin", "Oksanne", "Tavrin"]),
        ("OKSANNE O'TAVRIN", ["Oksanne O'Tavrin", "Oksanne", "O'Tavrin"]),
        ("oksanne de tavrin", ["Oksanne de Tavrin", "Oksanne", "Tavrin"]),
        ("Oksanne", ["Oksanne"]),
        ("Oksanne T.", ["Oksanne"]),
    ],
)
def test_a_name_is_read_as_calendars_write_it(name: str, words: list[str]) -> None:
    assert names_on(invited(Attendee(name, "x@example.com"))) == words


@pytest.mark.parametrize(
    "attendee",
    [
        Attendee("", "oksanne.tavrin@example.com"),  # only an address: how it is spelled is a guess
        Attendee("oksanne@example.com", "oksanne@example.com"),
        Attendee("oksanne.tavrin", "ot@example.com"),
        Attendee("Tavrin Room", "r@example.com", kind="room"),
        Attendee("Tavrin Room", "r@example.com"),  # as some calendars list it
        Attendee("Oksanne 4", "r@example.com"),
        Attendee("Kestrevo Team", "team@example.com"),
        Attendee("All Kestrevo", "all@example.com"),
    ],
)
def test_addresses_rooms_and_lists_are_nobodys_name(attendee: Attendee) -> None:
    assert names_on(invited(attendee)) == []


@pytest.mark.skipif(not known_word("the"), reason="no word list on this computer")
def test_parts_that_are_english_words_or_short_are_left_out() -> None:
    assert names_on(invited(Attendee("Grace Tavrin"))) == ["Grace Tavrin", "Tavrin"]
    assert names_on(invited(Attendee("Oksanne Banks"))) == ["Oksanne Banks", "Oksanne"]
    assert names_on(invited(Attendee("Oksanne Vu"))) == ["Oksanne Vu", "Oksanne"]
    # "Mark long passages" must not become "Mark Long passages".
    assert names_on(invited(Attendee("Mark Long"))) == []


@pytest.mark.skipif(not known_word("the"), reason="no word list on this computer")
def test_a_title_gives_only_a_plain_name_among_english_words() -> None:
    assert names_on(invited(title="Kestrevo weekly review")) == ["Kestrevo"]
    assert names_on(invited(title="Budget review with Kestrevo's people")) == ["Kestrevo"]
    # Joined words, capitals and other languages are left alone: "one on one" stays that.
    for title in (
        *("OneOnOne weekly review", "Weekly KTV review", "Planung Zeichnung Rechnung"),
        *("Offsite Planning with the Team", "Webinar: how to write"),
    ):
        assert names_on(invited(title=title)) == [], title


def test_a_title_gives_nothing_without_a_word_list(monkeypatch) -> None:
    monkeypatch.setattr("talkies.text._COMMON", set())
    monkeypatch.setattr("talkies.text._LISTED_NAMES", set())
    assert names_on(invited(title="Kestrevo weekly review")) == []


def test_the_users_own_spelling_wins() -> None:
    names = ["Oksanne Tavrin", "Oksanne", "Tavrin"]
    assert meeting_words.beside(["TAVRIN", "oksanne"], names) == ["Oksanne Tavrin"]


# ---- in the service --------------------------------------------------------------------------


def _event_now():
    start = datetime.now().astimezone() - timedelta(minutes=1)
    return replace(sync_event(start), title="Weekly sync", attendees=(OKSANNE,))


def test_the_live_panel_spells_names_once_the_calendar_is_read(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    active = instance.active
    instance.config.behavior.calendar_names = True
    active.live.step(final=True)
    line = {"start": 0.0, "end": 2.0, "speaker": "them", "text": HEARD}
    monkeypatch.setattr(active.live, "segments", lambda _since=None: [dict(line)])
    assert instance.live_transcript()["segments"][0]["text"] == HEARD
    # The calendar takes its time: the lines already shown are spelled right as it answers.
    answered = threading.Event()
    with_calendar(instance, [_event_now()])
    read = instance.calendar.system
    instance.calendar.system = lambda *when: answered.wait(3) and read(*when)
    finding = threading.Thread(target=instance._name_from_calendar, args=(active,))
    finding.start()
    assert instance.live_transcript()["segments"][0]["text"] == HEARD
    answered.set()
    finding.join(3)
    assert instance.live_transcript()["segments"][0]["text"] == SPELLED
    assert SPELLED in instance.handle({"command": "meeting_context"})["text"]


def _recorded(instance) -> dict:
    """A meeting the calendar knows, recorded and saved."""

    with_calendar(instance, [_event_now()])
    instance.handle({"command": "start", "mode": "meeting"})
    active = instance.active
    wait_for(lambda: active.calendar is not None)
    return instance.handle({"command": "stop"})


def test_the_saved_meeting_has_the_names_and_other_recordings_dont(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.calendar_names = True
    instance.config.behavior.live_transcription = False
    instance.transcriber = Says(HEARD)
    before = dict(instance.config.replacements)
    saved = _recorded(instance)
    assert saved["text"] == SPELLED
    assert SPELLED in Path(saved["note_path"]).read_text()
    # Not in the dictionary, and not in a dictation, a note or a meeting without them.
    assert instance.config.replacements == before
    assert not {"Oksanne", "Tavrin"} & set(instance._words_for())
    instance.config.behavior.calendar_names = False
    for mode in ("dictation", "note", "meeting"):
        instance.handle({"command": "start", "mode": mode})
        assert instance.handle({"command": "stop"})["text"] == HEARD, mode


def test_a_meeting_transcribed_again_has_its_names(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.calendar_names = True
    instance.config.behavior.keep_meeting_audio = True
    instance.config.behavior.live_transcription = False
    meeting = _recorded(instance)["transcript_id"]
    instance.transcriber = Says(HEARD)
    again = instance.handle({"command": "retry_transcript", "transcript_id": meeting})
    assert again["ok"] and again["text"] == SPELLED
    assert instance.store.get(meeting)["raw_text"] == HEARD


def test_in_german_a_noun_is_not_taken_for_a_name(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    bauer = Attendee("Oksanne Bauer", "ob@example.com")
    row = {"metadata_json": json.dumps({"calendar": invited(bauer)})}
    said = "Wir wissen noch nicht, ob die Dauer für das Projekt mit Oksanne bauer klar ist."
    [line] = instance._clean_segments([{"text": said}], row)
    assert line["text"] == said.replace("bauer", "Bauer")
    [line] = instance._clean_segments([{"text": "Then we ask Dauer about the plan."}], row)
    assert line["text"] == "Then we ask Bauer about the plan."


def test_the_switch_for_the_dictionary_is_theirs_too(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.calendar_names = True
    instance.config.behavior.live_transcription = False
    instance.config.behavior.spell_vocabulary = False
    instance.transcriber = Says(HEARD)
    assert _recorded(instance)["text"] == HEARD


def test_a_voice_named_on_the_call_is_a_word_of_that_meeting(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    monkeypatch.setattr("talkies.daemon.live_speakers.LiveSpeakers", _HeardSpeakers)
    monkeypatch.setattr("talkies.daemon.live_speakers.available", lambda _method: True)
    instance = _live_meeting(tmp_path, monkeypatch, live_speakers=True)
    instance.transcriber.transcribe_samples = SaysLive(HEARD).transcribe_samples
    active = instance.active
    active.live._transcribe = SaysLive(HEARD).transcribe_samples
    active.live.step(final=True)
    instance.live_transcript()  # gives the voice its number
    named = {"command": "name_live_voice", "voice": "them-1", "name": "Oksanne Tavrin"}
    assert "Tavrin" not in instance._words_for(active)
    assert instance.handle(named)["ok"]
    assert instance._words_for(active)[-3:] == ["Oksanne Tavrin", "Oksanne", "Tavrin"]
    saved = instance.handle({"command": "stop"})
    row = instance.store.get(saved["transcript_id"])
    assert json.loads(row["metadata_json"])["voices"]["them-1"]["name"] == "Oksanne Tavrin"
    assert instance._words_for(row)[-3:] == ["Oksanne Tavrin", "Oksanne", "Tavrin"]
    assert "Tavrin" not in instance._words_for()


def test_names_checked_by_their_sound_are_not_put_in_by_their_letters(tmp_path, monkeypatch):
    """Where the model was asked about the guests' names, the letters alone change nobody's."""

    talkies = service(tmp_path, monkeypatch)
    row = {"metadata_json": json.dumps({"calendar": {"attendees": [{"name": "Tomas Kestrel"}]}})}
    asked = json.loads(row["metadata_json"]) | {"backend": "mlx/gpu"}
    heard = {"metadata_json": json.dumps(asked)}
    assert "Tomas Kestrel" in talkies._words_to_hear(row)
    assert talkies._words_to_hear(heard) == talkies._words_to_hear(row)
    assert "Tomas Kestrel" in talkies._vocabulary(row)
    assert "Tomas Kestrel" not in talkies._vocabulary(heard)


class HeardBy(Says):
    """Hears ``said``, on ``backend``: one with MLX was asked for the names, another not."""

    def __init__(self, said: str, backend: str) -> None:
        super().__init__(said)
        self.backend = backend

    def transcribe(self, _path: Path):
        lines = [{"start": 0.0, "end": 3.0, "text": self.said}]
        return self.said, {"model": "fake", "backend": self.backend, "segments": lines}


@pytest.mark.parametrize("before", ["mlx/gpu", "cpu/int8"])
@pytest.mark.parametrize(("now", "written"), [("mlx/gpu", HEARD), ("cpu/int8", SPELLED)])
def test_a_second_pass_goes_by_the_model_that_made_it(
    tmp_path, monkeypatch, before, now, written
) -> None:
    """Not by the first one's, which may have checked the names by their sound, or not."""

    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    talkies = service(tmp_path, monkeypatch)
    talkies.config.behavior.calendar_names = True
    talkies.config.behavior.keep_meeting_audio = True
    talkies.config.behavior.live_transcription = False
    talkies.transcriber = HeardBy("First pass in this meeting.", before)
    item = _recorded(talkies)["transcript_id"]
    talkies.transcriber = HeardBy(HEARD, now)
    again = talkies.handle({"command": "retry_transcript", "transcript_id": item})
    kept = json.loads(talkies.store.get(item)["metadata_json"])
    assert kept["backend"] == now and again["text"] == written
    assert [line["text"] for line in kept["segments"]] == [written]


def test_removing_fillers_preserves_word_times_across_a_speaker_change(tmp_path, monkeypatch):
    from talkies import diarize

    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.remove_fillers = True
    original = {
        "speaker": "them",
        "text": "Um we meet today uh they leave tomorrow.",
        "start": 0.0,
        "end": 8.0,
        "words": [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0],
    }
    [line] = instance._clean_segments([original])
    assert line["text"] == "We meet today they leave tomorrow."
    assert line["words"] == [1, 2, 3, 5, 6, 7]
    assert len(original["words"]) == 8
    first, second = diarize.assign([line], [[0, 5, 1], [5, 8, 2]])
    assert (first["voice"], first["text"]) == ("them-1", "We meet today")
    assert (second["voice"], second["text"]) == ("them-2", "they leave tomorrow.")
    assert first["end"] == second["start"] == 5.0


@pytest.mark.parametrize(
    ("glossary", "replacements", "said", "spelled"),
    [
        ("LangChain", {}, "lang chain", "LangChain"),
        ("Priya", {"cooper netties": "Kubernetes"}, "cooper netties", "Kubernetes"),
    ],
)
def test_a_word_made_of_two_keeps_a_line_of_two_speakers_apart(
    tmp_path, monkeypatch, glossary, replacements, said, spelled
):
    from talkies import diarize

    instance = service(tmp_path, monkeypatch)
    instance.config.transcription.initial_prompt = f"Glossary: {glossary}."
    instance.config.replacements = replacements
    text = f"we deploy on {said} every tuesday no the board has not signed off yet"
    words = [float(at) for at in range(len(text.split()))]
    line = {"start": 0.0, "end": 15.0, "speaker": "them", "text": text, "words": words}
    [cleaned] = instance._clean_segments([line])
    assert spelled in cleaned["text"] and len(cleaned["words"]) == len(cleaned["text"].split())
    lines = diarize.assign([cleaned], [[0.0, 7.0, 1], [7.0, 15.0, 2]])
    assert [(one["voice"], one["text"].split()[-1]) for one in lines] == [
        ("them-1", "tuesday"),
        ("them-2", "yet"),
    ]
