"""A long dictation as blocks (blocks.py), and the changes of mind in it (second_thoughts.py)."""

from __future__ import annotations

import rambles

from talkies import blocks, second_thoughts


def heard(*said: tuple[str, float]) -> tuple[str, list[dict]]:
    """Sentences with the silence after each, as the speech model gives them: text, segments."""

    segments, at = [], 0.0
    for words, silence in said:
        each = words.split()
        times = [round(at + i * 0.4, 2) for i in range(len(each))]
        at = times[-1] + 0.4
        segments.append({"start": times[0], "end": at, "text": words, "words": times})
        at += silence
    return " ".join(words for words, _silence in said), segments


SAID = heard(
    ("The upload client gives up too early when the network drops for a moment.", 0.3),
    ("I want it to try five times, starting at one second.", 2.4),
    ("Next thing, the progress bar.", 0.3),
    ("It jumps from ten to ninety and nobody believes it.", 0.4),
    ("Count the bytes that were sent, not the parts.", 2.2),
    ("And the error message says unknown error, so show what the server said.", 0.0),
)


def test_a_block_for_each_thing_said_with_its_first_words_as_its_title() -> None:
    found = blocks.split(*SAID)
    assert [one.title for one in found] == [
        "The upload client gives up too early",
        "Next thing, the progress bar.",
        "And the error message says unknown error,",
    ]
    assert found[1].rest.startswith("It jumps from ten")


def test_every_word_is_in_one_block_in_the_order_it_was_said() -> None:
    for ramble in rambles.rambles("tuned_1.txt", "tuned_2.txt"):
        found = blocks.split(ramble.text, ramble.segments)
        assert " ".join(one.text for one in found).split() == ramble.text.split()
        for one in found:
            assert one.text in ramble.text
            assert f"{one.title} {one.rest}".split() == one.text.split()
            assert " ".join(part.text for part in one.sentences).split() == one.text.split()
            assert all(part.text in one.text for part in one.sentences)


def test_a_block_plays_from_its_first_word_to_its_last() -> None:
    first, second, _third = blocks.split(*SAID)
    segments = SAID[1]
    assert first.start == segments[0]["start"]
    assert segments[1]["words"][-1] < first.end <= segments[2]["start"]
    assert second.start == segments[2]["start"]


def test_words_corrected_in_history_keep_their_places_in_the_recording() -> None:
    text = SAID[0].replace("client", "programme").replace("ninety", "90 percent")
    found = blocks.split(text, SAID[1])
    assert [one.start for one in found] == [one.start for one in blocks.split(*SAID)]


def test_without_times_the_words_alone_tell_and_nothing_can_be_played() -> None:
    found = blocks.split(SAID[0], [])
    assert "Next thing, the progress bar." in [one.title for one in found]
    assert all(one.start is None for one in found)


def test_nothing_said_and_one_sentence() -> None:
    assert blocks.split("", []) == []
    assert [one.text for one in blocks.split("Just this.", [])] == ["Just this."]


def test_the_rambles_are_split_better_than_by_pauses_and_next_thing_alone() -> None:
    ours, plain = rambles.measure("tuned_1.txt", "tuned_2.txt")
    assert ours.f1 >= 0.78
    assert ours.f1 > plain.f1 + 0.08
    assert ours.errors < plain.errors


def test_a_block_is_as_long_as_its_sentences_and_each_plays_by_itself() -> None:
    _first, second, _third = blocks.split(*SAID)
    said = [one.text for one in second.sentences]
    assert said == [
        "Next thing, the progress bar.",
        "It jumps from ten to ninety and nobody believes it.",
        "Count the bytes that were sent, not the parts.",
    ]
    assert [one.start for one in second.sentences] == [one["start"] for one in SAID[1][2:5]]


def told(*said: str) -> list[tuple[list[str], str]]:
    return [
        ([said[n] for n in one.old], said[one.new[-1]]) for one in second_thoughts.changes(said)
    ]


REDIS = "I think it has to remember, so let's use Redis for that, one entry for each file."


def test_a_change_of_mind_leads_to_what_was_taken_back() -> None:
    assert told(
        "The first problem is that it forgets what it did.",
        REDIS,
        "Actually, about remembering.",
        "We already run Postgres for everything else.",
        "So no, not Redis, use Postgres.",
    ) == [([REDIS], "So no, not Redis, use Postgres.")]


def test_it_is_known_by_a_day_a_number_a_word_or_as_that() -> None:
    assert told("Send it on Tuesday.", "Keep it short.", "Actually no, let's do Thursday.") == [
        (["Send it on Tuesday."], "Actually no, let's do Thursday.")
    ]
    assert told("Retry it three times.", "Log each one.", "Actually, make that five times.") == [
        (["Retry it three times."], "Actually, make that five times.")
    ]
    assert told("Add a tour.", "Say what it does.", "Forget the tour, nobody reads it.") == [
        (["Add a tour."], "Forget the tour, nobody reads it.")
    ]
    assert told("Send it to everybody.", "No, scratch that.", "Send it to the leads.") == [
        (["Send it to everybody."], "Send it to the leads.")
    ]


def test_a_fact_about_the_old_one_is_not_what_was_taken_back() -> None:
    said = ("We run Redis today for the cache.", "For the jobs I'd use Redis as well.")
    ((old, _new),) = told(*said, "Name each job.", "Actually no, not Redis.", "Use a table.")
    assert old == [said[1]]


def test_a_plain_no_or_not_is_no_change_of_mind() -> None:
    assert told("Don't touch the server.", "It should not be slow, and there is no rush.") == []
    assert told("When it fails twice, tell me.", "Not once, because once happens all day.") == []
    assert told("If it hurts I stop for three days.", "Not one day, three.") == []
    assert told("Say the salary.", "No rockstar, no fast paced.", "Read the design first.") == []


def test_most_changes_of_mind_are_found_and_hardly_one_that_is_none() -> None:
    names = ["mind_tuned.txt", *(f"mind_tuned_{n}.txt" for n in range(2, 6))]
    tuned = [rambles.minds(name) for name in names]
    assert sum(one.right for one in tuned) >= 80
    assert sum(one.wrong for one in tuned) == 0
    # Said by others than those the rules were set on: what the guide says of it.
    held = rambles.minds("mind_held.txt")
    assert (held.there, held.right, held.wrong) == (12, 7, 0)


def test_they_are_found_too_where_a_speech_model_put_the_full_stops() -> None:
    held = rambles.minds_as_heard("mind_held.txt")
    assert held.right >= 6 and held.wrong == 0
