"""Names said in a meeting and who was invited, as suggestions for the call's unnamed voices."""

from __future__ import annotations

from talkies import name_cues
from talkies.name_cues import ELIMINATED, Names, addresses, introduction, suggest

INVITED = {"attendees": [{"name": "Meera Iyer"}, {"name": "Rahul Mehta"}, {"name": "Priya Nair"}]}


def lines(*said: tuple[str, str]) -> list[dict]:
    """A meeting's lines, one every 3 s: (voice, text); "you" is the user's microphone."""

    out = []
    for index, (who, text) in enumerate(said):
        line = {"start": index * 3.0, "end": index * 3.0 + 2.5, "text": text}
        if who == "you":
            line["speaker"] = "you"
        else:
            line.update(speaker="them" if who.startswith("them") else "you", voice=who)
        out.append(line)
    return out


def voices(*keys: str, seconds: float = 90.0, **fields) -> dict:
    return {
        key: {"name": None, "seconds": seconds, **fields.get(key.replace("-", "_"), {})}
        for key in keys
    }


def offers(hints: dict) -> dict:
    return {voice: hint["offer"]["name"] for voice, hint in hints.items() if "offer" in hint}


# ---- reading a line ---------------------------------------------------------------------------


def test_introductions_are_read_where_a_line_starts() -> None:
    assert introduction("Hi everyone, this is Meera.") == (["Meera"], True)
    assert introduction("Meera here.") == (["Meera"], True)
    assert introduction("It's Rahul speaking.") == (["Rahul"], True)
    assert introduction("My name is Priya Nair.") == (["Priya", "Nair"], True)
    # "I'm ..." gives a name only when it is someone's: "I'm British" is no name.
    assert introduction("Hi, I'm Meera and I lead design.") == (["Meera"], False)
    # Someone's possessive, or the name in passing, is not an introduction.
    assert introduction("This is Meera's doc.") is None
    assert introduction("It's Rahul's turn.") is None
    assert introduction("I think this is Meera.") is None


def test_addresses_are_read_with_how_the_person_was_turned_to() -> None:
    def said(sentence: str) -> list[tuple[list[str], str]]:
        return list(dict.fromkeys((tuple(words), kind) for words, kind in addresses(sentence)))

    assert said("Rahul, can you walk us through it?") == [(("Rahul",), "asked")]
    assert said("Rahul can you share?") == [(("Rahul",), "asked")]
    assert said("Okay, so Rahul, go ahead.") == [(("Rahul",), "handed")]
    assert said("Over to you, Priya.") == [(("Priya",), "handed")]
    assert said("Let me hand over to Rahul.") == [(("Rahul",), "handed")]
    assert said("Thanks, Priya.") == [(("Priya",), "thanked")]
    assert said("Thank you Priya.") == [(("Priya",), "thanked")]
    assert said("Good morning, Priya.") == [(("Priya",), "greeted")]
    # A capitalised first word is read too; it isn't anyone's name, so Priya is the one asked.
    assert said("What do you think, Priya?") == [(("What",), "asked"), (("Priya",), "asked")]
    # Said about someone, not to them.
    for sentence in (
        "Priya is out today.",
        "I sent it over to Rahul.",
        "We're waiting on Priya, she's out.",
        "Meera, Rahul and I met yesterday, you know.",
        "Thanks to Priya for the doc.",
    ):
        assert said(sentence) == [], sentence


def test_a_first_name_stands_for_one_person_or_none() -> None:
    names = Names(["Rahul Mehta", "Meera Iyer"], ["Rahul Kapoor", "Dev Shah"], ["Sam Reed"])
    assert names.resolve(["Meera"]) == "Meera Iyer"
    assert names.resolve(["Meera", "Iyer"]) == "Meera Iyer"
    assert names.resolve(["Dev"]) == "Dev Shah"
    # Two Rahuls known, one of them invited: the one in the meeting.
    assert names.resolve(["Rahul"]) == "Rahul Mehta"
    assert names.resolve(["Rahul", "Kapoor"]) == "Rahul Kapoor"
    assert names.resolve(["Zed"]) is None
    # Two invited: either could be meant.
    assert Names(["Rahul Mehta", "Rahul Kapoor"], [], []).resolve(["Rahul"]) is None


# ---- cues in the meeting ----------------------------------------------------------------------


def test_a_voice_that_introduces_itself_is_offered_that_name() -> None:
    said = lines(
        ("them-1", "Okay, let's start."),
        ("them-2", "Hi everyone, this is Meera. I'll take the design part."),
        ("them-1", "Great."),
    )
    hints = suggest(said, voices("them-1", "them-2"), calendar=INVITED)
    assert hints["them-2"]["offer"] == {"name": "Meera Iyer", "why": "introduced themselves"}
    assert hints["them-2"]["names"][0] == "Meera Iyer"
    assert "offer" not in hints["them-1"]


def test_the_voice_asked_by_name_and_answering_next_is_offered_that_name() -> None:
    said = lines(
        ("them-1", "Rahul, can you walk us through the numbers?"),
        ("them-3", "Sure. Revenue is up four percent."),
        ("them-1", "Thanks."),
    )
    hints = suggest(said, voices("them-1", "them-2", "them-3"), calendar=INVITED)
    assert hints["them-3"]["offer"] == {
        "name": "Rahul Mehta",
        "why": "was asked a question by name",
    }
    # The voice asking is not Rahul: an address names the next speaker, never the one speaking.
    assert "Rahul Mehta" not in hints["them-1"].get("names", [])
    assert offers(hints) == {"them-3": "Rahul Mehta"}


def test_a_hand_off_counts_for_the_next_voice_only_if_it_speaks_soon() -> None:
    handed = lines(("them-1", "That's all from me. Over to you, Priya."), ("them-2", "Thanks!"))
    assert offers(suggest(handed, voices("them-1", "them-2"), calendar=INVITED)) == {
        "them-2": "Priya Nair"
    }
    # Twelve seconds of silence, then someone: not an answer to the hand-off.
    handed[1].update(start=14.5, end=16.0)
    assert offers(suggest(handed, voices("them-1", "them-2"), calendar=INVITED)) == {}


def test_a_thanks_names_whoever_just_spoke() -> None:
    said = lines(
        ("them-2", "The deck is ready."), ("them-1", "Thanks, Priya."), ("them-2", "Sure.")
    )
    # Thanks alone is weak: enough for someone invited...
    hints = suggest(said, voices("them-1", "them-2"), calendar=INVITED)
    assert hints["them-2"]["offer"] == {"name": "Priya Nair", "why": "was thanked by name"}
    # ...but for someone only known by voice it takes more than one.
    known = {"priya nair": {"name": "Priya Nair", "embedding": None}}
    assert offers(suggest(said, voices("them-1", "them-2"), known=known)) == {}
    twice = lines(
        ("them-2", "The deck is ready."),
        ("them-1", "Thanks, Priya."),
        ("them-2", "And the notes are in the doc."),
        ("them-1", "Thank you Priya."),
    )
    hints = suggest(twice, voices("them-1", "them-2"), known=known)
    assert hints["them-2"]["offer"] == {"name": "Priya Nair", "why": "was thanked by name"}


def test_a_thanks_with_nobody_before_it_names_nobody() -> None:
    said = lines(("them-1", "Thanks, Priya."), ("them-2", "Happy to help."))
    assert offers(suggest(said, voices("them-1", "them-2"), calendar=INVITED)) == {}


def test_a_name_said_about_someone_absent_suggests_nothing() -> None:
    said = lines(
        ("them-1", "Priya couldn't make it today."),
        ("them-2", "Okay. I'll send the notes over to Priya."),
        ("them-1", "We're waiting on Rahul, he's on another call."),
        ("them-2", "Fine by me."),
    )
    hints = suggest(said, voices("them-1", "them-2", seconds=20), calendar=INVITED)
    assert hints == {}
    assert (
        name_cues.find_cues(said, Names(["Priya Nair", "Rahul Mehta"], [], []), told_apart=True)
        == []
    )


def test_asking_after_someone_who_isnt_there_is_answered_by_someone_else() -> None:
    # The next voice speaks of Priya: it is answering about her, not as her.
    said = lines(("them-1", "Priya, are you there?"), ("them-2", "I think Priya stepped out."))
    assert offers(suggest(said, voices("them-1", "them-2", seconds=20), calendar=INVITED)) == {}


def test_an_address_talked_past_names_no_one() -> None:
    said = lines(
        ("them-1", "Rahul, can you cover this later? Anyway. Moving on. The budget is fine."),
        ("them-2", "Agreed."),
    )
    assert offers(suggest(said, voices("them-1", "them-2", seconds=20), calendar=INVITED)) == {}


def test_the_users_own_name_is_never_offered_for_a_voice_on_the_call() -> None:
    # The calendar says who the user is...
    calendar = {"you": "Sam Reed", "attendees": [{"name": "Meera Iyer"}, {"name": "Dev Shah"}]}
    said = lines(("them-1", "Sam, can you share your screen?"), ("them-2", "Hi, this is Sam."))
    hints = suggest(said, voices("them-1", "them-2", seconds=20), calendar=calendar)
    assert all("Sam Reed" not in hint.get("names", []) for hint in hints.values())
    assert offers(hints) == {}
    # ...or the user says it on their microphone, with no calendar at all.
    said = lines(
        ("you", "Hi all, this is Jordan."),
        ("them-1", "Thanks, Jordan. Jordan, can you start?"),
        ("them-2", "Hi, this is Jordan."),
    )
    known = {"jordan": {"name": "Jordan", "embedding": None}}
    assert offers(suggest(said, voices("them-1", "them-2"), known=known)) == {}


def test_a_name_introduced_by_someone_in_the_room_isnt_offered_for_the_call() -> None:
    said = lines(("room-1", "Hi, I'm Dev, sitting with Sam."), ("them-1", "Hello Dev."))
    calendar = {"attendees": [{"name": "Dev Shah"}, {"name": "Meera Iyer"}]}
    hints = suggest(said, {**voices("them-1"), "room-1": {"name": None}}, calendar=calendar)
    # Dev is in the room: Meera is the one invited left for the one voice on the call.
    assert hints["them-1"]["offer"] == {"name": "Meera Iyer", "why": ELIMINATED}


def test_contradicting_cues_cancel_out() -> None:
    # Asked by name, then asking the same name itself: it can't be Priya.
    said = lines(
        ("them-1", "Priya, could you take this one?"),
        ("them-2", "Sure. Actually, Priya, what do you think?"),
        ("them-3", "Looks fine to me."),
    )
    hints = suggest(said, voices("them-1", "them-2", "them-3", seconds=20), calendar=INVITED)
    assert "them-2" not in offers(hints)
    assert "Priya Nair" not in hints.get("them-2", {}).get("names", [])
    # Introduced as Meera, addressed once as Priya: the introduction wins, Priya is listed after.
    said = lines(
        ("them-2", "Hi, this is Meera."),
        ("them-1", "Welcome. Priya, can you hear us?"),
        ("them-2", "Yes, loud and clear."),
    )
    hints = suggest(said, voices("them-1", "them-2"), calendar=INVITED)
    assert hints["them-2"]["offer"]["name"] == "Meera Iyer"
    assert hints["them-2"]["names"][:2] == ["Meera Iyer", "Priya Nair"]


def test_two_names_alike_for_one_voice_offer_neither() -> None:
    said = lines(("them-1", "This is Meera."), ("them-1", "Sorry, this is Priya."))
    hints = suggest(said, voices("them-1", "them-2", seconds=20), calendar=INVITED)
    assert offers(hints) == {}
    assert set(hints["them-1"]["names"]) == {"Meera Iyer", "Priya Nair"}


def test_a_name_invited_and_said_ranks_first() -> None:
    known = {"meera": {"name": "Meera Iyer", "embedding": None}, "dev": {"name": "Dev Shah"}}
    # The same cue for two names, one of them invited: that one is offered.
    said = lines(
        ("them-2", "Done on my side."),
        ("them-1", "Thanks, Meera."),
        ("them-2", "Sure."),
        ("them-1", "And thanks, Dev."),
    )
    hints = suggest(said, voices("them-1", "them-2"), calendar=INVITED, known=known)
    assert hints["them-2"]["offer"]["name"] == "Meera Iyer"
    assert hints["them-2"]["names"][:2] == ["Meera Iyer", "Dev Shah"]


def test_one_person_is_offered_for_one_voice() -> None:
    # One person heard as two voices, both introduced as Meera: the one introduced twice.
    said = lines(
        ("them-1", "Hi, this is Meera."),
        ("them-2", "Meera here, the line dropped."),
        ("them-2", "It's Meera speaking."),
    )
    hints = suggest(said, voices("them-1", "them-2"), calendar=INVITED)
    assert offers(hints) == {"them-2": "Meera Iyer"}
    assert "Meera Iyer" not in hints["them-1"].get("names", [])
    # A remembered voice suggests Meera for one voice; another introduces itself as her.
    said = lines(("them-1", "Hello, this is Meera."), ("them-2", "Hi."))
    sounds = {"suggestion": {"name": "Meera Iyer", "match": 0.6}}
    hints = suggest(said, voices("them-1", "them-2", them_2=sounds), calendar=INVITED)
    assert offers(hints) == {"them-1": "Meera Iyer"}


def test_a_remembered_voice_and_a_cue_add_up() -> None:
    said = lines(("them-1", "Hi, this is Meera."), ("them-2", "Hi."))
    sounds = {"suggestion": {"name": "Meera Iyer", "match": 0.6}}
    hints = suggest(said, voices("them-1", "them-2", them_1=sounds), calendar=INVITED)
    assert hints["them-1"]["offer"] == {
        "name": "Meera Iyer",
        "why": "introduced themselves and sounds like them from earlier meetings",
    }
    # A remembered voice alone is still offered, as before.
    hints = suggest(lines(("them-1", "Hi.")), voices("them-1", them_1=sounds))
    assert hints["them-1"]["offer"] == {
        "name": "Meera Iyer",
        "why": "sounds like them from earlier meetings",
    }


def test_with_a_calendar_only_names_someone_could_have_are_taken() -> None:
    said = lines(("them-1", "Hi, this is Zed from the vendor."), ("them-2", "Hello."))
    assert offers(suggest(said, voices("them-1", "them-2", seconds=20), calendar=INVITED)) == {}
    # No calendar: a capitalised word in an introduction may be a name, conservatively.
    assert offers(suggest(said, voices("them-1", "them-2", seconds=20))) == {"them-1": "Zed"}
    for text in ("I'm Zed.", "This is Monday's plan.", "This is Great.", "Everyone here?"):
        said = lines(("them-1", text), ("them-2", "Hello."))
        assert offers(suggest(said, voices("them-1", "them-2", seconds=20))) == {}, text


def test_introducing_someone_else_is_not_an_introduction() -> None:
    said = lines(("them-1", "Let me introduce our new lead. This is Rahul."), ("them-2", "Hi all."))
    assert "them-1" not in offers(suggest(said, voices("them-1", "them-2"), calendar=INVITED))


def test_the_call_never_told_apart_is_offered_one_name_said_on_it() -> None:
    said = [
        {"start": 0, "end": 2, "text": "Hi, this is Meera.", "speaker": "them"},
        {"start": 3, "end": 5, "text": "Hello Meera.", "speaker": "you"},
    ]
    assert offers(suggest(said, {})) == {"them": "Meera"}
    # Two people introduced on it: one voice can't be both.
    said.append({"start": 6, "end": 8, "text": "And this is Rahul.", "speaker": "them"})
    assert offers(suggest(said, {})) == {}


# ---- the invitees left ------------------------------------------------------------------------

THREE = {"attendees": [{"name": "Ana Lopez"}, {"name": "Ben Okafor"}, {"name": "Chen Wu"}]}


def test_the_one_invitee_left_is_offered_for_the_one_voice_left() -> None:
    # Three invited; two of them already have voices, one recognised by voice, one named.
    named = {
        "them-1": {"name": "Ana Lopez", "named_by": "voice", "seconds": 300.0},
        "them-2": {"name": "Ben Okafor", "seconds": 200.0},
        "them-3": {"name": None, "seconds": 20.0},
    }
    hints = suggest(lines(("them-3", "Hello.")), named, calendar=THREE)
    assert hints == {
        "them-3": {"offer": {"name": "Chen Wu", "why": ELIMINATED}, "names": ["Chen Wu"]}
    }
    # Named by first name only, the person is still taken.
    named["them-2"]["name"] = "Ben"
    assert offers(suggest(lines(("them-3", "Hello.")), named, calendar=THREE)) == {
        "them-3": "Chen Wu"
    }


def test_a_name_said_settles_one_voice_and_the_invitation_the_other() -> None:
    said = lines(("them-1", "Hi, Ana here."), ("them-2", "Morning."), ("them-3", "Hi."))
    named = voices("them-1", "them-2", "them-3")
    named["them-3"]["name"] = "Ben Okafor"
    hints = suggest(said, named, calendar=THREE)
    assert offers(hints) == {"them-1": "Ana Lopez", "them-2": "Chen Wu"}
    assert hints["them-2"]["offer"]["why"] == ELIMINATED


def test_the_invitees_left_are_listed_by_how_much_a_voice_sounds_like_them() -> None:
    # Three invited, two of them known by voice; two voices, nothing said: nothing to offer,
    # each voice's list starting with the person it sounds more like (below a suggestion).
    known = {
        "ana lopez": {"name": "Ana Lopez", "embedding": [1.0, 0.0, 0.0]},
        "ben okafor": {"name": "Ben Okafor", "embedding": [0.0, 1.0, 0.0]},
    }
    heard = {
        "them-1": {"name": None, "seconds": 120.0, "embedding": [0.3, 0.4, 0.866]},
        "them-2": {"name": None, "seconds": 120.0, "embedding": [0.45, 0.1, 0.887]},
        "them-3": {"name": None, "seconds": 8.0, "embedding": [0.0, 0.0, 1.0]},
    }
    said = lines(("them-1", "Hello."), ("them-2", "Hi."), ("them-3", "Yes."))
    hints = suggest(said, heard, calendar=THREE, known=known)
    assert offers(hints) == {}
    assert hints["them-1"]["names"] == ["Ben Okafor", "Ana Lopez", "Chen Wu"]
    assert hints["them-2"]["names"] == ["Ana Lopez", "Ben Okafor", "Chen Wu"]
    # Heard for 8 s: too little to go on, nothing listed.
    assert "them-3" not in hints


def test_an_invitee_the_voice_addressed_isnt_offered_by_elimination() -> None:
    said = lines(("them-1", "Chen, can you hear me?"), ("you", "Yes, we can."))
    named = {"them-1": {"name": None, "seconds": 60.0}, "them-2": {"name": "Ana Lopez"}}
    calendar = {"attendees": [{"name": "Ana Lopez"}, {"name": "Chen Wu"}]}
    assert offers(suggest(said, named, calendar=calendar)) == {}
