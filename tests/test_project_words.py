"""Which folders may be read for names: asked once, and nothing read before the answer."""

import json
import stat
import subprocess
import time
from pathlib import Path

import pytest
from test_service import service

from talkies import project_folder, project_words
from talkies.config import Config, load_config
from talkies.project_names import ProjectNames, _git_program
from talkies.project_words import (
    ProjectWords,
    folder_to_offer,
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
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    return home


class Words(ProjectWords):
    """With the rules a test sets, and how often the user was asked."""

    def __init__(self, home: Path, **rules: str) -> None:
        self.settings = Config(project_folders=dict(rules))
        self.times = 0
        super().__init__(
            lambda: self.settings,
            self.ask,
            ProjectNames(home / "state/projects"),
            home / "state/project-folders.json",
        )

    def ask(self) -> None:
        self.times += 1

    @property
    def rules(self) -> dict[str, str]:
        return self.settings.project_folders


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
        assert words.status()["offers"] == [] and words.times == 0

    @pytest.mark.parametrize("where", ["Documents/work", "Desktop", "Downloads/x"])
    def test_a_folder_that_holds_more_than_projects_is_added_by_hand(self, home, where) -> None:
        words = Words(home)
        shop = repository(home / where / "shop")
        assert words.find(shop) is None
        assert words.status()["offers"] == [] and words.times == 0
        words.answer(f"~/{where}", "names")
        assert "AuthProvider.tsx" in words.find(shop).texts

    def test_a_folder_that_is_not_there_is_not_added(self, home: Path) -> None:
        words = Words(home, **{"~/Gone": "names"})
        with pytest.raises(ValueError, match="There is no folder ~/Developer"):
            words.answer("~/Developer", "names")
        words.answer("~/Gone", None)  # and one that has gone can be removed
        assert words.rules == {}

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
        assert words.status()["projects"] == 1
        words.clear()
        assert words.status()["projects"] == 0
        assert words.status()["folders"] == [{"folder": "~/Dev", "rule": "names"}]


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
        # Taken back, its names go too, wherever the worktree is.
        words.find(shop)
        words.answer("~/Dev", "never")
        assert words.find(tree) is None
        assert words.status()["projects"] == 0

    def test_the_names_inside_code_go_when_only_that_is_taken_back(self, home: Path) -> None:
        shop = repository(home / "Dev/shop")
        words = Words(home, **{"~/Dev": "code"})
        words.find(shop)
        words.answer("~/Dev", "names")
        assert "useSessionHook" not in words.find(shop).texts
        kept = "".join(path.read_text() for path in (home / "state/projects").iterdir())
        assert "useSessionHook" not in kept

    @pytest.mark.parametrize("folder", ["Dev", "", "~", "/", "~/Dev/..", "~/a\nb"])
    def test_what_cannot_be_allowed(self, home: Path, folder: str) -> None:
        with pytest.raises(ValueError):
            Words(home).answer(folder, "names")

    def test_an_answer_replaces_the_one_before(self, home: Path) -> None:
        words = Words(home, **{str(home / "Dev"): "names", "~/Else": "never"})
        words.answer("~/Dev/", "never")
        assert words.rules == {"~/Dev": "never", "~/Else": "never"}
        assert load_config().project_folders == words.rules  # and it is kept
        words.answer("~/Dev", None)
        assert words.rules == {"~/Else": "never"}
        with pytest.raises(ValueError):
            words.answer("~/Dev", "everything")


def test_the_folder_asked_about(home: Path) -> None:
    for project, asked in (
        ("Dev/2026/shop", "~/Dev"),
        ("shop", "~/shop"),
    ):
        assert shown(folder_to_offer(home / project)) == asked
    assert shown(folder_to_offer(Path("/srv/shop"))) == "/srv/shop"


def test_a_damaged_list_of_offers_is_started_again(home: Path) -> None:
    words = Words(home)
    for broken in ("{", "[]", json.dumps({"~/Dev": 3})):
        (home / "state").mkdir(exist_ok=True)
        (home / "state/project-folders.json").write_text(broken)
        words.status()
    words.find(repository(home / "Dev/shop"))
    assert words.status()["offers"]


def test_words_to_leave_as_said_are_kept_and_can_be_taken_back(home: Path) -> None:
    words = Words(home)
    kept = words.command({"do": "leave", "heard": "Cart  service", "written": "CartService"})
    assert kept["off"] == [{"heard": "Cart service", "written": "CartService"}]
    assert load_config().project_words_off == {"Cart service": "CartService"}
    assert words.command({"do": "leave", "heard": "cart service"})["off"] == []
    assert load_config().project_words_off == {}
    for request in ({"do": "leave", "heard": " "}, {"do": "something"}):
        with pytest.raises(ValueError):
            words.command(request)


def test_a_dictation_is_spelled_as_the_project_and_the_change_kept(home, monkeypatch) -> None:
    """Through the service: found as the dictation starts, written, and recorded in History."""

    instance = service(home, monkeypatch)
    shop = repository(home / "Dev/shop", "src/AuthProvider.tsx")
    monkeypatch.setattr(project_folder, "working_directory", lambda *_: shop / "src")
    monkeypatch.setattr(project_folder, "window_title", lambda *_: "")
    said = "open auth provider dot tsx, thanks"
    monkeypatch.setattr(instance.transcriber, "transcribe", lambda _: (said, {}))
    instance.config.behavior.spoken_code = True

    def dictate() -> tuple[str, dict]:
        instance.handle({"command": "start", "mode": "dictation"})
        if instance.active.project is not None:
            instance.active.project.result(timeout=20)
        done = instance.handle({"command": "stop"})
        row = instance.store.get(done["transcript_id"])
        return done["text"], json.loads(row["metadata_json"])

    text, metadata = dictate()
    assert text == "open auth provider.tsx, thanks"  # not allowed yet
    assert "project_words" not in metadata
    asked = instance.handle({"command": "project_names"})
    assert asked["offers"][0]["folder"] == "~/Dev"

    instance.handle(
        {"command": "project_names", "do": "folder", "folder": "~/Dev", "rule": "names"}
    )
    text, metadata = dictate()
    assert text == "open AuthProvider.tsx, thanks"
    assert metadata["project_words"] == [["auth provider.tsx", "AuthProvider.tsx"]]

    instance.handle(
        {
            "command": "project_names",
            "do": "leave",
            "heard": "auth provider.tsx",
            "written": "AuthProvider.tsx",
        }
    )
    assert dictate()[0] == "open auth provider.tsx, thanks"


def test_transcribed_again_it_keeps_the_names_without_a_look_at_the_project(
    home, monkeypatch
) -> None:
    instance = service(home, monkeypatch)
    shop = repository(home / "Dev/shop", "src/AuthProvider.tsx", "src/cart_totals.py")
    monkeypatch.setattr(project_folder, "working_directory", lambda *_: shop / "src")
    monkeypatch.setattr(project_folder, "window_title", lambda *_: "")
    said = "open auth provider dot tsx and cart totals dot py"
    monkeypatch.setattr(instance.transcriber, "transcribe", lambda _: (said, {}))
    instance.config.behavior.spoken_code = True
    names = {"command": "project_names"}
    instance.handle({**names, "do": "folder", "folder": "~/Dev", "rule": "names"})
    instance.handle({"command": "start", "mode": "dictation"})
    instance.active.project.result(timeout=20)
    done = instance.handle({"command": "stop"})
    assert done["text"] == "open AuthProvider.tsx and cart_totals.py"

    monkeypatch.setattr(instance.project_words, "find", lambda *_: pytest.fail("looked"))
    monkeypatch.setattr(instance.project_words.names, "get", lambda *_, **__: pytest.fail("read"))

    def again(said: str) -> tuple[str, list]:
        monkeypatch.setattr(instance.transcriber, "transcribe", lambda _: (said, {}))
        request = {"command": "retry_transcript", "transcript_id": done["transcript_id"]}
        assert instance.handle(request)["ok"]
        row = instance.store.get(done["transcript_id"])
        return row["text"], json.loads(row["metadata_json"])["project_words"]

    noted = [["auth provider.tsx", "AuthProvider.tsx"], ["cart totals.py", "cart_totals.py"]]
    better = f"please {said}"
    assert again(better) == ("please open AuthProvider.tsx and cart_totals.py", noted)
    # One of them misheard this time: the note stays, so that the next time has it again.
    worse = better.replace("cart", "card")
    assert again(worse) == ("please open AuthProvider.tsx and card totals.py", noted)
    assert again(better) == ("please open AuthProvider.tsx and cart_totals.py", noted)

    heard, written = noted[1]
    instance.handle({**names, "do": "leave", "heard": heard, "written": written})
    assert again(better) == ("please open AuthProvider.tsx and cart totals.py", noted)
    instance.handle({**names, "do": "leave", "heard": heard, "written": None})
    assert again(better) == ("please open AuthProvider.tsx and cart_totals.py", noted)

    instance.handle({**names, "do": "folder", "folder": "~/Dev", "rule": "never"})
    assert again(better) == ("please open auth provider.tsx and cart totals.py", noted)
