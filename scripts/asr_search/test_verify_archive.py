"""Archive checks must use original code and leave current source untouched."""

import subprocess

import pytest
import verify_archive


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def test_export_uses_pinned_tree_and_preserves_history(tmp_path, monkeypatch):
    repo, exported = tmp_path / "repo", tmp_path / "exported"
    repo.mkdir()
    exported.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.invalid")
    (repo / "code.py").write_text("original\n")
    git(repo, "add", "code.py")
    git(repo, "commit", "-qm", "original")
    revision = git(repo, "rev-parse", "HEAD")
    monkeypatch.setattr(verify_archive, "REVISION", revision)
    (repo / "code.py").write_text("current uncommitted source\n")
    verify_archive.export_snapshot(repo, exported)
    assert (exported / "code.py").read_text() == "original\n"
    assert (repo / "code.py").read_text() == "current uncommitted source\n"
    assert git(exported, "show", revision + ":code.py") == "original"


def test_missing_revision_fails_without_exporting(tmp_path, monkeypatch):
    git(tmp_path, "init", "-q")
    monkeypatch.setattr(verify_archive, "REVISION", "0" * 40)
    exported = tmp_path / "export"
    exported.mkdir()
    with pytest.raises(subprocess.CalledProcessError):
        verify_archive.export_snapshot(tmp_path, exported)
    assert list(exported.iterdir()) == []
