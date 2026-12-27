"""Chapter suggestions share timestamps and source checks between window and assistant."""

import json
from pathlib import Path

import pytest
from test_mcp import call, save
from test_web_app import MEETING, run_page
from test_web_meeting import TALK

from talkies import chapters
from talkies.dashboard import _DashboardContext
from talkies.store import TranscriptStore


@pytest.fixture
def store(tmp_path):
    return TranscriptStore(tmp_path / "chapters.sqlite3")


def example():
    segments = [
        {"start": 0, "end": 5, "text": "We agreed to keep Atlas private."},
        {
            "start": 15,
            "end": 20,
            "speaker": "you",
            "text": "I'll send the Atlas plan on Wednesday.",
        },
        {"start": 70, "end": 80, "text": "Next topic, the invoice total."},
        {"start": 85, "end": 90, "text": "We agreed to use annual billing."},
    ]
    metadata = {"segments": segments}
    return {
        "id": 7,
        "mode": "meeting",
        "text": " ".join(s["text"] for s in segments),
        "metadata_json": json.dumps(metadata),
    }


def test_topic_excerpts_and_outcomes_share_source_times():
    row = example()
    found = chapters.for_meeting(row)
    assert [c["start"] for c in found] == [0, 70]
    assert found[0]["title"] == "We agreed to keep Atlas private."
    assert found[1]["end"] == 90
    assert found[0]["decisions"][0]["quote"] == "We agreed to keep Atlas private."
    assert found[0]["decisions"][0]["source"] == "transcript"
    assert found[0]["actions"][0]["at"] == "00:15"
    assert chapters.matching(found, "billing") == [found[1]]
    row["edited_at"] = "2026-12-28"
    row["text"] = "The new words do not have timestamps."
    assert chapters.for_meeting(row) == []


@pytest.mark.parametrize("start,end", [(float("nan"), 5), (-1, 5), (0, float("inf")), (5, 2)])
def test_invalid_times_have_no_chapters(start, end):
    row = example()
    assert (
        chapters.for_meeting(row, {"segments": [{"start": start, "end": end, "text": "Hello."}]})
        == []
    )


def test_mcp_chapters_match_dashboard_and_refuse_removed_private_or_discarded(store):
    row = example()
    n = save(store, "meeting", row["text"])
    store.update_metadata(n, json.loads(row["metadata_json"]))
    result = call("get_chapters", {"id": n}, store=store)
    assert not result["isError"]
    assert (
        result["structuredContent"]["chapters"] == _DashboardContext(None, store).get(n)["chapters"]
    )
    matched = call("get_chapters", {"id": n, "query": "invoice"}, store=store)
    assert len(matched["structuredContent"]["chapters"]) == 1
    store.update_metadata(n, {"private": True})
    assert call("get_chapters", {"id": n}, store=store)["isError"]
    store.update_metadata(n, {"private": False})
    store.set_status(n, "cancelled")
    assert call("get_chapters", {"id": n}, store=store)["isError"]
    store.delete_discarded(n)
    assert call("get_chapters", {"id": n}, store=store)["isError"]


def test_meeting_chapter_controls_escape_labels_and_seek(tmp_path: Path):
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
const item = talk();
item.chapters = [{ start: 20, end: 60, time: "00:20", title: "Next topic <script>",
    actions: [{text: "Send <b>plan", source: "transcript", at: "00:24"}], decisions: [] }];
await open(item);
const card = chaptersCard(item);
await press({action: "play-at", start: "20"});
return {card, time: nodes.player.currentTime, without: chaptersCard({...item, text_only: true})};
""",
    )
    assert 'data-start="20"' in result["card"]
    assert "&lt;script&gt;" in result["card"] and "<script>" not in result["card"]
    assert "unconfirmed" in result["card"] and "Send &lt;b&gt;plan" in result["card"]
    assert result["time"] == 20 and result["without"] == ""


def test_chapters_recompute_after_source_changes_and_filter_real_words():
    row = example()
    first = chapters.for_meeting(row)
    assert chapters.matching(first, "decisions") == []
    meta = json.loads(row["metadata_json"])
    meta["segments"][2]["text"] = "Next topic, the <private> receipts."
    row["metadata_json"] = json.dumps(meta)
    newer = chapters.for_meeting(row)
    assert "<private>" in newer[1]["title"]
    assert chapters.matching(newer, "invoice") == []
    assert chapters.for_meeting({**row, "mode": "dictation"}) == []
    assert chapters.for_meeting({**row, "status": "cancelled"}) == []


def test_stale_writeup_is_not_attached_to_current_chapters(monkeypatch):
    row = example()
    meta = json.loads(row["metadata_json"])
    meta["summary"] = "## Actions\n- Nobody: Publish it today."
    monkeypatch.setattr(chapters.notefile, "summary_is_stale", lambda *args: True)
    result = chapters.for_meeting(row, meta)
    assert result and all(not c["actions"] and not c["decisions"] for c in result)


@pytest.mark.parametrize(
    "damaged",
    [
        "bad",
        None,
        {},
        {"start": 1},
        {"start": float("nan"), "end": 4, "text": ""},
        {"start": 4, "end": 2, "text": ""},
        {"start": True, "end": 4, "text": ""},
        {"start": [], "end": 4, "text": ""},
    ],
)
def test_recovered_transcript_opens_without_chapters_from_damaged_raw_segments(store, damaged):
    text = "We agreed to use Atlas."
    n = save(store, "meeting", text)
    store.update_metadata(n, {"segments": [damaged, {"start": 0, "end": 5, "text": text}]})
    item = _DashboardContext(None, store).get(n)
    assert item["text"] == text and item["chapters"] == []
    result = call("get_chapters", {"id": n}, store=store)
    assert not result["isError"]
    assert result["structuredContent"]["chapters"] == []
    assert store.get(n)["text"] == text


@pytest.mark.parametrize("segments", ["bad", {"start": 0, "end": 5}, None])
def test_non_list_segments_offer_no_chapters(store, segments):
    n = save(store, "meeting", "Recovered words.")
    store.update_metadata(n, {"segments": segments})
    assert _DashboardContext(None, store).get(n)["chapters"] == []
    result = call("get_chapters", {"id": n}, store=store)
    assert not result["isError"] and result["structuredContent"]["chapters"] == []


def test_valid_overlapping_speakers_keep_chapters_and_outcomes(store):
    n = save(store, "meeting", "We agreed to use Atlas. I'll send it.")
    store.update_metadata(
        n,
        {
            "segments": [
                {"start": 0, "end": 8, "text": "We agreed to use Atlas.", "speaker": "them"},
                {"start": 3, "end": 10, "text": "I'll send it.", "speaker": "you"},
            ]
        },
    )
    item = _DashboardContext(None, store).get(n)
    [chapter] = item["chapters"]
    assert chapter["start"] == 0 and chapter["end"] == 10
    assert chapter["decisions"] and chapter["actions"]
    result = call("get_chapters", {"id": n}, store=store)
    assert not result["isError"] and result["structuredContent"]["chapters"] == [chapter]
