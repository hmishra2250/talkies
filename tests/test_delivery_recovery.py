"""Recover complete words after delivery fails without treating partial speech as complete."""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest
from test_retention import audio_of, saved
from test_service import service
from test_web_app import MEETING, run_page

from talkies.injector import InjectionError
from talkies.store import TranscriptStore


def put(store, *, ago=0, metadata=None, text="My complete words", status="saved"):
    return store.save(
        mode="dictation",
        text=text,
        audio_path=None,
        note_path=None,
        metadata=metadata or {},
        status=status,
        app_name="Editor",
        created_at=datetime.now().astimezone() - timedelta(days=ago),
    )


def test_confirmed_paste_failure_keeps_copy_without_retry_or_partial_warning(tmp_path):
    result = run_page(
        tmp_path,
        MEETING
        + """
const item = meeting(7, { mode: "dictation", status: "failed", text: "Complete <words>",
  audio_path: null, metadata: { delivery: { state: "failed" } } });
return { row: histRow(item), detail: detailCard(item) };
""",
    )
    assert "Not pasted" in result["row"]
    assert 'data-action="copy"' in result["detail"]
    assert 'data-action="retry"' not in result["detail"]
    assert "Complete &lt;words&gt;" in result["detail"]
    assert "may be incomplete" not in result["detail"]
    assert "Copy" in result["detail"]


@pytest.mark.parametrize(
    "metadata", [{}, {"error": "Decoder stopped"}, {"recovery": {"reason": "interrupted"}}]
)
def test_partial_or_legacy_failure_is_never_called_complete(tmp_path, metadata):
    result = run_page(
        tmp_path,
        MEETING
        + """
const item = meeting(7, { mode: "dictation", status: "failed", text: "Only the start",
  audio_path: "/kept.wav", metadata: METADATA });
return { detail: detailCard(item) };
""".replace("METADATA", json.dumps(metadata)),
    )
    assert "may be incomplete" in result["detail"]
    assert 'data-action="retry"' in result["detail"]
    assert 'data-action="copy"' not in result["detail"]


def test_copy_resolves_home_prompt_only_after_success_and_never_claims_paste(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    key = put(instance.store)
    instance.store.set_delivery(key, "failed")
    found = instance.handle({"command": "home_recall"})["to_copy"]
    assert found == {
        "id": key,
        "created_at": instance.store.get(key)["created_at"],
        "app_name": "Editor",
    }
    assert instance.store.to_retry() is None
    calls = []

    def inject(text, *, paste=True, **kwargs):
        calls.append((text, paste))
        raise InjectionError("Clipboard unavailable")

    monkeypatch.setattr(instance.injector, "inject", inject)
    assert not instance.handle({"command": "paste_transcript", "transcript_id": key})["ok"]
    assert instance.store.to_copy()["id"] == key
    monkeypatch.setattr(
        instance.injector,
        "inject",
        lambda text, *, paste=True, **kwargs: calls.append((text, paste)),
    )
    done = instance.handle({"command": "paste_transcript", "transcript_id": key})
    assert done["ok"] and done["delivery"] == "clipboard"
    assert all(paste is False for _, paste in calls)
    assert instance.store.get(key)["status"] == "failed"
    assert instance.store.to_copy() is None
    assert json.loads(instance.store.get(key)["metadata_json"])["delivery"]["copied_at"]


def test_home_prompt_ignores_old_private_discarded_partial_and_superseded_failures(tmp_path):
    store = TranscriptStore(tmp_path / "h.db")
    put(store, status="failed", metadata={"error": "Decoder stopped"})
    old = put(store, ago=30)
    store.set_delivery(old, "failed")
    private = put(store, metadata={"private": True})
    store.set_delivery(private, "failed")
    discarded = put(store)
    store.set_delivery(discarded, "failed")
    store.set_status(discarded, "cancelled")
    assert store.to_copy() is None
    key = put(store)
    store.set_delivery(key, "failed")
    assert store.to_copy()["id"] == key
    put(store, status="pasted")
    assert store.to_copy() is None


def test_missed_pastes_do_not_each_rescan_history(tmp_path, monkeypatch):
    store = TranscriptStore(tmp_path / "h.db")
    when = datetime.now().astimezone()
    with store._connect() as db:
        db.executemany(
            """INSERT INTO transcripts (created_at, mode, text, status, metadata_json)
               VALUES (?, 'dictation', 'words', 'pasted', '{}')""",
            [(when.isoformat(),)] * 2000,
        )
    monkeypatch.setattr(store, "_connect", lambda: db)

    def work(failures):
        with db:
            db.execute(
                """UPDATE transcripts SET status = 'failed', metadata_json = ?
                   WHERE id > ?""",
                (json.dumps({"delivery": {"state": "failed"}}), 2000 - failures),
            )
        # Count instructions instead of relying on the speed of the test machine.
        ticks = 0

        def count():
            nonlocal ticks
            ticks += 1
            return 0

        db.set_progress_handler(count, 1000)
        try:
            assert store.to_copy(when)["id"] == 2000
        finally:
            db.set_progress_handler(None, 0)
        return ticks

    try:
        one = work(1)
        assert work(80) < 5 * one + 50
    finally:
        db.close()


def test_newer_paste_uses_the_instant_before_the_row_number(tmp_path):
    store = TranscriptStore(tmp_path / "h.db")
    now = datetime.fromisoformat("2026-12-28T04:30:00+05:30")
    put(store, status="pasted")
    key = put(store)
    store.set_delivery(key, "failed")
    with store._connect() as db:
        db.execute("UPDATE transcripts SET created_at='2026-12-27T22:59:00Z'")
        db.execute(
            "UPDATE transcripts SET created_at='2026-12-28T04:28:00+05:30' WHERE id=?", (key,)
        )
    assert store.to_copy(now) is None
    with store._connect() as db:
        db.execute(
            "UPDATE transcripts SET created_at='2026-12-28T04:29:00+05:30' WHERE id=?", (key,)
        )
    assert store.to_copy(now)["id"] == key


def test_delivery_marker_preserves_other_metadata_and_discard_wins(tmp_path):
    store = TranscriptStore(tmp_path / "h.db")
    key = put(store, metadata={"private": True, "source": "test"})
    assert store.set_delivery(key, "failed")
    metadata = json.loads(store.get(key)["metadata_json"])
    assert metadata["private"] and metadata["source"] == "test"
    assert metadata["delivery"]["state"] == "failed"
    store.set_status(key, "cancelled")
    assert not store.set_delivery(key, "pasted")
    assert store.get(key)["status"] == "cancelled"


def test_retention_prunes_only_confirmed_complete_paste_failures(tmp_path):
    store = TranscriptStore(tmp_path / "h.db")
    folder = tmp_path / "audio"
    complete = saved(store, folder, "dictation", 90)
    store.set_delivery(complete, "failed")
    legacy = saved(store, folder, "dictation", 90, status="failed")
    partial = saved(store, folder, "dictation", 90, status="failed")
    store.update_metadata(partial, {"recovery": {"reason": "interrupted"}})
    empty = saved(store, folder, "dictation", 90, text="")
    store.set_delivery(empty, "failed")
    assert store.count_prunable(14) == 1
    assert store.prune_audio(14) == 1
    assert audio_of(store, complete) is None
    assert store.get(complete)["text"] == "Tea at four."
    assert all(audio_of(store, key) for key in [legacy, partial, empty])


@pytest.mark.parametrize("late", [False, True])
def test_real_paste_failure_marks_complete_words_even_if_history_save_was_late(
    tmp_path, monkeypatch, late
):
    import sqlite3

    from test_finishing import _start

    instance = service(tmp_path, monkeypatch)
    _start(instance)
    if late:
        save = instance.store.save
        attempts = []

        def save_after(**row):
            attempts.append(row)
            if len(attempts) == 1:
                raise sqlite3.OperationalError("database is locked")
            return save(**row)

        monkeypatch.setattr(instance.store, "save", save_after)

    def refuse(*args, **kwargs):
        raise InjectionError("No paste permission")

    monkeypatch.setattr(instance.injector, "inject", refuse)
    done = instance.handle({"command": "stop"})
    row = instance.store.get(done["transcript_id"])
    assert row["status"] == "failed" and row["text"] == "hello\nworld"
    assert json.loads(row["metadata_json"])["delivery"]["state"] == "failed"
    assert instance.store.to_copy()["id"] == row["id"]


def test_late_unasked_paste_marks_delivery_and_removes_stale_undo(tmp_path, monkeypatch):
    from test_finishing import _start

    instance = service(tmp_path, monkeypatch)
    _start(instance)
    done = instance.handle({"command": "stop"})
    assert done["status"] == "pasted"
    instance._paste_unasked(instance._last_paste.at, True)
    row = instance.store.get(done["transcript_id"])
    assert json.loads(row["metadata_json"])["delivery"]["state"] == "failed"
    assert instance.store.to_copy()["id"] == row["id"]
    assert not instance.undo_paste()["ok"]


def test_copied_newest_failure_does_not_resurface_older_one(tmp_path):
    store = TranscriptStore(tmp_path / "h.db")
    older = put(store)
    store.set_delivery(older, "failed")
    newest = put(store)
    store.set_delivery(newest, "failed")
    assert store.to_copy()["id"] == newest
    store.copied_delivery(newest, datetime.now().astimezone().isoformat())
    assert store.to_copy() is None


def test_delivery_record_reaches_window_without_word_times(tmp_path):
    from talkies.dashboard import _normalise_transcript

    store = TranscriptStore(tmp_path / "h.db")
    key = put(store, metadata={"segments": [{"text": "hello", "words": [["hello", 0.0]]}]})
    store.set_delivery(key, "failed")
    item = _normalise_transcript(store.get(key))
    assert item["metadata"]["delivery"]["state"] == "failed"
    assert "words" not in item["metadata"]["segments"][0]


PARTIAL_MARKERS = [
    {"words_missing": 2.3},
    {"cut_short": True},
    {"inputs_ended": [{"input": "microphone", "at": "2026-12-28T03:00:00+05:30"}]},
    {"audio_missing": {"recorded_seconds": 10.0, "missing_seconds": 2.0}},
    {"recovery": {"reason": "capture_error"}},
]


@pytest.mark.parametrize("marker", PARTIAL_MARKERS)
def test_partial_failed_paste_preserves_copy_warning_and_audio_retry(tmp_path, marker):
    result = run_page(
        tmp_path,
        MEETING
        + """
const item = meeting(7, { mode: "dictation", status: "failed", text: "Only the saved words",
  audio_path: "/kept.wav", metadata: { ...MARKER, delivery: { state: "failed" } } });
return { detail: detailCard(item), withoutAudio: detailCard({ ...item, audio_path: null }),
  copy: itemCommands(item).find(one => one.action === "copy"),
  retry: itemCommands(item).find(one => one.action === "retry") };
""".replace("MARKER", json.dumps(marker)),
    )
    assert "Only the saved words" in result["detail"]
    assert 'data-action="copy"' in result["detail"]
    assert 'data-action="retry"' in result["detail"]
    assert "may be incomplete" in result["detail"]
    assert 'data-action="copy"' in result["withoutAudio"]
    assert 'data-action="retry"' not in result["withoutAudio"]
    assert result["copy"]["key"] == "Enter" and result["copy"]["main"] is True
    assert not result["retry"].get("main") and result["retry"].get("key") != "Enter"
    if "words_missing" in marker:
        assert "speech gave no words" in result["detail"]
    if "inputs_ended" in marker:
        assert "Your microphone stopped" in result["detail"]
    if "audio_missing" in marker:
        assert "was never captured" in result["detail"]
    if "recovery" in marker:
        assert "recording stopped unexpectedly" in result["detail"]


@pytest.mark.parametrize("marker", PARTIAL_MARKERS)
def test_partial_failed_paste_audio_is_protected_from_retention(tmp_path, marker):
    store = TranscriptStore(tmp_path / "h.db")
    key = saved(store, tmp_path / "audio", "dictation", 90)
    store.update_metadata(key, marker)
    store.set_delivery(key, "failed")
    assert store.count_prunable(14) == 0
    assert store.prune_audio(14) == 0
    assert audio_of(store, key)


@pytest.mark.parametrize("status", ["saved", "pasted", "cancelled", "failed"])
def test_ordinary_copy_never_attempts_delivery_metadata_write(tmp_path, monkeypatch, status):
    instance = service(tmp_path, monkeypatch)
    key = put(instance.store, status=status)
    before = instance.store.get(key)["metadata_json"]

    def unexpected(*args, **kwargs):
        raise AssertionError("Copying ordinary history must not write delivery metadata")

    monkeypatch.setattr(instance.store, "copied_delivery", unexpected)
    done = instance.handle({"command": "paste_transcript", "transcript_id": key})
    assert done["ok"] and done["delivery"] == "clipboard"
    assert instance.store.get(key)["metadata_json"] == before


@pytest.mark.parametrize("late", [False, True])
def test_cut_short_paste_failure_records_missing_speech_even_when_saved_late(
    tmp_path, monkeypatch, late
):
    import sqlite3

    from test_finishing import _start

    instance = service(tmp_path, monkeypatch)
    _start(instance)
    instance.active.cut_short = True
    instance.active.cut_by = "the microphone stopped"
    if late:
        save = instance.store.save
        attempts = []

        def save_after(**row):
            attempts.append(row)
            if len(attempts) == 1:
                raise sqlite3.OperationalError("database is locked")
            return save(**row)

        monkeypatch.setattr(instance.store, "save", save_after)

    def refuse(*args, **kwargs):
        raise InjectionError("No paste permission")

    monkeypatch.setattr(instance.injector, "inject", refuse)
    done = instance.handle({"command": "stop"})
    row = instance.store.get(done["transcript_id"])
    metadata = json.loads(row["metadata_json"])
    assert metadata["cut_short"] is True
    assert metadata["delivery"]["state"] == "failed"
    assert row["text"]
    with instance.store._connect() as connection:
        connection.execute(
            "UPDATE transcripts SET created_at = ? WHERE id = ?",
            ((datetime.now().astimezone() - timedelta(days=90)).isoformat(), row["id"]),
        )
    assert instance.store.count_prunable(14) == 0


@pytest.mark.parametrize("marker", [{}, {"words_missing": 2.0}, {"cut_short": True}])
def test_corrected_failed_paste_requires_confirmation_and_keeps_original_version(
    tmp_path, monkeypatch, marker
):
    from test_retry_turns import saved as recorded

    from talkies import earlier_text

    instance = service(tmp_path, monkeypatch)
    key = recorded(
        instance,
        tmp_path,
        seconds=2,
        text="The saved words",
        raw_text="the saved words",
        metadata=marker,
    )
    instance.store.set_delivery(key, "failed")
    instance.correct_text(key, "My own correction")
    instance.transcriber.transcribe = lambda _path: ("A new transcription", {"model": "new"})
    request = {"command": "retry_transcript", "transcript_id": key}
    refused = instance.handle(request)
    assert not refused["ok"] and refused["error"] == earlier_text.CORRECTED
    assert instance.store.get(key)["text"] == "My own correction"
    done = instance.handle({**request, "replace_corrected": True})
    assert done["ok"], done
    metadata = json.loads(instance.store.get(key)["metadata_json"])
    assert metadata["before"]["text"] == "My own correction"
    assert metadata["before"]["edited_at"]
    restored = instance.handle({"command": "put_back_transcript", "transcript_id": key})
    assert restored["ok"] and restored["text"] == "My own correction"


def test_unedited_failed_paste_keeps_its_saved_words_as_a_version(tmp_path, monkeypatch):
    from test_retry_turns import saved as recorded

    instance = service(tmp_path, monkeypatch)
    key = recorded(
        instance, tmp_path, seconds=2, text="The saved words", raw_text="the saved words"
    )
    instance.store.set_delivery(key, "failed")
    instance.transcriber.transcribe = lambda _path: ("A new transcription", {"model": "new"})
    assert instance.handle({"command": "retry_transcript", "transcript_id": key})["ok"]
    assert (
        json.loads(instance.store.get(key)["metadata_json"])["before"]["text"] == "The saved words"
    )
    assert (
        instance.handle({"command": "put_back_transcript", "transcript_id": key})["text"]
        == "The saved words"
    )


@pytest.mark.parametrize("marker", [{}, {"words_missing": 2.0}])
def test_retry_of_corrected_failed_paste_asks_before_sending_and_remembers_chosen_model(
    tmp_path, marker
):
    from test_web_again import HISTORY

    result = run_page(
        tmp_path,
        HISTORY
        + """
item = { ...item, status: "failed", edited: true,
  metadata: { ...MARKER, delivery: { state: "failed" } } };
S.hist.items = [item]; S.sel = item.id; updateHistory();
await retry(item, "whisper:tiny");
const asks = page().includes("Replace the text you corrected?");
const before = sent("retry").length;
await click({ action: "replace-cancel" });
const cancelled = !page().includes("Replace the text you corrected?");
await retry(item, "whisper:tiny");
await click({ action: "replace-confirm" });
return { asks, before, cancelled, requests: sent("retry") };
""".replace("MARKER", json.dumps(marker)),
    )
    assert result["asks"] and result["cancelled"]
    assert result["before"] == 0
    assert result["requests"] == [
        {"shown": "print", "model": "whisper:tiny", "replace_corrected": True}
    ]


def test_failed_paste_retry_has_normal_window_undo(tmp_path, monkeypatch):
    from test_retry_turns import saved as recorded

    from talkies import earlier_text
    from talkies.dashboard import _DashboardContext

    instance = service(tmp_path, monkeypatch)
    key = recorded(
        instance, tmp_path, seconds=2, text="The saved words", raw_text="the saved words"
    )
    instance.store.set_delivery(key, "failed")
    instance.correct_text(key, "My corrected words")
    before = instance.store.get(key)
    instance.transcriber.transcribe = lambda _path: ("A new transcription", {"model": "new"})
    context = _DashboardContext(instance, instance.store)
    result = context.retry(
        "retry_transcript", key, {"shown": earlier_text.shown(before), "replace_corrected": True}
    )
    assert result["text"] == "A new transcription" and result["undo"]
    context.take_back(result["undo"])
    restored = instance.store.get(key)
    assert restored["text"] == before["text"] and restored["edited_at"] == before["edited_at"]
    # Window Undo restores text. It keeps the retry's saved status and claims no paste.
    assert restored["status"] == "saved"


def test_failed_paste_retry_confirmation_rejects_text_changed_since_prompt(tmp_path, monkeypatch):
    from test_retry_turns import saved as recorded

    from talkies import earlier_text

    instance = service(tmp_path, monkeypatch)
    key = recorded(
        instance, tmp_path, seconds=2, text="The saved words", raw_text="the saved words"
    )
    instance.store.set_delivery(key, "failed")
    instance.correct_text(key, "My corrected words")
    shown = earlier_text.shown(instance.store.get(key))
    instance.correct_text(key, "A later correction")
    done = instance.handle(
        {
            "command": "retry_transcript",
            "transcript_id": key,
            "replace_corrected": True,
            "shown": shown,
        }
    )
    assert not done["ok"] and done["error"] == earlier_text.CHANGED
    assert instance.store.get(key)["text"] == "A later correction"


@pytest.mark.parametrize("marker,can_retry", [({}, False), ({"words_missing": 2.0}, True)])
def test_failed_paste_palette_allows_correction_and_only_needed_retry(tmp_path, marker, can_retry):
    result = run_page(
        tmp_path,
        MEETING
        + """
const item = meeting(7, { mode: "dictation", status: "failed", text: "Saved words",
  audio_path: "/kept.wav", metadata: { ...MARKER, delivery: { state: "failed" } } });
S.page = "history"; S.hist.items = [item]; S.sel = item.id;
return Object.fromEntries(["copy", "edit", "retry"].map(id =>
  [id, Boolean(COMMANDS.find(command => command.id === id).when())]));
""".replace("MARKER", json.dumps(marker)),
    )
    assert result == {"copy": True, "edit": True, "retry": can_retry}


@pytest.mark.parametrize("failed_paste", [False, True])
def test_retry_keeps_capture_cut_short_fact(tmp_path, monkeypatch, failed_paste):
    from test_retry_turns import saved as recorded

    instance = service(tmp_path, monkeypatch)
    key = recorded(
        instance,
        tmp_path,
        seconds=2,
        text="The saved words",
        raw_text="the saved words",
        metadata={"cut_short": True},
    )
    if failed_paste:
        instance.store.set_delivery(key, "failed")
    instance.transcriber.transcribe = lambda _path: ("A new transcription", {"model": "new"})
    done = instance.handle({"command": "retry_transcript", "transcript_id": key})
    assert done["ok"], done
    assert json.loads(instance.store.get(key)["metadata_json"])["cut_short"] is True


def test_cut_short_warning_stays_visible_after_successful_retry(tmp_path):
    result = run_page(
        tmp_path,
        MEETING
        + """
const item = meeting(7, { mode: "dictation", status: "saved", text: "The recovered part",
  audio_path: "/kept.wav", metadata: { cut_short: true, retried: true } });
return { detail: detailCard(item) };
""",
    )
    assert "recording stopped before it finished" in result["detail"]
    assert "some words may be missing" in result["detail"]
