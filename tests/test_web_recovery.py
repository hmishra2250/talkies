"""Failed saved recordings remain visible and can be retried from the window."""

from pathlib import Path

from test_web_app import MEETING, run_page


def test_failed_history_keeps_audio_error_and_partial_transcript(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
const item = meeting(7, { status: "failed", text: "Only the start <spoken>",
  audio_path: "/private/recording.wav", metadata: { error: "Decoder <failed>" } });
return { row: histRow(item), detail: detailCard(item),
  missing: detailCard({ ...item, audio_path: null, text: "" }) };
""",
    )
    assert "Not written" in result["row"]
    assert "sound kept" in result["row"]
    assert "No speech" not in result["row"]
    assert 'data-action="play"' in result["detail"]
    assert 'data-action="retry"' in result["detail"]
    assert "Try again" in result["detail"]
    assert "Decoder &lt;failed&gt;" in result["detail"]
    assert "Only the start &lt;spoken&gt;" in result["detail"]
    assert "may be incomplete" in result["detail"]
    assert 'data-action="copy"' not in result["detail"]
    assert 'data-action="retry"' not in result["missing"]
    assert "Its sound was not kept" in result["missing"]


def test_failed_meeting_offers_recording_instead_of_chat(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
S.meetings = [meeting(7, { status: "failed", text: "", audio_path: "/a.wav" })];
S.live = { active: false };
go("meetings");
await H.advance(0);
return { page: nodes.page.innerHTML, past: region("mtg-past").innerHTML,
  chat: S.chatTarget };
""",
    )
    assert "The last meeting wasn’t written" in result["page"]
    assert 'data-action="open-item" data-id="7">Listen or try again' in result["page"]
    assert "Not written" in result["past"]
    assert "sound kept" in result["past"]
    assert "No speech" not in result["past"]
    assert "Chat about the last meeting" not in result["page"]
    assert result["chat"] is None


def test_retry_updates_meetings_and_restores_success_actions(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
const failed = meeting(7, { status: "failed", text: "", audio_path: "/a.wav" });
const done = { ...failed, status: "saved", text: "All recovered words", words: 3 };
S.hist.items = [failed]; S.meetings = [failed]; S.sel = 7;
H.routes["/api/transcripts/7/retry"] = () => ({ ok: true, item: done });
await retry(failed);
return { sent: H.sent("/api/transcripts/7/retry").map(r => r.body),
  detail: detailCard(S.hist.items[0]), meeting: S.meetings[0].text,
  busy: S.busy.has(7), toast: nodes.toast.textContent };
""",
    )
    assert result["sent"] == [{}]
    assert "All recovered words" in result["detail"]
    assert 'data-action="copy"' in result["detail"]
    assert 'data-action="retry"' not in result["detail"]
    assert result["meeting"] == "All recovered words"
    assert result["busy"] is False
    assert result["toast"] == "Transcribed 3 words"


def test_failed_retry_refreshes_error_and_keeps_retry_available(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
const failed = meeting(7, { status: "failed", text: "", audio_path: "/a.wav" });
S.hist.items = [failed]; S.sel = 7;
H.routes["/api/transcripts/7/retry"] = () => ({ ok: false, error: "Retry failed" });
H.routes["/api/transcripts/7"] = () => ({ ok: true,
  item: { ...failed, metadata: { error: "Model load failed" } } });
await retry(failed);
return { detail: detailCard(S.hist.items[0]), busy: S.busy.has(7),
  toast: nodes.toast.textContent };
""",
    )
    assert "Model load failed" in result["detail"]
    assert 'data-action="retry"' in result["detail"]
    assert result["busy"] is False
    assert result["toast"] == "Retry failed"


def test_recovery_filters_use_server_groups_and_preserve_search_and_paging(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
S.hist.query = "find this";
return ["all", "failed", "recovery:signal", "recovery:quiet",
  "recovery:error", "status:failed", "meeting"].map(filter => {
  S.hist.filter = filter;
  return Object.fromEntries(historyQuery({ before_id: "18" }));
});
""",
    )
    common = {"limit": "40", "before_id": "18", "query": "find this", "discarded": "no"}
    assert result == [
        common,
        {**common, "recovery": "all"},
        {**common, "recovery": "signal"},
        {**common, "recovery": "quiet"},
        {**common, "recovery": "error"},
        {**{k: v for k, v in common.items() if k != "discarded"}, "status": "failed"},
        {**common, "mode": "meeting"},
    ]


def test_filter_counts_come_from_the_whole_server_panel(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
H.routes["/api/history"] = () => ({ ok: true, items: [],
  recovery_counts: { all: 18, signal: 7, quiet: 0, error: 11 } });
await loadHistory({ reset: true });
const counted = histFilters().filter(([key]) => key === "failed" || key.startsWith("recovery:"));
await setHistFilter("failed");
const kinds = failureKinds().match(/<button.*?<\\/button>/g)
  .map((one) => one.replace(/<[^>]+>/g, ""));
H.routes["/api/history"] = () => ({ ok: true, items: [] });
await loadHistory({ reset: true });
return { counted, kinds, older: histFilters().find(([key]) => key === "failed")[1] };
""",
    )
    assert result == {
        # One entry in the pull-down; the kinds there are, once it is chosen.
        "counted": [["failed", "Needs a look (18)"]],
        "kinds": [
            "Can be tried again 18",
            "Sound, but no text 7",
            "Stopped by an error 11",
            "No audio",
            "Failed dictations",
            "All",
        ],
        "older": "Needs a look",
    }


def test_recovery_details_describe_signal_without_asserting_speech(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
return ["present", "quiet", "silent", "unknown"].map(signal => {
  const item = meeting(7, { status: "failed", text: "", audio_path: "/a.wav", metadata: {
    recovery: { reason: "no_output", signal, audio_seconds: 3.5, wall_seconds: 8,
      peak_dbfs: signal === "silent" ? null : -24, rms_dbfs: -43.25 }
  } });
  return { row: histRow(item), detail: detailCard(item) };
});
""",
    )
    assert "sound detected" in result[0]["row"]
    assert "Sound was detected, but the model returned no text" in result[0]["detail"]
    assert "very quiet" in result[1]["detail"]
    assert "recording is silent" in result[2]["detail"]
    assert "audio level unknown" in result[3]["row"]
    for item in result:
        assert "No text returned" in item["row"]
        assert 'data-action="retry"' in item["detail"]
        assert "Saved audio" in item["detail"]
        assert "Recording session" in item["detail"]
        assert "Average · -43.3 dBFS" in item["detail"]
        assert "does not establish whether speech is present" in item["detail"]
        assert "NaN" not in item["detail"]


def test_capture_error_says_saved_audio_may_be_incomplete(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
return detailCard(meeting(7, { status: "failed", text: "", audio_path: "/a.wav", metadata: {
  recovery: { reason: "capture_error", signal: "unknown", audio_seconds: null },
  error: "Recorder failed <details>"
} }));
""",
    )
    assert "Recording interrupted" in result
    assert "may end before you finished speaking" in result
    assert "Recorder failed &lt;details&gt;" in result
    assert 'data-action="retry"' in result


def test_settings_explains_failed_audio_retention_when_normal_retention_is_off(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        """
S.settings = { switches: { keep_dictation_audio: false,
  keep_note_audio: false, keep_meeting_audio: false }, options: {} };
return settingsPage();
""",
    )
    assert "If transcription fails or returns no text" in result
    assert "keeps the audio for retry even when audio saving is off" in result
