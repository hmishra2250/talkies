"""Which folders may be read for names: asked once, and nothing read before the answer."""

import json
import stat
import subprocess
import time
from pathlib import Path

import pytest

from talkies import project_words
from talkies.project_names import ProjectNames, _git_program
from talkies.project_words import (
    ProjectWords,
    folder_to_offer,
    left_as_said,
    project_of,
    rule_for,
    shown,
)


def repository(root: Path, *files: str) -> Path:
    for file in files or ("AuthProvider.tsx",):
        (root / file).parent.mkdir(parents=True, exist_ok=True)
        (root / file).write_text("useSessionHook()")
    for arguments in (("init", "-q"), ("add", "-A")):
        subprocess.run([_git_program(), "-C", str(root), *arguments], check=True)
    return root


@pytest.fixture
def home(tmp_path: Path, monkeypatch) -> Path:
    home = (tmp_path / "home").resolve()
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


class Words(ProjectWords):
    """With the rules a test sets, and how often the user was asked."""

    def __init__(self, home: Path, **rules: str) -> None:
        self.rules: dict[str, str] = dict(rules)
        self.times = 0
        super().__init__(
            lambda: self.rules,
            self.ask,
            ProjectNames(home / "state/projects"),
            home / "state/project-folders.json",
        )

    def ask(self) -> None:
        self.times += 1

    def answer(self, folder: str, rule: str | None) -> None:
        self.rules = self.answered(folder, rule)
        self.after_answer(folder)


class TestAsking:
    def test_nothing_is_read_until_the_folder_is_allowed(self, home: Path, monkeypatch) -> None:
        shop = repository(home / "Dev/2026/shop", "src/AuthProvider.tsx")
        words = Words(home)
        monkeypatch.setattr(ProjectNames, "get", lambda *_, **__: pytest.fail("read"))
        assert words.find(shop / "src") is None
        assert words.status()["offers"] == [
            {"folder": "~/Dev", "project": "~/Dev/2026/shop", "name": "shop"}
        ]
        assert words.status()["projects"] == 0

    def test_a_folder_is_asked_about_once(self, home: Path) -> None:
        words = Words(home)
        words.find(repository(home / "Dev/shop"))
        words.find(repository(home / "Dev/till"))
        assert words.times == 1
        again = Words(home)  # Talkies restarted
        again.find(home / "Dev/shop")
        assert again.times == 0
        assert again.status()["offers"][0]["folder"] == "~/Dev"  # and it can still be answered
        assert stat.S_IMODE((home / "state/project-folders.json").stat().st_mode) == 0o600

    def test_allowed(self, home: Path) -> None:
        words = Words(home)
        shop = repository(home / "Dev/shop")
        words.find(shop)
        words.answer("~/Dev", "names")
        assert words.rules == {"~/Dev": "names"}
        assert words.status()["offers"] == []
        project = words.find(shop)
        assert "AuthProvider.tsx" in project.texts
        assert "useSessionHook" not in project.texts  # a second thing to allow
        words.answer("~/Dev", "code")
        assert "useSessionHook" in words.find(shop).texts

    def test_refused(self, home: Path) -> None:
        words = Words(home)
        shop = repository(home / "Dev/shop")
        words.find(shop)
        words.answer("~/Dev", "never")
        assert words.find(shop) is None
        assert words.status()["offers"] == []
        assert words.status()["folders"] == [{"folder": "~/Dev", "rule": "never"}]
        assert words.times == 1

    def test_taken_back_deletes_what_was_read(self, home: Path) -> None:
        words = Words(home, **{"~/Dev": "names"})
        shop = repository(home / "Dev/shop")
        assert words.find(shop)
        assert words.status()["projects"] == 1
        words.answer("~/Dev", "never")
        assert words.status()["projects"] == 0
        assert words.find(shop) is None

    def test_a_folder_macos_guards_is_not_looked_into(self, home: Path, monkeypatch) -> None:
        monkeypatch.setattr(project_words, "asks_first", lambda _: True)
        monkeypatch.setattr(project_words, "git_root", lambda _: pytest.fail("looked"))
        words = Words(home)
        assert words.find(home / "Documents/work/shop/src") is None
        assert words.status()["offers"][0]["folder"] == "~/Documents/work"

    def test_allowing_reads_the_project_at_once(self, home: Path) -> None:
        words = Words(home)
        words.find(repository(home / "Dev/shop"))
        words.answer("~/Dev", "names")
        until = time.monotonic() + 10
        while not words.names.count() and time.monotonic() < until:
            time.sleep(0.02)
        assert words.names.count() == 1

    def test_clearing_keeps_the_answers(self, home: Path) -> None:
        words = Words(home, **{"~/Dev": "names"})
        words.find(repository(home / "Dev/shop"))
        assert words.clear() == 1
        assert words.status() == {
            "offers": [],
            "folders": [{"folder": "~/Dev", "rule": "names"}],
            "projects": 0,
        }


class TestRules:
    def test_the_deepest_folder_decides(self, home: Path) -> None:
        folders = {"~/Dev": "names", "~/Dev/client": "never", str(home / "Dev/own"): "code"}
        assert rule_for(home / "Dev/shop", folders) == "names"
        assert rule_for(home / "Dev/client/till", folders) == "never"
        assert rule_for(home / "Dev/own/app/src", folders) == "code"
        assert rule_for(home / "Developer", folders) is None
        assert rule_for(home / "Dev/x", {"~/Dev": "yes", "Dev": "names"}) is None  # no rules

    def test_a_folder_that_is_a_link(self, home: Path) -> None:
        shop = repository(home / "disk/shop")
        (home / "Dev").symlink_to(home / "disk")
        assert rule_for(shop, {"~/Dev": "names"}) == "names"

    def test_a_folder_in_a_repository_does_not_open_the_rest_of_it(self, home: Path) -> None:
        shop = repository(home / "Dev/shop", "web/Page.tsx", "billing/Ledger.py")
        words = Words(home, **{"~/Dev/shop/web": "names"})
        assert words.find(shop / "web") is None

    def test_a_worktree_is_its_repository(self, home: Path, tmp_path: Path) -> None:
        shop = repository(home / "Dev/shop")
        who = ("-c", "user.name=Sam", "-c", "user.email=sam@example.com")
        subprocess.run([_git_program(), "-C", str(shop), *who, "commit", "-qm", "x"], check=True)
        tree = (tmp_path / "elsewhere").resolve()
        subprocess.run(
            [_git_program(), "-C", str(shop), "worktree", "add", "-q", str(tree)], check=True
        )
        assert project_of(tree) == shop
        words = Words(home)
        assert words.find(tree) is None
        assert words.status()["offers"][0]["folder"] == "~/Dev"
        words.answer("~/Dev", "names")
        assert "AuthProvider.tsx" in words.find(tree).texts

    @pytest.mark.parametrize("folder", ["Dev", "", "~", "/", "~/Dev/..", "~/a\nb"])
    def test_what_cannot_be_allowed(self, home: Path, folder: str) -> None:
        with pytest.raises(ValueError):
            Words(home).answered(folder, "names")

    def test_an_answer_replaces_the_one_before(self, home: Path) -> None:
        words = Words(home, **{str(home / "Dev"): "names", "~/Else": "never"})
        assert words.answered("~/Dev/", "never") == {"~/Dev": "never", "~/Else": "never"}
        assert words.answered("~/Dev", None) == {"~/Else": "never"}
        with pytest.raises(ValueError):
            words.answered("~/Dev", "everything")


def test_the_folder_asked_about(home: Path) -> None:
    for project, asked in (
        ("Dev/2026/shop", "~/Dev"),
        ("shop", "~/shop"),
        ("Documents/work/shop", "~/Documents/work"),
        ("Documents/shop", "~/Documents/shop"),
    ):
        assert shown(folder_to_offer(home / project)) == asked
    assert shown(folder_to_offer(Path("/srv/shop"))) == "/srv/shop"


def test_words_left_as_said() -> None:
    off = {"Cart  service": "CartService"}
    assert left_as_said("cart service", off)
    assert not left_as_said("the cart service", off)


def test_a_damaged_list_of_offers_is_started_again(home: Path) -> None:
    words = Words(home)
    for broken in ("{", "[]", json.dumps({"~/Dev": 3})):
        (home / "state").mkdir(exist_ok=True)
        (home / "state/project-folders.json").write_text(broken)
        words.status()
    words.find(repository(home / "Dev/shop"))
    assert words.status()["offers"]
