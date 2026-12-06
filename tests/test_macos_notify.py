from __future__ import annotations

import subprocess

import pytest

from talkies import daemon, macos_notify


class Helper:
    """A stand-in for the helper process: exits with ``returncode``, or is still waiting."""

    def __init__(self, returncode: int | None, stderr: str = "") -> None:
        self.returncode = returncode
        self.stderr = stderr
        self.killed = False

    def communicate(self, timeout=None):
        assert timeout == macos_notify.POST_WAIT
        if self.returncode is None:
            raise subprocess.TimeoutExpired("TalkiesNotify", timeout)
        return None, self.stderr

    def kill(self) -> None:
        self.killed = True


class Done:
    def __init__(self, returncode: int) -> None:
        self.returncode = returncode


def _built(app) -> None:
    helper = macos_notify.executable_path(app)
    helper.parent.mkdir(parents=True)
    helper.write_text("binary")


def _post(*args, helper=None, failure=None, calls=None, fallbacks=None) -> str:
    def spawn(command, **_kwargs):
        if calls is not None:
            calls.append(command)
        if failure is not None:
            raise failure
        return helper

    record = fallbacks if fallbacks is not None else []
    return macos_notify.post(*args, spawn=spawn, fallback=lambda *a: record.append(a))


def test_the_bundle_posts_as_talkies() -> None:
    plist = macos_notify.info_plist("1.2.3")
    # The name and icon macOS puts on every notification and in System Settings.
    assert plist["CFBundleName"] == plist["CFBundleDisplayName"] == "Talkies"
    assert plist["CFBundleIconFile"] == "Talkies"
    assert plist["CFBundleIdentifier"] == "dev.talkies.notifications"
    assert plist["CFBundleExecutable"] == macos_notify.EXECUTABLE
    # No Dock icon or menu bar while it posts.
    assert plist["LSUIElement"] is True


def test_post_runs_the_bundle_with_the_title_and_body() -> None:
    _built(macos_notify.app_path())
    calls: list[list[str]] = []
    fallbacks: list[tuple[str, str]] = []
    outcome = _post(
        "Couldn’t paste", "Saved in History.", helper=Helper(0), calls=calls, fallbacks=fallbacks
    )
    assert outcome == "posted" and not fallbacks
    helper = str(macos_notify.executable_path())
    assert calls == [[helper, "--title", "Couldn’t paste", "--body", "Saved in History."]]
    _post("No speech detected", helper=Helper(0), calls=calls)
    assert calls[-1] == [helper, "--title", "No speech detected"]


def test_post_falls_back_to_osascript_when_the_bundle_is_not_built() -> None:
    fallbacks: list[tuple[str, str]] = []
    outcome = _post("Title", "Body", failure=AssertionError("nothing to run"), fallbacks=fallbacks)
    assert outcome == "fallback" and fallbacks == [("Title", "Body")]


@pytest.mark.parametrize(
    ("helper", "failure"),
    [(Helper(1, "UNErrorDomain"), None), (None, OSError("Exec format error"))],
)
def test_post_falls_back_when_the_bundle_fails(helper, failure) -> None:
    _built(macos_notify.app_path())
    fallbacks: list[tuple[str, str]] = []
    outcome = _post("Title", "Body", helper=helper, failure=failure, fallbacks=fallbacks)
    assert outcome == "fallback" and fallbacks == [("Title", "Body")]


def test_post_respects_notifications_turned_off() -> None:
    # The user turned Talkies' notifications off: osascript must not show them anyway.
    _built(macos_notify.app_path())
    fallbacks: list[tuple[str, str]] = []
    outcome = _post("Title", "Body", helper=Helper(macos_notify.NOT_ALLOWED), fallbacks=fallbacks)
    assert outcome == "off" and not fallbacks


def test_post_leaves_the_permission_prompt_waiting() -> None:
    # Quitting the helper would withdraw the prompt and leave notifications off for good.
    _built(macos_notify.app_path())
    helper = Helper(None)
    fallbacks: list[tuple[str, str]] = []
    outcome = _post("Title", "Body", helper=helper, fallbacks=fallbacks)
    assert outcome == "asking" and not helper.killed and not fallbacks


@pytest.mark.macos
def test_daemon_notifications_on_a_mac_go_through_the_bundle(monkeypatch) -> None:
    monkeypatch.setattr(daemon, "IS_MACOS", True)
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(
        macos_notify, "notify", lambda summary, body="": sent.append((summary, body))
    )
    monkeypatch.setattr(
        "talkies.macos.notify", lambda *_a: pytest.fail("osascript is only the fallback")
    )
    daemon.notify("Couldn’t paste", "Saved in History.", urgency="critical")
    daemon.notify("Dictation pasted", "3 words", urgency="low")  # the overlay shows progress
    assert sent == [("Couldn’t paste", "Saved in History.")]


def test_notify_does_not_wait_for_the_bundle(monkeypatch) -> None:
    posted: list[tuple[str, str]] = []
    monkeypatch.setattr(macos_notify, "post", lambda *args: posted.append(args))
    macos_notify.notify("Title", "Body")
    macos_notify._POSTER.submit(lambda: None).result(timeout=5)  # the queue has drained
    assert posted == [("Title", "Body")]


def test_build_is_skipped_off_macos() -> None:
    assert macos_notify.build(force=True) is None


def test_build_compiles_signs_and_registers_the_bundle(monkeypatch, tmp_path) -> None:
    import os

    calls: list[list[str]] = []

    def fake_run(command, **_kwargs):
        calls.append(command)
        if "-o" in command:
            out = command[command.index("-o") + 1]
            assert f".building-{os.getpid()}" in out
            open(out, "w").write("binary")  # noqa: PTH123, SIM115 - a stand-in for swiftc
        return Done(0)

    monkeypatch.setattr(macos_notify, "IS_MACOS", True)
    monkeypatch.setattr(macos_notify.shutil, "which", lambda _name: "/usr/bin/swiftc")
    monkeypatch.setattr("talkies.systap._developer_tools", lambda: True)
    monkeypatch.setattr(macos_notify.subprocess, "run", fake_run)
    monkeypatch.setattr("talkies.macos_window.LSREGISTER", str(tmp_path / "no-lsregister"))
    monkeypatch.setattr("talkies.macos_bundle.write_icns", lambda *_args: None)
    monkeypatch.setattr("talkies.macos_bundle.icon_source", lambda: None)
    app = macos_notify.build(force=True)
    assert app == macos_notify.app_path() and macos_notify.executable_path(app).exists()
    assert (app / "Contents" / "Info.plist").exists()
    sign = next(command for command in calls if command[0] == "/usr/bin/codesign")
    assert sign[-3:] == ["--identifier", macos_notify.BUNDLE_ID, sign[-1]]
    assert not list(tmp_path.glob("*.building*")) and not list(tmp_path.glob("*.swift"))
    # Built once: the next start finds it current and runs nothing.
    calls.clear()
    assert macos_notify.build() == app and calls == []


def test_the_swift_side_posts_with_user_notifications() -> None:
    source = macos_notify._source().decode()
    assert "import UserNotifications" in source
    # Asked once, alerts only (no sound or badge), and only while the user hasn't answered.
    assert "case .notDetermined:" in source
    assert "requestAuthorization(options: [.alert])" in source
    # Turned off means exit status 3, which the Python side treats as "show nothing".
    assert "case .denied:\n            return 3" in source
    assert macos_notify.NOT_ALLOWED == 3
    # One identifier, so a new notification replaces the last instead of piling up.
    assert 'UNNotificationRequest(identifier: "talkies"' in source
    # Launched by a click on one of its notifications, it quits rather than waiting.
    assert "exit(args.count > 1 ? 2 : 0)" in source
    # It waits for the answer to the prompt (quitting would withdraw it), with no deadline, and
    # posts only if the answer came while the notification is still news.
    assert "asyncAfter" not in source
    assert "if Date().timeIntervalSince(asked) > fresh { return 0 }" in source
