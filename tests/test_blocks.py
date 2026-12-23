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
            assert all(key in one.rest for key in one.keys)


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


def told(text: str) -> list[tuple[str, str]]:
    return [(one.old, one.new) for _where, one in second_thoughts.changes(text)]


def test_a_change_of_mind_is_told_in_the_words_of_both() -> None:
    assert told("Let's use Redis for that. Hmm, no, not Redis, use Postgres.") == [
        ("Redis", "Postgres")
    ]
    assert told("Send it on Tuesday. Actually no, let's do Thursday.") == [("Tuesday", "Thursday")]


def test_a_plain_no_or_not_is_no_change_of_mind() -> None:
    assert told("Don't touch the server. It should not be slow, and there is no rush.") == []
    assert told("Not once, because once happens all the time.") == []
    assert told("If it hurts I stop for three days. Not one day, three.") == []
    assert told("We need a senior person. So not a senior. The ad. Say the salary.") == []
