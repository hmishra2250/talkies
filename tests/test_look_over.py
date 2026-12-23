"""A long dictation looked over before it goes to the agent (look_over.py): when the pill offers
it, when it waits, and what is pasted then. The desktop is the fake one of test_landing.py."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from test_blocks import SAID
from test_landing import _desk

from talkies import look_over, modes
from talkies.cleanup import CleanupProfile
from talkies.injector import EditRefused

TEXT, SEGMENTS = SAID
FIRST, SECOND, THIRD = (
    "The upload client gives up too early when the network drops for a moment."
    " I want it to try five times, starting at one second.",
    "Next thing, the progress bar. It jumps from ten to ninety and nobody believes it."
    " Count the bytes that were sent, not the parts.",
    "And the error message says unknown error, so show what the server said.",
)


@pytest.fixture
def desk(tmp_path, monkeypatch):
    instance, injector, pills = _desk(tmp_path, monkeypatch, where="follow", said=TEXT)
    instance.transcriber.transcribe = lambda _path: (TEXT, {"model": "fake", "segments": SEGMENTS})
    instance.pills, instance.opened, instance.copied = pills, [], []
    injector.old = []

    def replace_typed(old, new, *, target, field=None) -> str:
        if injector.at[0] != target or not injector.text.get(injector.at, "").endswith(old):
            raise EditRefused("Another app is in front")
        injector.old.append(old)
        injector.text[injector.at] = injector.text[injector.at].removesuffix(old) + new
        return "accessibility"

    injector.replace_typed = replace_typed
    monkeypatch.setattr(look_over, "IS_MACOS", True)
    monkeypatch.setattr("talkies.panel.IS_MACOS", True)
    monkeypatch.setattr("talkies.panel.secure", lambda _found: False)
    monkeypatch.setattr("talkies.macos_app.post_look_over", instance.opened.append)
    return instance


def dictate(instance, *, seconds: int = 90, hands_free: bool = True, move=None) -> dict:
    instance.handle({"command": "start", "mode": "dictation", "hands_free": hands_free})
    if instance.active.place is not None:
        instance.active.place.result(timeout=5)
    instance.active.started_at -= timedelta(seconds=seconds)
    if move is not None:
        instance.injector.at = move
    return instance.handle({"command": "stop"})


def look(instance, given: dict, *blocks: list[int], **more) -> dict:
    """Use the blocks of these numbers, each with all of its sentences; or ``order`` as it is."""

    view = instance.look.view(given["transcript_id"])
    ends = [*view["blocks"][1:], len(view["sentences"])]
    of = [list(range(*span)) for span in zip(view["blocks"], ends, strict=True)]
    order = more.pop("order", None) or [[one for n in some for one in of[n]] for some in blocks]
    return instance.handle(
        {
            "command": "look_paste",
            "transcript_id": view["id"],
            "stamp": view["stamp"],
            "order": order,
            **more,
        }
    )


def pasted(instance) -> str:
    return instance.injector.text.get(("42", "one", "body"), "")


def test_a_long_hands_free_dictation_is_pasted_and_the_pill_offers_to_look_it_over(desk) -> None:
    done = dictate(desk)
    assert pasted(desk).strip() == TEXT
    pill = desk.pills[-1]
    assert (pill["kind"], pill["second_action"]) == ("done", "look_over")
    assert pill["action"] == "undo_paste"
    assert desk.look.offered == done["transcript_id"]
    assert desk.handle({"command": "look_over"})["ok"]
    assert desk.opened == [done["transcript_id"]]


def test_its_page_is_kept_ready_only_while_it_can_be_asked_for(desk, monkeypatch) -> None:
    done = dictate(desk)
    assert desk.status()["look"] == done["transcript_id"]
    desk.look._until = 0.0  # the pill has gone
    assert desk.status()["look"] is None
    desk.config.behavior.look_over = "always"
    waits = dictate(desk)
    assert desk.status()["look"] == waits["transcript_id"]  # until it is pasted or left
    desk.handle({"command": "look_leave"})
    assert desk.status()["look"] is None


@pytest.mark.parametrize(
    "how", [{"seconds": 40}, {"hands_free": False}], ids=["a short one", "with the key held"]
)
def test_others_are_not_offered(desk, how) -> None:
    dictate(desk, **how)
    assert "second_action" not in desk.pills[-1]
    assert desk.look.offered is None


def test_one_thing_said_at_length_has_nothing_to_look_over(desk) -> None:
    one = "The upload client gives up too early when the network drops for a moment."
    desk.transcriber.transcribe = lambda _path: (one, {"model": "fake"})
    dictate(desk)
    assert "second_action" not in desk.pills[-1]


def test_it_is_not_offered_when_the_setting_says_so(desk) -> None:
    desk.config.behavior.look_over = "off"
    dictate(desk)
    assert "second_action" not in desk.pills[-1]


def test_with_always_nothing_is_pasted_before_it_was_looked_over(desk) -> None:
    desk.config.behavior.look_over = "always"
    done = dictate(desk)
    assert pasted(desk) == ""
    assert desk.opened == [done["transcript_id"]]
    assert (desk.pills[-1]["kind"], desk.pills[-1]["action"]) == ("held", "look_over")
    view = desk.look.view(done["transcript_id"])
    assert (view["way"], view["into"], view["waits"]) == ("paste", "Mail", True)
    assert look(desk, done, [2], [0]) == {"ok": True, "pasted": True}
    assert pasted(desk).strip() == f"{THIRD}\n\n{FIRST}"
    assert desk._held is None
    assert desk.store.get(done["transcript_id"])["status"] == "pasted"


def test_it_goes_to_the_app_it_was_said_in_and_not_the_one_in_front_now(desk) -> None:
    desk.config.behavior.look_over = "always"
    done = dictate(desk)
    desk.injector.at = ("77", "one", "body")
    assert look(desk, done, [0], [1], [2])["pasted"]
    assert set(desk.injector.text) == {("42", "one", "body")}


def test_leaving_the_card_keeps_a_waiting_one_in_history_only(desk) -> None:
    desk.config.behavior.look_over = "always"
    done = dictate(desk)
    assert desk.handle({"command": "look_leave"})["ok"]
    assert desk._held is None and pasted(desk) == ""
    assert desk.store.get(done["transcript_id"])["text"].strip() == TEXT


def test_a_mode_can_have_it_always_while_the_setting_is_off(desk) -> None:
    desk.config.behavior.look_over = "off"
    ramble = modes.Mode("Ramble", switches={"look_over": True})
    assert ramble.profile(desk.config).look_over
    assert not modes.Mode("Everyday").profile(desk.config).look_over
    desk.config.behavior.look_over = "always"
    assert modes.Mode("Everyday").profile(desk.config).look_over
    assert not CleanupProfile.from_config(desk.config, "note").look_over


def test_what_was_pasted_already_is_changed_where_it_stands(desk) -> None:
    done = dictate(desk)
    before = pasted(desk)
    assert desk.look.view(done["transcript_id"])["way"] == "replace"
    assert look(desk, done, [0], [2])["pasted"]
    assert desk.injector.old == [before]
    assert pasted(desk).strip() == f"{FIRST}\n\n{THIRD}"
    assert "Next thing" in desk.store.get(done["transcript_id"])["text"]  # History has all of it


def test_where_it_cannot_be_changed_it_is_copied_and_never_there_twice(desk) -> None:
    done = dictate(desk)
    before = pasted(desk)
    desk.injector.text[("42", "one", "body")] = before + "typed since"
    answer = look(desk, done, [0])
    assert answer["copied"] and desk.injector.clipboard == FIRST
    assert pasted(desk) == before + "typed since"
    assert desk.pills[-1]["detail"] == look_over.THERE_TWICE


def test_in_a_terminal_it_is_copied(desk, monkeypatch) -> None:
    done = dictate(desk)
    monkeypatch.setattr(look_over, "_terminal", lambda _target: True)
    assert desk.look.view(done["transcript_id"])["way"] == "copy"
    before = pasted(desk)
    assert look(desk, done, [1])["copied"]
    assert desk.injector.clipboard == SECOND and pasted(desk) == before


def test_blocks_that_were_joined_are_one_paragraph(desk) -> None:
    done = dictate(desk)
    assert look(desk, done, [2, 0], [1], copy=True)["copied"]
    assert desk.injector.clipboard == f"{THIRD} {FIRST}\n\n{SECOND}"


def test_only_its_own_blocks_each_once_and_of_the_text_as_it_is_now(desk) -> None:
    done = dictate(desk)
    for wrong in ([[0], [0]], [[99]], [[-1]]):
        assert look(desk, done, order=wrong)["ok"] is False
    assert look(desk, done)["ok"] is False
    stamp = desk.look.view(done["transcript_id"])["stamp"]
    desk.store.update_text(done["transcript_id"], "Something else. Next thing, another.")
    request = {"transcript_id": done["transcript_id"], "stamp": stamp, "order": [[0]]}
    assert "changed" in desk.handle({"command": "look_paste", **request})["error"]


def test_a_private_one_is_copied_for_this_mac_alone(desk, monkeypatch) -> None:
    done = dictate(desk)
    kept: list[str] = []
    monkeypatch.setattr(
        "talkies.panel.macos_pasteboard.copy_this_mac_only", lambda text: not kept.append(text)
    )
    desk.store.update_metadata(done["transcript_id"], {"private": True})
    assert look(desk, done, [2], copy=True)["copied"]
    assert kept == [THIRD] and desk.injector.clipboard == ""


def test_what_was_copied_while_talking_goes_along_whatever_is_left_out(desk) -> None:
    from talkies.while_talking import Copied, record, written

    copied = [Copied(0, "HTTP 429", 1.2, "Safari", placed=True)]
    text = TEXT.replace("unknown error", "[1]")
    ident = desk.store.save(
        mode="dictation",
        text=text + written(copied),
        raw_text=TEXT,
        audio_path=None,
        note_path=None,
        metadata={"copied": record(copied), "segments": SEGMENTS},
    )
    assert desk.look.view(ident)["copies"] == 1
    assert look(desk, {"transcript_id": ident}, [2])["copied"]
    assert desk.injector.clipboard == THIRD.replace("unknown error", "[1]") + written(copied)


def test_a_note_can_be_looked_over_and_a_meeting_or_a_discarded_one_cannot(desk) -> None:
    kept = {"text": TEXT, "raw_text": TEXT, "audio_path": None, "note_path": None, "metadata": {}}
    note = desk.store.save(mode="note", **kept)
    assert len(desk.look.view(note)["blocks"]) == 3
    assert desk.look.view(note)["play"] is False
    meeting = desk.store.save(mode="meeting", **kept)
    gone = desk.store.save(mode="dictation", status="cancelled", **kept)
    for ident in (meeting, gone, 999):
        assert desk.handle({"command": "look_view", "id": ident})["ok"] is False


REDIS = "I think it has to remember, so let's use Redis for that, one entry for each file."


def test_exactly_what_was_taken_back_can_be_left_out_of_its_block(desk) -> None:
    text = f"{FIRST} {REDIS} {SECOND} So no, not Redis, use Postgres."
    ident = desk.store.save(
        mode="note", text=text, raw_text=text, audio_path=None, note_path=None, metadata={}
    )
    view = desk.look.view(ident)
    (change,) = view["changes"]
    said = [one["text"] for one in view["sentences"]]
    assert " ".join(said) == text
    assert [said[n] for n in change["old"]] == [REDIS]
    assert "Postgres" in said[change["new"][-1]]
    rest = [n for n in range(len(said)) if n not in change["old"]]
    assert look(desk, {"transcript_id": ident}, order=[rest], copy=True)["copied"]
    assert desk.injector.clipboard == text.replace(f"{REDIS} ", "")


def test_the_card_is_kept_as_it_was_left_until_the_text_changes(desk) -> None:
    done = dictate(desk)
    view = desk.look.view(done["transcript_id"])
    assert view["left"] is None
    given = {"transcript_id": view["id"], "stamp": view["stamp"], "both": [0]}
    rows = [{"of": [0, 1], "gone": [1], "out": False}, {"of": [2, 3, 4, 5], "out": True}]
    assert desk.handle({"command": "look_keep", "rows": rows, **given})["ok"]
    desk.handle({"command": "look_leave"})
    left = desk.look.view(view["id"])["left"]
    assert (left["rows"][0], left["both"]) == (rows[0], [0])
    desk.store.update_text(view["id"], "Something else. Next thing, another.")
    assert desk.look.view(view["id"])["left"] is None
    desk.handle({"command": "look_keep", "rows": [], **given})
    assert desk.look._left == {}


def test_history_keeps_the_shorter_version_beside_the_whole(desk) -> None:
    done = dictate(desk)
    assert look(desk, done, [0], [2], copy=True)["copied"]
    row = desk.store.get(done["transcript_id"])
    kept = json.loads(row["metadata_json"])[look_over.LOOKED]
    assert (kept["text"], kept["how"]) == (f"{FIRST}\n\n{THIRD}", "copied")
    assert row["text"].strip() == TEXT
    desk.injector.clipboard = ""
    again = {"command": "paste_transcript", "transcript_id": row["id"], "what": "looked"}
    assert desk.handle(again)["ok"]
    assert desk.injector.clipboard == f"{FIRST}\n\n{THIRD}"
    look(desk, done, [0], [1], [2], copy=True)  # the whole of it: nothing shorter to show
    assert look_over.LOOKED not in json.loads(desk.store.get(row["id"])["metadata_json"])


def test_the_app_the_first_one_stays_in_is_named(desk, monkeypatch) -> None:
    done = dictate(desk)
    monkeypatch.setattr(look_over, "_terminal", lambda _target: True)
    view = desk.look.view(done["transcript_id"])
    assert (view["way"], view["there"]) == ("copy", "Mail")


def test_off_a_mac_it_opens_in_the_window(desk, monkeypatch) -> None:
    shown: list = []
    monkeypatch.setattr(look_over, "IS_MACOS", False)
    monkeypatch.setattr("talkies.daemon.show_window", lambda page, url: shown.append((page, url)))
    desk.dashboard_url = "http://127.0.0.1:8765/"
    done = dictate(desk)
    assert desk.pills[-1]["second_action"] == "look_over"
    assert desk.look.open()["ok"]
    assert shown == [(f"look-{done['transcript_id']}", desk.dashboard_url)]
    assert desk.look.view(done["transcript_id"])["way"] == "copy"
