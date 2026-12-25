"""Reading a project's names: what is collected, what is never opened, what is kept."""

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from talkies import project_names
from talkies.project_names import ProjectNames, git_root, identifiers_in, read_project

pytestmark = pytest.mark.skipif(project_names._git_program() is None, reason="git is not installed")


def git(root: Path, *arguments: str) -> None:
    subprocess.run(
        [project_names._git_program(), "-C", str(root), *arguments],
        check=True,
        capture_output=True,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(root),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "Sam",
            "GIT_AUTHOR_EMAIL": "sam@example.com",
            "GIT_COMMITTER_NAME": "Sam",
            "GIT_COMMITTER_EMAIL": "sam@example.com",
            # Else a commit leaves git tidying up in the background, which touches the folder
            # after a test has noted when it was last changed.
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "maintenance.auto",
            "GIT_CONFIG_VALUE_0": "false",
        },
    )


def write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    root = tmp_path / "shop"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    write(
        root,
        {
            ".gitignore": "ignored.py\nbuild/\n",
            "src/AuthProvider.tsx": "export function AuthProvider() { useSessionHook() }",
            "src/order_total.py": "def parse_order_total(cart_items): ...",
            "package.json": json.dumps({"dependencies": {"react-query": "1", "@acme/ui": "2"}}),
            "ignored.py": "def ignored_function_name(): ...",
            "untracked.py": "def untracked_function_name(): ...",
            ".env": "SHOP_ENV_NAME=1",
            ".env.example": "SHOP_EXAMPLE_NAME=1",
            "config/secrets.py": "def secret_function_name(): ...",
            "deploy/server.pem": "pem_file_name",
        },
    )
    git(root, "add", "-A", "--", ":!untracked.py")
    git(root, "add", "-f", ".env")
    git(root, "commit", "-qm", "Start")
    git(root, "branch", "fix/checkout-redirect")
    return root


def texts(root: Path) -> set[str]:
    return {name.text for name in read_project(root, code=True)}


def test_files_folders_identifiers_branches_and_packages(shop: Path) -> None:
    found = {(name.kind, name.text) for name in read_project(shop, code=True)}
    assert {
        ("file", "AuthProvider.tsx"),
        ("folder", "src"),
        ("identifier", "useSessionHook"),
        ("identifier", "parse_order_total"),
        ("identifier", "cart_items"),
        ("branch", "fix/checkout-redirect"),
        ("package", "react-query"),
        ("package", "@acme/ui"),
    } <= found


def test_ignored_untracked_and_secret_files_are_not_read(shop: Path) -> None:
    found = texts(shop)
    for name in (
        "ignored_function_name",
        "untracked_function_name",
        "SHOP_ENV_NAME",
        "SHOP_EXAMPLE_NAME",
        "secret_function_name",
        ".env",
        "secrets.py",
        "server.pem",
    ):
        assert name not in found


def test_a_file_tracked_and_ignored_since_is_not_read(shop: Path) -> None:
    write(shop, {".gitignore": "order_total.py\n"})
    assert "parse_order_total" not in texts(shop)


def test_links_are_not_followed_out_of_the_project(shop: Path, tmp_path: Path) -> None:
    write(tmp_path, {"outside/private_notes.py": "def outside_function_name(): ..."})
    (shop / "link.py").symlink_to(tmp_path / "outside/private_notes.py")
    git(shop, "add", "link.py")
    # A folder that git tracks, exchanged for a link since.
    write(shop, {"lib/private_notes.py": "def inside_function_name(): ..."})
    git(shop, "add", "lib")
    assert "inside_function_name" in texts(shop)
    shutil.rmtree(shop / "lib")
    (shop / "lib").symlink_to(tmp_path / "outside")
    found = texts(shop)
    assert "outside_function_name" not in found
    assert "link.py" not in found


def test_nothing_the_repository_configures_is_run(shop: Path, tmp_path: Path) -> None:
    ran = tmp_path / "ran"
    program = tmp_path / "monitor.sh"
    program.write_text(f"#!/bin/sh\ntouch '{ran}'\n")
    program.chmod(0o755)
    git(shop, "config", "core.fsmonitor", str(program))
    before = {path: path.stat().st_mtime_ns for path in (shop / ".git").iterdir()}
    assert "AuthProvider.tsx" in texts(shop)
    assert not ran.exists()
    assert {path: path.stat().st_mtime_ns for path in (shop / ".git").iterdir()} == before


def test_a_named_pipe_does_not_hang_it(shop: Path) -> None:
    (shop / "src/order_total.py").unlink()
    os.mkfifo(shop / "src/order_total.py")
    assert "parse_order_total" not in texts(shop)


def test_keys_and_hashes_are_not_names() -> None:
    source = """
    api_key = "sk_live_abcDEF123_ghiJKL456"
    token = 'ghp_aBcDeFgHiJkLmNoPqRsT'
    checksum = "dGhpc0lzQUtleQxYz9wQ"
    def loadOrderTable(row_count): ...
    """
    found = identifiers_in(source)
    assert {"loadOrderTable", "row_count"} <= found
    assert not {name for name in found if "live" in name or name.startswith(("ghp", "dGhp"))}
    assert identifiers_in("-----BEGIN PRIVATE KEY-----\nfoo_bar_baz") == set()


def test_the_folder_a_directory_belongs_to(shop: Path, tmp_path: Path) -> None:
    assert git_root(shop / "src") == shop.resolve()
    assert git_root(tmp_path) is None
    assert git_root(tmp_path / "nowhere") is None


class TestKept:
    def test_names_only_in_a_private_file(self, shop: Path, tmp_path: Path) -> None:
        names = ProjectNames(tmp_path / "state/projects")
        assert "useSessionHook" in names.get(shop / "src", code=True).texts
        (kept,) = (tmp_path / "state/projects").iterdir()
        assert stat.S_IMODE(kept.stat().st_mode) == 0o600
        assert stat.S_IMODE(kept.parent.stat().st_mode) == 0o700
        assert "export function" not in kept.read_text()

    def test_from_disk_without_git(self, shop: Path, tmp_path: Path, monkeypatch) -> None:
        folder = tmp_path / "projects"
        ProjectNames(folder).get(shop, code=True)
        monkeypatch.setattr(
            project_names, "read_project", lambda *_, **__: pytest.fail("read again")
        )
        monkeypatch.setattr(ProjectNames, "_read_later", lambda *_: None)
        assert "useSessionHook" in ProjectNames(folder).get(shop, code=True).texts

    def test_the_names_inside_files_only_where_that_was_allowed(
        self, shop: Path, tmp_path: Path, monkeypatch
    ) -> None:
        folder = tmp_path / "projects"
        opened = []
        whole = project_names._open_inside
        monkeypatch.setattr(
            project_names,
            "_open_inside",
            lambda root, path, inside: opened.append(path) or whole(root, path, inside),
        )
        names = ProjectNames(folder).get(shop).texts
        assert {"AuthProvider.tsx", "order_total.py", "react-query"} <= names
        assert "useSessionHook" not in names
        assert opened == ["package.json"]
        # Allowed, and then not any more: what was read is not used again.
        assert "useSessionHook" in ProjectNames(folder).get(shop, code=True).texts
        assert "useSessionHook" not in ProjectNames(folder).get(shop).texts
        assert "useSessionHook" not in "".join(kept.read_text() for kept in folder.iterdir())

    def test_only_what_is_still_allowed_is_kept(self, shop: Path, tmp_path: Path) -> None:
        names = ProjectNames(tmp_path / "projects")
        names.get(shop)
        names.keep(lambda root, code: root == shop.resolve() and not code)
        assert names.count() == 1 and names._projects
        names.keep(lambda root, code: code)
        assert names.count() == 0
        assert not names._projects

    def test_new_names_are_found_when_it_is_read_again(self, shop: Path, tmp_path: Path) -> None:
        names = ProjectNames(tmp_path / "projects")
        names.get(shop, code=True)
        write(shop, {"src/order_total.py": "def parse_order_total(): shipping_cost_table"})
        assert "shipping_cost_table" in names.read(shop.resolve(), code=True).texts

    def test_cleared(self, shop: Path, tmp_path: Path) -> None:
        names = ProjectNames(tmp_path / "projects")
        names.get(shop, code=True)
        assert names.clear() == 1
        assert list((tmp_path / "projects").iterdir()) == []

    def test_a_damaged_file_is_read_afresh(self, shop: Path, tmp_path: Path) -> None:
        names = ProjectNames(tmp_path / "projects")
        names.get(shop, code=True)
        for kept in (tmp_path / "projects").iterdir():
            kept.write_text("{broken")
        assert "useSessionHook" in ProjectNames(tmp_path / "projects").get(shop, code=True).texts

    def test_nothing_outside_a_project(self, tmp_path: Path, monkeypatch) -> None:
        names = ProjectNames(tmp_path / "projects")
        assert names.get(None) is None
        assert names.get(tmp_path) is None
        home = tmp_path / "home"
        (home / ".git").mkdir(parents=True)
        monkeypatch.setenv("HOME", str(home))
        assert names.get(home) is None
        assert not (tmp_path / "projects").exists()

    def test_without_git(self, shop: Path, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.setattr(project_names, "_git_program", lambda: None)
        assert ProjectNames(tmp_path / "projects").get(shop) is None
