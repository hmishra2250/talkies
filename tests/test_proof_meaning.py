"""A related transcript passage does not establish a claim's omitted qualifications."""

import calendar
import json

import pytest

from talkies import proof


def transcript(*said: str) -> proof.Transcript:
    return proof.Transcript(
        [proof.Piece(text, i * 80.0, i * 80.0 + 10, "Lena") for i, text in enumerate(said)],
        people={"Lena"},
    )


@pytest.mark.parametrize(
    ("source", "claim"),
    [
        ("We will renew the amber lease if finance approves.", "We will renew the amber lease"),
        (
            "The amber release is pending the safety inspection.",
            "The safety inspection approved the amber release",
        ),
        (
            "The amber container might need eight gigabytes of memory.",
            "The amber container needs 8 GB of memory",
        ),
        (
            "The amber transfer took roughly eleven hours.",
            "The amber transfer took exactly 11 hours",
        ),
        (
            "At least eighteen amber accounts renewed their licenses.",
            "Exactly 18 amber accounts renewed their licenses",
        ),
        (
            "Fewer than eighteen amber accounts renewed their licenses.",
            "18 amber accounts renewed their licenses",
        ),
        (
            "The amber service is healthy and the incident is resolved.",
            "The amber service is unhealthy and the incident is unresolved",
        ),
        (
            "The amber replica failed during the backup. We have no evidence that the backup "
            "caused the amber replica failure.",
            "The backup caused the amber replica failure",
        ),
    ],
)
def test_a_related_passage_does_not_validate_a_stronger_claim(source: str, claim: str) -> None:
    found = transcript(source).prove(claim)
    assert not found.sure


@pytest.mark.parametrize(
    "source",
    [
        "We will renew the amber lease if finance approves",
        "The amber release is pending the safety inspection",
        "The amber container might need 8 GB of memory",
        "The amber transfer took roughly 11 hours",
        "At least 18 amber accounts renewed their licenses",
        "Fewer than 18 amber accounts renewed their licenses",
        "The amber service is healthy and the incident is resolved",
        "The amber launch is approved unless legal signs off",
        "The amber launch is approved only if legal signs off",
        "The amber launch is approved if legal does not object",
        "The frontend team must audit the backend team",
    ],
)
def test_preserving_a_qualification_keeps_a_useful_confident_link(source: str) -> None:
    found = transcript(source).prove(source)
    assert found.places and found.sure


def test_a_later_final_amount_demotes_an_earlier_decision() -> None:
    said = transcript(
        "The amber studio budget is nine thousand dollars.",
        "The final approved amber studio budget is eleven thousand dollars.",
    )
    old = said.prove("The approved amber studio budget is 9000 dollars", kind="decisions")
    assert not old.sure
    final = said.prove("The final approved amber studio budget is 11000 dollars", kind="decisions")
    assert final.sure


def test_a_later_cancellation_is_checked_outside_the_source_window() -> None:
    said = transcript(
        "We agreed to publish the amber operations guide.",
        "The catering order is confirmed.",
        "Do not publish the amber operations guide.",
    )
    found = said.prove("Publish the amber operations guide", kind="decisions")
    assert not found.sure


def test_an_unrelated_final_decision_does_not_change_the_link() -> None:
    said = transcript(
        "The amber studio budget is nine thousand dollars.",
        "The final approved cedar warehouse budget is eleven thousand dollars.",
    )
    assert said.prove("The amber studio budget is 9000 dollars", kind="decisions").sure


def test_a_qualifier_about_another_subject_does_not_change_the_link() -> None:
    said = transcript("The amber release is on Thursday. We might order extra coffee next week.")
    assert said.prove("The amber release is on Thursday").sure


def test_an_exact_count_is_not_demoted_by_a_bound_on_another_quantity() -> None:
    said = transcript("At least twelve sensors passed and exactly five amber devices failed.")
    found = said.prove("Exactly 5 amber devices failed")
    assert found.places and found.sure


def test_a_reworded_numeric_bound_keeps_its_confidence() -> None:
    said = transcript("No fewer than eighteen amber accounts renewed their licenses.")
    assert said.prove("At least 18 amber accounts renewed their licenses").sure


def test_changing_the_condition_does_not_validate_the_claim() -> None:
    said = transcript("We will renew the amber lease if finance approves.")
    assert not said.prove("We will renew the amber lease if finance rejects").sure


def test_an_explicitly_historical_amount_keeps_its_source_after_a_revision() -> None:
    said = transcript(
        "The original amber studio budget was nine thousand dollars.",
        "The final approved amber studio budget is eleven thousand dollars.",
    )
    assert said.prove("The original amber studio budget was 9000 dollars", kind="decisions").sure


def test_a_changed_predicate_keeps_an_explicit_original_reference() -> None:
    said = transcript("The amber manual is ready for review.")
    found = proof.rests_on(
        said, "The amber manual was destroyed in a flood", "The amber manual is ready for review"
    )
    assert found.places and not found.sure and found.original


def test_a_fresh_source_can_support_edited_words() -> None:
    said = transcript(
        "The amber manual is ready for review.",
        "The amber manual was destroyed in a flood.",
    )
    found = proof.rests_on(
        said, "The amber manual was destroyed in a flood", "The amber manual is ready for review"
    )
    assert found.places and found.sure and not found.original
    assert "destroyed" in found.places[0].text


def test_the_window_labels_an_inherited_passage() -> None:
    before = "The amber manual is ready for review"
    after = "The amber manual was destroyed in a flood"
    row = {
        "id": 92,
        "mode": "meeting",
        "text": before,
        "metadata_json": json.dumps({"summary": after, "reworded": {after: before}}),
    }
    (line,) = proof.for_window(row)["lines"]
    assert line["original"] is True
    assert not line["sure"] and line["places"]


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (
            "The frontend team depends on the backend team.",
            "The backend team depends on the frontend team.",
        ),
        (
            "The frontend team will review the backend team.",
            "The backend team will review the frontend team.",
        ),
        ("The alpha service calls the beta service.", "The beta service calls the alpha service."),
    ],
)
def test_swapping_subject_and_object_cannot_inherit_confidence(before: str, after: str) -> None:
    said = transcript(before)
    found = proof.rests_on(said, after, before)
    assert found.places and found.original and not found.sure
    assert not said.prove(after).sure


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (
            "The launch is approved if legal signs off.",
            "The launch is approved unless legal signs off.",
        ),
        (
            "The launch is approved unless legal signs off.",
            "The launch is approved if legal signs off.",
        ),
        (
            "The launch is approved only if legal signs off.",
            "The launch is approved if legal signs off.",
        ),
        (
            "The launch is approved if legal does not object.",
            "The launch is approved if legal does object.",
        ),
        (
            "The launch is approved if the frontend team reviews the backend team.",
            "The launch is approved if the backend team reviews the frontend team.",
        ),
        (
            "The frontend team can audit the backend team.",
            "The frontend team must audit the backend team.",
        ),
    ],
)
def test_changed_operators_and_function_words_recheck_the_edit(before: str, after: str) -> None:
    said = transcript(before)
    found = proof.rests_on(said, after, before)
    assert found.places and not found.sure and found.original
    assert not said.prove(after).sure


def test_swapped_roles_can_earn_a_fresh_exact_source() -> None:
    before = "The frontend team will review the backend team."
    after = "The backend team will review the frontend team."
    said = transcript(before, after)
    found = proof.rests_on(said, after, before)
    assert found.sure and not found.original
    assert found.places[0].start == 80.0


@pytest.mark.parametrize("month", list(calendar.month_name)[1:])
def test_a_month_is_never_read_as_a_maybe(month: str) -> None:
    """May, the month, is the one that is also a word for a maybe."""

    claim = f"Ship the amber billing release on {month} 5"
    assert (
        not transcript(f"Maybe we could ship the amber billing release on {month} 5.")
        .prove(claim)
        .sure
    )
    plain = transcript(f"We will ship the amber billing release on {month} 5.")
    assert plain.prove("Ship the amber billing release").sure


def test_a_thing_that_may_happen_is_still_a_maybe() -> None:
    said = transcript("The amber container may need eight gigabytes of memory.")
    assert not said.prove("The amber container needs 8 GB of memory").sure
