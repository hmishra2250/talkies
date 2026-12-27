import io
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from talkies import cli

URL = "http://127.0.0.1:8765/"


@pytest.fixture
def linux(monkeypatch) -> None:
    monkeypatch.setattr(cli, "IS_MACOS", False)


def _fake_which(available: set[str]):
    return lambda name: f"/usr/bin/{name}" if name in available else None


@pytest.mark.usefixtures("linux")
def test_open_dashboard_uses_chromium_app_window(monkeypatch) -> None:
    launched: list[list[str]] = []
    monkeypatch.setattr(cli, "_default_browser", lambda: "chromium_chromium.desktop")
    monkeypatch.setattr(cli.shutil, "which", _fake_which({"chromium", "xdg-open"}))
    monkeypatch.setattr(cli, "_launch", lambda command: launched.append(command) or True)

    assert cli.open_dashboard(URL)
    assert launched == [["/usr/bin/chromium", f"--app={URL}"]]


@pytest.mark.usefixtures("linux")
def test_open_dashboard_falls_back_to_xdg_open(monkeypatch) -> None:
    ran: list[list[str]] = []

    class Result:
        returncode = 0

    monkeypatch.setattr(cli, "_default_browser", lambda: "firefox.desktop")
    monkeypatch.setattr(cli.shutil, "which", _fake_which({"xdg-open"}))
    monkeypatch.setattr(cli.subprocess, "run", lambda command, **_: ran.append(command) or Result())

    assert cli.open_dashboard(URL)
    assert ran == [["xdg-open", URL]]


@pytest.mark.usefixtures("linux")
def test_open_dashboard_reports_failure(monkeypatch) -> None:
    monkeypatch.setattr(cli, "_default_browser", lambda: "")
    monkeypatch.setattr(cli.shutil, "which", _fake_which(set()))
    monkeypatch.setattr(cli.webbrowser, "open", lambda _url: False)

    assert not cli.open_dashboard(URL)


# --- a packaged install's first run (the .deb) ----------------------------------------------------


def _first_run_fakes(monkeypatch, needed):
    from talkies import cli

    calls: list[object] = []
    monkeypatch.setattr(cli, "IS_MACOS", False)
    monkeypatch.setattr(cli, "user_setup_needed", lambda: needed)
    monkeypatch.setattr(cli, "busy", lambda: False)  # never the Talkies that runs here
    monkeypatch.setattr(cli, "mark_user_setup", lambda: calls.append("marked"))
    monkeypatch.setattr(cli, "talkies_command", lambda: ["/usr/bin/talkies"])
    monkeypatch.setattr(cli, "setup", lambda **kw: calls.append(("setup", kw)) or 0)
    monkeypatch.setattr(cli, "install_tray", lambda: calls.append("tray"))
    monkeypatch.setattr(cli, "_launch", lambda command: calls.append(command) or True)
    monkeypatch.setattr(
        cli.subprocess, "run", lambda command, **_: calls.append(command) or SimpleNamespace()
    )
    return cli, calls


def test_first_run_is_nothing_outside_a_package(monkeypatch) -> None:
    cli, calls = _first_run_fakes(monkeypatch, None)
    assert cli._first_run("dashboard") is None and calls == []


def test_first_run_in_a_terminal_sets_up_there_then_goes_on(monkeypatch) -> None:
    cli, calls = _first_run_fakes(monkeypatch, "first")
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: True, raising=False)
    assert cli._first_run("dashboard") is None  # then the dashboard opens
    assert calls == [("setup", {})]
    assert cli._first_run(None) == 0  # a bare `talkies` would start dictating


def test_first_run_from_the_app_grid_goes_to_the_window_for_the_download(monkeypatch) -> None:
    cli, calls = _first_run_fakes(monkeypatch, "first")
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False, raising=False)
    monkeypatch.setattr(cli.shutil, "which", lambda name: f"/usr/bin/{name}")
    # The service and shortcuts, without the models; then the dashboard opens the window,
    # whose Home downloads the speech model. No terminal.
    assert cli._first_run("dashboard") is None
    assert calls == [("setup", {"models": False})]


def test_first_run_from_the_app_grid_opens_a_terminal_when_setup_fails(monkeypatch) -> None:
    cli, calls = _first_run_fakes(monkeypatch, "first")
    monkeypatch.setattr(cli, "setup", lambda **kw: calls.append(("setup", kw)) or 1)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False, raising=False)
    monkeypatch.setattr(cli.shutil, "which", lambda name: f"/usr/bin/{name}")
    assert cli._first_run("dashboard") == 0
    assert calls == [
        ("setup", {"models": False}),
        ["/usr/bin/gnome-terminal", "--", "/usr/bin/talkies", "setup", "--open"],
    ]


def test_a_command_that_setup_kept_from_running_is_never_said_to_have_worked(
    monkeypatch, capsys
) -> None:
    cli, calls = _first_run_fakes(monkeypatch, "first")
    failed = lambda **kw: print("Setting up Talkies for you.") or 1  # noqa: E731
    monkeypatch.setattr(cli, "setup", failed)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False, raising=False)
    monkeypatch.setattr(cli.shutil, "which", lambda name: f"/usr/bin/{name}")
    assert cli._first_run("history") == 1
    said = capsys.readouterr()
    # What reads the command's answer gets no setup in it.
    assert said.out == ""
    assert "Setting up Talkies" in said.err and "`talkies history` wasn’t run" in said.err
    # A shortcut's dictation and the window: setup goes on where it can be seen, then opens it.
    assert cli._first_run(None) == cli._first_run("dashboard") == 0


def test_first_run_skips_the_service_setup_and_mcp(monkeypatch) -> None:
    cli, calls = _first_run_fakes(monkeypatch, "first")
    for command in ("daemon", "setup", "install", "mcp", "download-model", "doctor", "tray"):
        assert cli._first_run(command) is None
    for command in ("update", "uninstall"):
        assert cli._first_run(command) is None  # neither starts what the user is leaving
    assert cli._first_run("transcribe") is None  # files in, text out: it needs no service
    assert calls == []


def test_the_app_from_the_disk_image_is_found_where_it_runs(monkeypatch, tmp_path, capsys) -> None:
    from talkies import cli

    app = tmp_path / "Applications/Talkies.app"
    (app / "Contents/MacOS").mkdir(parents=True)
    monkeypatch.setattr(cli, "IS_MACOS", True)
    monkeypatch.setattr(cli, "default_app_path", lambda: tmp_path / "nothing/Talkies.app")
    monkeypatch.setattr(cli, "running_bundle", lambda: None)
    assert cli._app_bundle() is None
    monkeypatch.setattr(cli, "running_bundle", lambda: app)
    assert cli._app_bundle() == app
    # And `talkies install` from inside it builds no second app around its Python.
    monkeypatch.setattr(cli, "install", lambda _hotkey: pytest.fail("built another app"))
    assert cli.main(["install"]) == 2
    assert str(app) in capsys.readouterr().err


def test_after_an_upgrade_the_service_restarts_on_the_new_version(monkeypatch) -> None:
    cli, calls = _first_run_fakes(monkeypatch, "upgraded")
    assert cli._first_run("dashboard") is None
    # The top-bar icon too: set up for those who set up a package from before it, and restarted.
    assert calls == [
        ["systemctl", "--user", "try-restart", "talkies.service"],
        "tray",
        "marked",
    ]


def test_talkies_tray_starts_the_top_bar_icon(monkeypatch, capsys) -> None:
    from talkies import cli, linux_tray

    launched: list[list[str]] = []
    monkeypatch.setattr(cli, "IS_MACOS", False)
    monkeypatch.setattr(cli, "talkies_command", lambda: ["/usr/bin/talkies"])
    monkeypatch.setattr(linux_tray, "launch", lambda talkies: launched.append(talkies) or 0)
    assert cli.main(["tray"]) == 0
    assert launched == [["/usr/bin/talkies"]]
    monkeypatch.setattr(cli, "IS_MACOS", True)
    assert cli.main(["tray"]) == 2  # the Mac has Talkies.app's menu bar icon
    assert "Talkies.app" in capsys.readouterr().err


def test_talkies_dashboard_opens_the_window_on_a_page(monkeypatch) -> None:
    from talkies import cli

    shown: list[tuple[str, str | None]] = []
    monkeypatch.setattr(cli, "IS_MACOS", False)
    monkeypatch.setattr(cli, "_first_run", lambda command: None)
    monkeypatch.setattr(
        cli, "send_request", lambda *a, **k: {"ok": True, "dashboard_url": "http://127.0.0.1:8765/"}
    )
    monkeypatch.setattr(
        cli.gnome_window, "show", lambda url, page=None, log=None: shown.append((url, page)) or True
    )
    assert cli.main(["dashboard", "--page", "shortcuts"]) == 0
    assert shown == [("http://127.0.0.1:8765/", "shortcuts")]


def test_talkies_dashboard_live_panel_opens_the_panel_or_the_meeting_page(monkeypatch) -> None:
    from talkies import cli

    shown: list[tuple[str | None, str | None]] = []
    able = [True]
    monkeypatch.setattr(cli, "IS_MACOS", False)
    monkeypatch.setattr(cli, "_first_run", lambda command: None)
    monkeypatch.setattr(
        cli, "send_request", lambda *a, **k: {"ok": True, "dashboard_url": "http://127.0.0.1:8765/"}
    )

    def show(url, page=None, log=None, live_panel=None):
        shown.append((page, live_panel))
        return able[0] or live_panel is None

    monkeypatch.setattr(cli.gnome_window, "show", show)
    assert cli.main(["dashboard", "--live-panel"]) == 0
    assert cli.main(["dashboard", "--live-panel", "show"]) == 0
    assert shown == [(None, "toggle"), (None, "show")]
    # No GTK 4 window here: the Meeting page, which has the same transcript and chat.
    able[0] = False
    assert cli.main(["dashboard", "--live-panel"]) == 0
    assert shown[-2:] == [(None, "toggle"), ("meetings", None)]


def test_talkies_dashboard_live_panel_asks_the_menu_bar_app_on_a_mac(monkeypatch) -> None:
    from talkies import cli

    sent: list[dict] = []
    monkeypatch.setattr(cli, "IS_MACOS", True)
    monkeypatch.setattr(cli, "_first_run", lambda command: None)
    monkeypatch.setattr(
        cli, "send_request", lambda request, **k: sent.append(request) or {"ok": True}
    )
    monkeypatch.setattr(cli, "print_response", lambda response: 0)
    assert cli.main(["dashboard", "--live-panel"]) == 0
    assert sent == [{"command": "live_panel"}]


def test_a_helper_models_failed_download_is_not_the_speech_models(monkeypatch, tmp_path, capsys):
    """The installers said there was no speech model, while dictation worked."""

    from talkies import cli, diarize, parakeet, speech_model, transcriber
    from talkies.config import Config

    gone = "small.en"

    def fetch(name, **_):
        if name == gone:
            raise OSError("no network")
        return tmp_path / name

    monkeypatch.setattr(transcriber, "nvidia_gpu", lambda _config: False)
    monkeypatch.setattr(parakeet, "runtime_installed", lambda: True)
    monkeypatch.setattr(diarize, "runtime_installed", lambda: False)
    monkeypatch.setattr(speech_model, "local_path", lambda name: None)
    monkeypatch.setattr(speech_model, "fetch", fetch)
    monkeypatch.setattr(cli, "load_config", lambda: Config())
    assert cli.main(["download-model", "auto"]) == 0
    said = capsys.readouterr().err
    assert "no network" in said and "talkies download-model small.en" in said
    gone = "parakeet-tdt-0.6b-v3"
    assert cli.main(["download-model", "auto"]) == 1
    assert "Dictation works" not in capsys.readouterr().err


def test_install_without_a_login_of_ones_own_says_so(monkeypatch, capsys) -> None:
    """Through su or sudo -u, systemd has no session for them: it was a traceback."""

    said = "Failed to connect to bus: No medium found"

    def install(_hotkey):
        raise subprocess.CalledProcessError(1, ["systemctl", "--user", "daemon-reload"], "", said)

    monkeypatch.setattr(cli, "IS_MACOS", False)
    monkeypatch.setattr(cli, "install", install)
    assert cli.main(["install"]) == 1
    told = capsys.readouterr().err
    assert "systemctl --user daemon-reload failed: Failed to connect to bus" in told
    assert "without su or sudo" in told
    said = "Unit talkies.service not found."
    assert cli.main(["install"]) == 1
    told = capsys.readouterr().err
    assert "not found" in told and "without su or sudo" not in told


def test_download_model_auto_fetches_the_default_and_its_stand_in(monkeypatch, tmp_path) -> None:
    from talkies import cli, diarize, parakeet, speech_model, transcriber
    from talkies.config import Config, TranscriptionConfig

    fetched: list[str] = []
    # This download plan is the CPU default; NVIDIA model priority has separate coverage.
    monkeypatch.setattr(transcriber, "nvidia_gpu", lambda _config: False)
    monkeypatch.setattr(parakeet, "runtime_installed", lambda: True)
    monkeypatch.setattr(diarize, "runtime_installed", lambda: False)
    monkeypatch.setattr(speech_model, "local_path", lambda name: None)
    monkeypatch.setattr(
        speech_model, "fetch", lambda name, **_: fetched.append(name) or tmp_path / name
    )
    monkeypatch.setattr(cli, "load_config", lambda: Config())
    assert cli._download_model("auto") == 0
    assert fetched == ["parakeet-tdt-0.6b-v3", "small.en"]
    fetched.clear()
    german = Config(transcription=TranscriptionConfig(language="de"))
    monkeypatch.setattr(cli, "load_config", lambda: german)
    assert cli._download_model("auto") == 0
    assert fetched == ["parakeet-tdt-0.6b-v3", "small"]
    fetched.clear()
    monkeypatch.setattr(parakeet, "runtime_installed", lambda: False)  # Whisper only
    monkeypatch.setattr(cli, "load_config", lambda: Config())
    assert cli._download_model("auto") == 0
    assert fetched == ["small.en"]


def test_download_model_replaces_an_earlier_version_and_keeps_it_when_it_cannot(
    monkeypatch, tmp_path, capsys
) -> None:
    from talkies import cli, parakeet, speech_model

    model = "parakeet-tdt-0.6b-v3"
    pinned, before, *_older = parakeet.versions(f"istupakov/{model}-onnx")
    here = [tmp_path / before]
    fetched: list[str] = []

    def fetch(name, **_options):
        fetched.append(name)
        here[0] = tmp_path / pinned
        return here[0]

    def offline(name, **_options):
        raise OSError("no network")

    monkeypatch.setattr(parakeet, "use_mlx", lambda: False)
    monkeypatch.setattr(parakeet, "runtime_installed", lambda: True)
    monkeypatch.setattr(speech_model, "local_path", lambda name: here[0])
    monkeypatch.setattr(speech_model, "fetch", offline)
    assert cli._download_model(model) == 0
    said = capsys.readouterr()
    assert f"Ready: {tmp_path / before}" in said.out and "stays in use" in said.err
    monkeypatch.setattr(speech_model, "fetch", fetch)
    assert cli._download_model(model) == 0
    assert fetched == [model] and f"Ready: {tmp_path / pinned}" in capsys.readouterr().out
    assert cli._download_model(model) == 0  # the pinned one is here: nothing to download
    assert fetched == [model]


def test_setup_downloads_the_models_before_starting_the_service(monkeypatch, tmp_path) -> None:
    from talkies import cli

    order: list[str] = []
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(
        cli,
        "ensure_user_dirs",
        lambda: (tmp_path / "state/talkies").mkdir(parents=True, exist_ok=True),
    )
    monkeypatch.setattr(cli, "_download_model", lambda model: order.append(model) or 0)
    monkeypatch.setattr(
        cli, "install", lambda hotkey, **_: order.append(hotkey) or (tmp_path / "unit", "toggle")
    )
    monkeypatch.setattr(cli, "mark_user_setup", lambda **_: order.append("marked"))
    assert cli.setup() == 0
    assert order == ["auto", "<Control><Super>space", "marked"]
    order.clear()
    monkeypatch.setattr(cli, "_download_model", lambda model: 1)  # offline, say
    assert cli.setup() == 1
    assert "marked" not in order  # tried again next time
    order.clear()
    # From the app grid: no models here (the window downloads them), the service still set up.
    monkeypatch.setattr(cli, "_download_model", lambda model: order.append(model) or 1)
    assert cli.setup(models=False) == 0
    assert order == ["<Control><Super>space", "marked"]


def test_talkies_dashboard_gives_a_browser_the_key_in_the_fragment(monkeypatch, tmp_path) -> None:
    from talkies import config

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    assert cli.with_dashboard_key("http://127.0.0.1:8765/") == "http://127.0.0.1:8765/"
    config.write_dashboard_token("k" * 43)
    assert cli.with_dashboard_key("http://127.0.0.1:8765/#home") == (
        "http://127.0.0.1:8765/#t=" + "k" * 43
    )
    # macOS: webbrowser hands the address to osascript on its standard input, and the browser
    # gets it in an Apple event: on no command line.
    opened: list[str] = []
    monkeypatch.setattr(cli, "IS_MACOS", True)
    monkeypatch.setattr(cli.webbrowser, "open", lambda url: opened.append(url) or True)
    assert cli.open_dashboard("http://127.0.0.1:8765/")
    assert opened == ["http://127.0.0.1:8765/#t=" + "k" * 43]


def _launch_page(url: str) -> Path:
    from urllib.parse import unquote, urlsplit

    assert url.startswith("file://")
    return Path(unquote(urlsplit(url).path))


@pytest.mark.usefixtures("linux")
def test_a_browser_on_linux_gets_the_key_from_an_owner_only_page_not_its_command_line(
    monkeypatch, tmp_path
) -> None:
    # Another account can read a process's command line in /proc: the browser is given a
    # page in Talkies' own runtime folder that sends it on to the dashboard with the key.
    import stat

    from talkies import config

    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    monkeypatch.setattr(cli, "SNAPS", tmp_path / "snap")
    config.write_dashboard_token("k" * 43)
    launched: list[list[str]] = []
    monkeypatch.setattr(cli.gnome_window, "show", lambda url, page=None, log=None: False)
    monkeypatch.setattr(cli, "_default_browser", lambda: "chromium_chromium.desktop")
    monkeypatch.setattr(cli.shutil, "which", _fake_which({"chromium"}))
    monkeypatch.setattr(cli, "_launch", lambda command: launched.append(command) or True)
    monkeypatch.setattr(cli, "_remove_later", lambda path: None)
    assert cli.open_dashboard(URL)
    assert len(launched) == 1 and "k" * 43 not in " ".join(launched[0])
    flag = launched[0][1]
    assert flag.startswith("--app=")
    page = _launch_page(flag.removeprefix("--app="))
    assert page.parent == tmp_path / "run" / "talkies"
    assert stat.S_IMODE(page.stat().st_mode) == 0o600
    html = page.read_text()
    assert 'location.replace("http://127.0.0.1:8765/#t=' + "k" * 43 + '")' in html
    assert '<meta name="referrer" content="no-referrer">' in html

    # Through xdg-open: the same, and the page of the launch before is gone.
    ran: list[list[str]] = []

    class Result:
        returncode = 0

    monkeypatch.setattr(cli, "_default_browser", lambda: "firefox.desktop")
    monkeypatch.setattr(cli.shutil, "which", _fake_which({"xdg-open"}))
    monkeypatch.setattr(cli.subprocess, "run", lambda command, **_: ran.append(command) or Result())
    assert cli.open_dashboard(URL)
    assert ran[0][0] == "xdg-open" and "k" * 43 not in " ".join(ran[0])
    assert _launch_page(ran[0][1]).exists() and not page.exists()

    # Ubuntu's Firefox is a snap: of /run/user it may read its own folder only (snapd's rules).
    (tmp_path / "snap/firefox").mkdir(parents=True)
    monkeypatch.setattr(cli, "_default_browser", lambda: "firefox_firefox.desktop")
    assert cli.open_dashboard(URL)
    page = _launch_page(ran[1][1])
    assert page.parent == tmp_path / "run/snap.firefox"
    assert stat.S_IMODE(page.stat().st_mode) == 0o600
    assert stat.S_IMODE(page.parent.stat().st_mode) == 0o700


def test_a_launch_page_is_removed_once_the_browser_has_had_time_to_load_it(
    monkeypatch, tmp_path
) -> None:
    launched: list[list[str]] = []
    monkeypatch.setattr(cli, "_launch", lambda command: launched.append(command) or True)
    page = tmp_path / "dashboard-open-x.html"
    page.write_text("x")
    cli._remove_later(page, delay=0)
    assert launched and launched[0][0] == cli.sys.executable and launched[0][-1] == str(page)
    import subprocess

    subprocess.run(launched[0], check=True, timeout=10)
    assert not page.exists()


def test_doctor_names_the_cli_that_writes_up_meetings(monkeypatch) -> None:
    from talkies.cli import _write_up_line
    from talkies.config import Config
    from talkies.llm import ClaudeCLI

    config = Config()
    config.behavior.notes_provider = "claude-cli"
    monkeypatch.setattr("talkies.llm.cli_provider", lambda pid, model="": ClaudeCLI("/x/claude"))
    line = _write_up_line(config)
    assert "Claude sonnet via Claude Code" in line and "Anthropic" in line
    monkeypatch.setattr("talkies.llm.cli_provider", lambda pid, model="": None)
    assert "not installed" in _write_up_line(config)


def _voice_download_fakes(monkeypatch, tmp_path, *, setting: str = "auto"):
    from talkies import cli, diarize
    from talkies.config import BehaviorConfig, Config

    monkeypatch.setattr(
        diarize, "model_files", lambda offline=True: (tmp_path / "s", tmp_path / "e")
    )
    config = Config(behavior=BehaviorConfig(speaker_separation=setting))
    monkeypatch.setattr(cli, "load_config", lambda: config)
    return cli


def _nemotron_stand_in(monkeypatch, model_files):
    import sys
    import types

    import talkies

    module = types.ModuleType("talkies.nemotron")
    module.model_files = model_files
    monkeypatch.setitem(sys.modules, "talkies.nemotron", module)
    monkeypatch.setattr(talkies, "nemotron", module, raising=False)


def test_the_voice_models_bring_nemotron_along(monkeypatch, tmp_path, capsys) -> None:
    cli = _voice_download_fakes(monkeypatch, tmp_path)
    asked: list[bool] = []

    def model_files(*, offline=True):
        asked.append(offline)
        if offline:
            raise FileNotFoundError("not in the cache")
        return tmp_path / "nemotron"

    _nemotron_stand_in(monkeypatch, model_files)
    assert cli._download_model("voices") == 0
    assert asked == [True, False]
    assert "about 400 MB more" in capsys.readouterr().out


def test_nemotron_missing_or_failing_never_breaks_the_voice_setup(
    monkeypatch, tmp_path, capsys
) -> None:
    import sys

    import talkies

    cli = _voice_download_fakes(monkeypatch, tmp_path)
    monkeypatch.setitem(sys.modules, "talkies.nemotron", None)  # not in this install
    monkeypatch.delattr(talkies, "nemotron", raising=False)
    assert cli._download_model("voices") == 0

    def offline_only(*, offline=True):
        raise OSError("no network")

    _nemotron_stand_in(monkeypatch, offline_only)
    assert cli._download_model("voices") == 0
    assert "classic way" in capsys.readouterr().out


def test_the_classic_setting_downloads_no_nemotron(monkeypatch, tmp_path) -> None:
    import pytest

    cli = _voice_download_fakes(monkeypatch, tmp_path, setting="classic")
    _nemotron_stand_in(monkeypatch, lambda **_: pytest.fail("Nemotron was fetched"))
    assert cli._download_model("voices") == 0


def test_a_broken_config_never_breaks_the_voice_setup(monkeypatch, tmp_path, capsys) -> None:
    from talkies import cli, diarize

    monkeypatch.setattr(
        diarize, "model_files", lambda offline=True: (tmp_path / "s", tmp_path / "e")
    )

    def broken():
        raise ValueError("Invalid value (at line 3, column 9)")

    monkeypatch.setattr(cli, "load_config", broken)
    _nemotron_stand_in(monkeypatch, lambda **_: tmp_path / "nemotron")
    assert cli._download_model("voices") == 0
    assert "Ready:" in capsys.readouterr().out


def test_doctor_says_nemotron_is_ready_only_when_it_loads(monkeypatch, tmp_path) -> None:
    from talkies import cli, diarize
    from talkies.config import Config

    monkeypatch.setattr(diarize, "runtime_installed", lambda: True)
    monkeypatch.setattr(diarize, "embedding_file", lambda **_: tmp_path / "e")
    monkeypatch.setattr(diarize, "segmentation_file", lambda **_: tmp_path / "s")
    _nemotron_stand_in(monkeypatch, lambda **_: tmp_path / "nemotron")
    import talkies

    talkies.nemotron.available = lambda: True
    talkies.nemotron.load = lambda **_: object()
    assert "with Nemotron" in cli._voices_line(Config())

    def corrupt(**_):
        raise RuntimeError("INVALID_PROTOBUF: Protobuf parsing failed")

    talkies.nemotron.load = corrupt
    line = cli._voices_line(Config())
    assert "with Nemotron" not in line and "classic way" in line and "Protobuf" in line


def test_folders_from_the_command_line(capsys) -> None:
    from talkies.store import TranscriptStore

    store = TranscriptStore()
    first = store.save(
        mode="note", text="groceries list", audio_path=None, note_path=None, metadata={}
    )
    second = store.save(
        mode="meeting", text="pricing review", audio_path=None, note_path=None, metadata={}
    )
    assert cli.main(["folders"]) == 0
    assert "No folders yet" in capsys.readouterr().out
    assert cli.main(["folders", "create", "Work", "--rule", "acme"]) == 0
    assert cli.main(["folders", "move", str(second), "--to", "work"]) == 0
    assert "Moved 1 to Work" in capsys.readouterr().out
    assert cli.main(["folders", "move", "999", "--to", "Work"]) == 1
    assert "No item 999 in History" in capsys.readouterr().err
    cli.main(["folders", "list"])
    assert "Work" in (listed := capsys.readouterr().out) and "1 item, meetings titled" in listed
    cli.main(["history", "--folder", "Work"])
    shown = capsys.readouterr().out
    assert "pricing review  [Work]" in shown and "groceries" not in shown
    cli.main(["history", "--folder", "none"])
    assert "groceries" in capsys.readouterr().out
    cli.main(["history", "--search", "grocer"])
    assert "groceries" in capsys.readouterr().out
    assert cli.main(["folders", "rename", "Work", "Clients"]) == 0
    assert cli.main(["folders", "rule", "Clients"]) == 0
    assert "Clients has no rule now" in capsys.readouterr().out
    assert cli.main(["history", "--folder", "Nope"]) == 2
    assert cli.main(["folders", "create", "clients"]) == 1
    assert "already a folder called Clients" in capsys.readouterr().err
    assert cli.main(["folders", "delete", "Clients"]) == 0
    assert "its 1 item stays in History" in capsys.readouterr().out
    assert store.get(second)["folder_id"] is None and store.get(first) is not None


def test_autostart_replaces_an_abandoned_socket(monkeypatch) -> None:
    import socket
    import tempfile
    import threading

    # Short: a socket's path is limited to about 100 characters.
    folder = Path(tempfile.mkdtemp(prefix="tk", dir="/tmp"))
    path = folder / "talkies.sock"
    abandoned = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    abandoned.bind(str(path))  # a daemon that crashed: the file is left, nothing listens
    abandoned.close()
    assert path.exists()
    monkeypatch.setattr(cli, "socket_path", lambda: path)
    started: list[bool] = []

    def start_daemon() -> None:
        assert not path.exists()  # the stale endpoint was removed first
        started.append(True)
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(str(path))
        server.listen(1)

        def answer() -> None:
            connection, _ = server.accept()
            connection.recv(65536)
            connection.sendall(b'{"ok": true, "state": "idle"}\n')
            connection.close()
            server.close()

        threading.Thread(target=answer, daemon=True).start()

    monkeypatch.setattr(cli, "_start_daemon", start_daemon)
    try:
        response = cli.send_request({"command": "status"}, timeout=2)
        assert started == [True]
        assert response == {"ok": True, "state": "idle"}
    finally:
        path.unlink(missing_ok=True)
        (folder / "autostart.lock").unlink(missing_ok=True)
        folder.rmdir()


def test_no_autostart_leaves_the_socket_alone(monkeypatch) -> None:
    import socket
    import tempfile

    folder = Path(tempfile.mkdtemp(prefix="tk", dir="/tmp"))
    path = folder / "talkies.sock"
    abandoned = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    abandoned.bind(str(path))
    abandoned.close()
    monkeypatch.setattr(cli, "socket_path", lambda: path)
    monkeypatch.setattr(cli, "_start_daemon", lambda: pytest.fail("not asked to start it"))
    try:
        response = cli.send_request({"command": "status"}, autostart=False, timeout=1)
        assert response["unreachable"] is True and path.exists()
    finally:
        path.unlink(missing_ok=True)
        (folder / "autostart.lock").unlink(missing_ok=True)
        folder.rmdir()


def test_two_clients_replace_an_abandoned_socket_once(monkeypatch) -> None:
    import socket
    import tempfile
    import threading

    folder = Path(tempfile.mkdtemp(prefix="tk", dir="/tmp"))
    path = folder / "talkies.sock"
    abandoned = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    abandoned.bind(str(path))
    abandoned.close()
    monkeypatch.setattr(cli, "socket_path", lambda: path)
    started: list[bool] = []
    servers = []

    def start_daemon() -> None:
        started.append(True)
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(str(path))
        server.listen(8)
        servers.append(server)

        def answer() -> None:
            while True:  # a probe that only connects is answered by nothing
                try:
                    connection, _ = server.accept()
                except OSError:
                    return
                if connection.recv(65536):
                    connection.sendall(b'{"ok": true}\n')
                connection.close()

        threading.Thread(target=answer, daemon=True).start()

    monkeypatch.setattr(cli, "_start_daemon", start_daemon)
    responses: list[dict] = []
    clients = [
        threading.Thread(
            target=lambda: responses.append(cli.send_request({"command": "status"}, timeout=3))
        )
        for _ in range(2)
    ]
    try:
        for client in clients:
            client.start()
        for client in clients:
            client.join(10)
        assert started == [True]  # the second found the daemon the first started
        assert responses == [{"ok": True}, {"ok": True}]
    finally:
        for server in servers:
            server.close()
        path.unlink(missing_ok=True)
        (folder / "autostart.lock").unlink(missing_ok=True)
        folder.rmdir()


def test_starting_the_daemon_on_linux_brings_back_an_enabled_top_bar_icon(monkeypatch) -> None:
    # Quit Talkies stops the daemon and the icon; opening Talkies again must bring back both.
    calls = []

    def run(command, **_kwargs):
        calls.append(command)
        out = "enabled\n" if command[2:3] == ["is-enabled"] else ""
        return subprocess.CompletedProcess(command, 0, stdout=out, stderr="")

    monkeypatch.setattr(cli, "IS_MACOS", False)
    monkeypatch.setattr(cli.subprocess, "run", run)
    cli._start_daemon()
    assert ["systemctl", "--user", "start", "talkies.service"] in calls
    assert ["systemctl", "--user", "start", "talkies-tray.service"] in calls


def test_a_disabled_top_bar_icon_stays_off(monkeypatch) -> None:
    calls = []

    def run(command, **_kwargs):
        calls.append(command)
        out = "disabled\n" if command[2:3] == ["is-enabled"] else ""
        return subprocess.CompletedProcess(command, 0, stdout=out, stderr="")

    monkeypatch.setattr(cli, "IS_MACOS", False)
    monkeypatch.setattr(cli.subprocess, "run", run)
    cli._start_daemon()
    assert ["systemctl", "--user", "start", "talkies-tray.service"] not in calls


@pytest.fixture
def mac_restart(monkeypatch, tmp_path):
    """`talkies restart` on a Mac, with a stand-in for the service: ``go(answer)`` is the exit
    status and what was done. The socket goes only when ``ends``."""

    def go(answer: dict, *, busy="", app=True, open_already=True, ends=True, agent=False):
        done: list[str] = []
        there = [not answer.get("unreachable")]

        def send(request, *, autostart, timeout):
            assert autostart is False
            done.append(request["command"])
            if request["command"] == "shutdown":
                there[0] = there[0] and not (answer.get("ok") and ends)
                return answer
            return {"ok": True, "state": "idle"}

        def wait(*, present, seconds=5):
            if present and not there[0]:
                there[0] = True  # the app, or what was started, brings it back
            return there[0] == present

        monkeypatch.setattr(cli, "busy_with", lambda: busy)
        monkeypatch.setattr(cli, "send_request", send)
        monkeypatch.setattr(cli, "_wait_for_socket", wait)
        monkeypatch.setattr(cli, "_app_bundle", lambda: tmp_path if app else None)
        plist = tmp_path / "agent.plist"
        plist.touch() if agent else plist.unlink(missing_ok=True)
        monkeypatch.setattr(cli, "launch_agent_path", lambda: plist)
        monkeypatch.setattr(cli, "_open_app", lambda bundle: done.append("open the app"))
        monkeypatch.setattr(cli, "_start_daemon", lambda: done.append("start the service"))
        monkeypatch.setattr("talkies.macos_app.app_running", lambda path=None: open_already)
        return cli._restart_macos(), done

    return go


ENDS = {"ok": True, "shutdown": True}
NOT_THERE = {"ok": False, "error": "Could not reach Talkies daemon", "unreachable": True}


@pytest.mark.macos
@pytest.mark.parametrize("answer", [ENDS, NOT_THERE])
def test_restart_on_a_mac_brings_talkies_back(mac_restart, capsys, answer) -> None:
    assert mac_restart(answer) == (0, ["shutdown", "status"])  # the open app starts the next one
    assert mac_restart(answer, open_already=False) == (0, ["shutdown", "open the app", "status"])
    assert mac_restart(answer, app=False) == (0, ["shutdown", "start the service", "status"])
    said = capsys.readouterr()
    assert said.out == "idle\n" * 3 and said.err == ""


@pytest.mark.macos
@pytest.mark.parametrize("app", [True, False])
def test_restart_on_a_mac_says_when_talkies_is_busy_and_leaves_it(mac_restart, capsys, app) -> None:
    from talkies.daemon import BUSY

    refused = {"ok": False, "error": BUSY}
    assert mac_restart(refused, app=app, open_already=False) == (1, ["shutdown"])
    said = capsys.readouterr()
    assert said.out == ""
    assert said.err.startswith(f"talkies: {BUSY}. It was not restarted. Try again when")
    # A recording, a write-up: the service isn't even asked to end, as it would.
    assert mac_restart(ENDS, busy="Talkies is recording", app=app) == (1, [])
    said = capsys.readouterr()
    assert said.out == "" and said.err.startswith("talkies: Talkies is recording. It was not")
    assert "quit Talkies from its menu" in said.err


@pytest.mark.macos
@pytest.mark.parametrize("app", [False, True])  # True: `talkies install` was refused, as it hangs
def test_restart_on_a_mac_names_a_way_out_where_talkies_has_no_menu(
    mac_restart, capsys, app
) -> None:
    # The background agent from before the app, whose service hangs: it would refuse for ever.
    assert mac_restart(ENDS, busy="Talkies does not answer", app=app, agent=True) == (1, [])
    said = capsys.readouterr().err
    assert "its menu" not in said
    assert "run `launchctl kickstart -k gui/" in said and "/dev.talkies.daemon` to restart" in said
    # The same advice is given while it records.
    assert "cuts off a recording under way, whose sound comes back" in said
    assert "what else it is working on may be lost" in said


@pytest.mark.macos
@pytest.mark.parametrize(
    ("answer", "says"),
    [
        (
            {"ok": False, "error": "Talkies daemon did not answer within 30 s", "timeout": True},
            "did not answer within 30 s. It has not restarted, but may still end",
        ),
        (ENDS, "still ending. It has not restarted, but may still end"),  # agreed, and takes long
    ],
)
def test_restart_on_a_mac_never_says_it_is_done_while_the_old_service_is_there(
    mac_restart, capsys, answer, says
) -> None:
    for app in (True, False):
        done = mac_restart(answer, app=app, open_already=False, ends=False)
        assert done == (1, ["shutdown"])  # nothing started beside it
        said = capsys.readouterr()
        assert said.out == "" and says in said.err


@pytest.mark.macos
def test_restart_on_a_mac_with_the_old_launch_agent_asks_before_it_is_ended(
    mac_restart, monkeypatch
) -> None:
    ran: list[list[str]] = []
    run = lambda command, **_: ran.append(command) or subprocess.CompletedProcess(command, 0)  # noqa: E731
    monkeypatch.setattr(cli.subprocess, "run", run)
    refused = {"ok": False, "error": "Talkies is busy"}
    assert mac_restart(refused, app=False, agent=True)[0] == 1
    assert ran == []
    assert mac_restart(ENDS, app=False, agent=True) == (0, ["shutdown"])
    assert [command[:3] for command in ran] == [["launchctl", "kickstart", "-k"]]


@pytest.fixture
def linux_restart(monkeypatch):
    """`talkies restart` on Linux with nothing real: ``go`` is the exit status and what was done."""

    def go(line: str, *, busy: str = "", needed: str | None = None, status: int = 0):
        done: list[object] = []

        def run(command, **_):
            done.append(command[2])
            return subprocess.CompletedProcess(command, status)

        monkeypatch.setattr(cli, "busy_with", lambda: busy)
        monkeypatch.setattr(cli, "busy", lambda: bool(busy))
        monkeypatch.setattr(cli, "user_setup_needed", lambda: needed)
        monkeypatch.setattr(cli, "install_tray", lambda: done.append("tray"))
        monkeypatch.setattr(cli, "mark_user_setup", lambda: done.append("marked"))
        monkeypatch.setattr(cli.subprocess, "run", run)
        return cli.main(line.split()), done

    return go


def test_restart_on_linux_leaves_a_busy_talkies_unless_it_is_forced(linux_restart, capsys) -> None:
    assert linux_restart("restart") == (0, ["restart"])
    assert linux_restart("restart", status=5) == (5, ["restart"])  # systemctl's own
    assert capsys.readouterr().err == ""
    assert linux_restart("restart", busy="Talkies is recording") == (1, [])
    said = capsys.readouterr().err
    assert said.startswith("talkies: Talkies is recording. It was not restarted.")
    assert "`talkies restart --force`" in said
    assert linux_restart("restart --force", busy="Talkies is recording") == (0, ["restart"])


def test_restart_puts_an_upgraded_package_in_place_once(linux_restart, capsys) -> None:
    upgraded = {"needed": "upgraded"}
    assert linux_restart("restart", **upgraded) == (0, ["restart", "tray", "marked"])
    forced = linux_restart("restart --force", busy="Talkies is busy", **upgraded)
    assert forced == (0, ["restart", "tray", "marked"])
    assert capsys.readouterr().err == ""  # not that it starts later: it has
    # Refused, or failed: it is still to be done.
    assert linux_restart("restart", busy="Talkies is busy", **upgraded) == (1, [])
    assert linux_restart("restart", status=1, **upgraded) == (1, ["restart"])


@pytest.mark.parametrize("quitting", [True, False])
def test_the_window_of_a_talkies_that_quits_is_opened_by_the_next(
    monkeypatch, tmp_path, quitting
) -> None:
    done: list[object] = []
    lock = io.StringIO()
    monkeypatch.setattr("talkies.macos_app.app_running", lambda path=None: True)
    monkeypatch.setattr(
        "talkies.macos_app.wait_for_quitting", lambda path=None: lock if quitting else None
    )
    monkeypatch.setattr("talkies.macos_app.post_show_window", lambda: done.append("asked it"))
    monkeypatch.setattr(cli, "_app_bundle", lambda: tmp_path)
    monkeypatch.setattr(
        cli, "_open_app", lambda bundle, show_window: (done.append((bundle, show_window)), 0)[1]
    )
    assert cli._show_app_window()
    assert done == ([(tmp_path, True)] if quitting else ["asked it"])
    assert lock.closed is quitting
