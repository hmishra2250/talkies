"""Generated names update only the original heading in a Talkies Markdown note."""

from pathlib import Path

import pytest

from talkies import notefile


def note(title: str = "Meeting transcript", *, fact: str = "Recorded") -> str:
    return (
        f"# {notefile.as_words(title)}\n\n- {fact}: 2026-12-31T17:00:00+05:30\n\n"
        "## My notes\n\nKeep this.\n\n## Transcript\n\nShip Monday.\n\n"
        "## Follow-up\n\nCheck the deployment.\n"
    )


@pytest.mark.parametrize("fact", ["Recorded", "Added"])
@pytest.mark.parametrize("before", ["Meeting transcript", "Call & customer <review>"])
def test_generated_title_replaces_only_the_original_heading(tmp_path: Path, fact, before):
    path = tmp_path / "unchanged-file-name.md"
    original = note(before, fact=fact)
    path.write_text(original)
    after = "Launch & customer <review>"
    assert notefile.update(path, generated_title=(before, after))
    body = path.read_text()
    assert body == original.replace(
        f"# {notefile.as_words(before)}\n", f"# {notefile.as_words(after)}\n", 1
    )
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize(
    "original",
    [
        note("My own meeting title"),
        "# Meeting transcript\n\n## Transcript\n\nShip Monday.\n",
        note().replace("- Recorded:", "- Custom:"),
        note().replace("## Transcript", "## My transcript"),
        "My introduction.\n\n" + note(),
    ],
)
def test_generated_title_preserves_external_heading_or_document_changes(tmp_path, original):
    path = tmp_path / "meeting.md"
    path.write_text(original)
    assert notefile.update(path, generated_title=("Meeting transcript", "Monday launch"))
    assert path.read_text() == original


@pytest.mark.parametrize(
    "before,after",
    [
        ("", "Monday launch"),
        ("Meeting transcript", ""),
        ("Meeting transcript", "   "),
        ("Meeting transcript", "x" * 121),
        ("Meeting transcript\n", "Monday launch"),
        ("Meeting transcript", "Monday launch\n## Injected"),
        ("Meeting transcript", "Monday launch\rOther"),
        ("Meeting transcript", "Monday launch\x00Other"),
        ("Meeting transcript", "Monday launch\x7fOther"),
        ("Meeting transcript", "Monday launch\u2028Other"),
    ],
)
def test_generated_title_rejects_empty_long_or_multiline_input(tmp_path, before, after):
    path = tmp_path / "meeting.md"
    original = note()
    path.write_text(original)
    assert notefile.update(path, generated_title=(before, after))
    assert path.read_text() == original


def test_generated_title_cannot_partially_commit_when_existing_summary_is_protected(tmp_path):
    path = tmp_path / "meeting.md"
    original = notefile.with_summary(note(), "My existing notes")
    path.write_text(original)
    with pytest.raises(notefile.ExistingSummary):
        notefile.update(
            path,
            summary="New automatic notes",
            adding_only=True,
            generated_title=("Meeting transcript", "Monday launch"),
        )
    assert path.read_text() == original


def test_generated_title_and_automatic_summary_share_one_update(tmp_path):
    path = tmp_path / "meeting.md"
    original = note()
    path.write_text(original)
    assert notefile.update(
        path,
        summary="## Decisions\n- Ship Monday.",
        adding_only=True,
        generated_title=("Meeting transcript", "Monday launch"),
    )
    expected = notefile.with_summary(original, "## Decisions\n- Ship Monday.")
    assert path.read_text() == expected.replace("# Meeting transcript\n", "# Monday launch\n", 1)


def test_generated_title_does_not_recreate_a_deleted_note(tmp_path):
    path = tmp_path / "deleted.md"
    assert not notefile.update(path, generated_title=("Meeting transcript", "Monday launch"))
    assert not path.exists()
