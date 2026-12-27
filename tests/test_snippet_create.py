"""A new snippet from a stale window cannot replace somebody's existing phrase."""

from pathlib import Path

from test_dashboard import TOKEN, FakeService, _send_json
from test_service import service

from talkies.config import config_dir, load_config
from talkies.dashboard import start_dashboard
from talkies.store import TranscriptStore


def test_new_snippet_refuses_an_existing_phrase_without_changing_saved_settings(
    tmp_path, monkeypatch
):
    instance = service(tmp_path, monkeypatch)
    assert instance.handle(
        {"command": "set_snippet", "trigger": "My greeting", "expansion": "Hello."}
    )["ok"]
    refused = instance.handle(
        {
            "command": "set_snippet",
            "trigger": "  MY   GREETING  ",
            "expansion": "Another greeting.",
            "only_new": True,
        }
    )
    assert refused["ok"] is False
    assert "already a snippet" in refused["error"]
    assert instance.config.snippets == {"My greeting": "Hello."}
    assert load_config(config_dir() / "config.toml").snippets == {"My greeting": "Hello."}
    assert instance.handle(
        {
            "command": "set_snippet",
            "trigger": "Another greeting",
            "expansion": "Welcome.",
            "only_new": True,
        }
    )["ok"]
    # Explicit edits and Undo still use the existing upsert behavior.
    assert instance.handle(
        {"command": "set_snippet", "trigger": "My greeting", "expansion": "Good morning."}
    )["ok"]
    assert instance.config.snippets == {
        "My greeting": "Good morning.",
        "Another greeting": "Welcome.",
    }


def test_dashboard_carries_new_snippet_confirmation_to_the_service(tmp_path: Path):
    fake = FakeService(TranscriptStore(tmp_path / "history.sqlite3"))
    dashboard = start_dashboard(fake, port=0, token=TOKEN)
    try:
        _send_json(
            f"{dashboard.url}api/snippets",
            "POST",
            {"trigger": "my greeting", "expansion": "Hello.", "only_new": True},
        )
        assert fake.requests[-1] == {
            "command": "set_snippet",
            "trigger": "my greeting",
            "expansion": "Hello.",
            "only_new": True,
        }
    finally:
        dashboard.shutdown()
