import subprocess

import pytest

from talkies import injector


def result(stdout: str = "", returncode: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], returncode, stdout=stdout, stderr="")


def test_terminal_windows_use_terminal_paste_shortcut(monkeypatch) -> None:
    monkeypatch.setattr(injector, "_run", lambda _command: result("Gnome-terminal\n"))
    assert injector.active_window_paste_shortcut("10") == "ctrl+shift+v"


def test_regular_windows_use_standard_paste_shortcut(monkeypatch) -> None:
    monkeypatch.setattr(injector, "_run", lambda _command: result("Google-chrome\n"))
    assert injector.active_window_paste_shortcut("10") == "ctrl+v"


def test_window_app_name_uses_x11_class(monkeypatch) -> None:
    monkeypatch.setattr(injector.shutil, "which", lambda _name: "/bin/xprop")
    monkeypatch.setattr(
        injector, "_run", lambda _command: result('WM_CLASS(STRING) = "code", "Code"\n')
    )
    assert injector.window_app_name("10") == "Code"


def test_paste_failure_restores_clipboard(monkeypatch) -> None:
    writes = []

    def run(command, *, input_text=None):
        if command[-1] == "-o":
            return result("previous")
        if command[-1] == "getactivewindow":
            return result("10")
        if command[:2] == ["xdotool", "key"]:
            return result(returncode=1)
        if input_text is not None:
            writes.append(input_text)
        return result()

    monkeypatch.setattr(injector, "_run", run)
    monkeypatch.setattr(injector.shutil, "which", lambda _name: "/bin/tool")
    instance = injector.TextInjector(restore_delay_ms=0)
    with pytest.raises(injector.InjectionError):
        instance.inject("private words", target_window_id="10")
    assert writes == ["private words", "previous"]


def test_linux_undo_sends_ctrl_z_to_the_active_window(monkeypatch) -> None:
    commands = []

    def run(command, *, input_text=None):
        commands.append(command)
        if command[-1] == "getactivewindow":
            return result("10")
        if command[0] == "xprop":
            return result('WM_CLASS(STRING) = "gedit", "Gedit"\n')
        return result()

    monkeypatch.setattr(injector, "IS_MACOS", False)
    monkeypatch.setattr(injector, "_run", run)
    monkeypatch.setattr(injector.shutil, "which", lambda _name: "/bin/tool")
    injector.TextInjector().undo()
    assert commands[-1] == ["xdotool", "key", "--clearmodifiers", "ctrl+z"]


def test_linux_undo_refuses_terminals(monkeypatch) -> None:
    commands = []

    def run(command, *, input_text=None):
        commands.append(command)
        if command[-1] == "getactivewindow":
            return result("10")
        return result("Gnome-terminal\n")

    monkeypatch.setattr(injector, "IS_MACOS", False)
    monkeypatch.setattr(injector, "_run", run)
    monkeypatch.setattr(injector.shutil, "which", lambda _name: "/bin/tool")
    with pytest.raises(injector.InjectionError, match="terminal"):
        injector.TextInjector().undo()
    assert ["xdotool", "key", "--clearmodifiers", "ctrl+z"] not in commands


def test_linux_undo_needs_xdotool(monkeypatch) -> None:
    monkeypatch.setattr(injector, "IS_MACOS", False)
    monkeypatch.setattr(injector.shutil, "which", lambda _name: None)
    with pytest.raises(injector.InjectionError, match="xdotool"):
        injector.TextInjector().undo()


def test_linux_submit_presses_return_after_the_paste_and_before_restoring(monkeypatch) -> None:
    events = []

    def run(command, *, input_text=None):
        if command[-1] == "-o":
            return result("previous")
        if command[-1] == "getactivewindow":
            return result("10")
        if command[0] == "xprop":
            return result('WM_CLASS(STRING) = "slack", "Slack"\n')
        if command[:2] == ["xdotool", "key"]:
            events.append(command[-1])
        elif input_text is not None:
            events.append(f"clipboard:{input_text}")
        return result()

    monkeypatch.setattr(injector, "_run", run)
    monkeypatch.setattr(injector.shutil, "which", lambda _name: "/bin/tool")
    monkeypatch.setattr(injector, "SUBMIT_DELAY_SECONDS", 0)
    injector.TextInjector(restore_delay_ms=0).inject(
        "on my way", target_window_id="10", submit=True
    )
    assert events == ["clipboard:on my way", "ctrl+v", "Return", "clipboard:previous"]


@pytest.mark.parametrize(("selected", "expected"), [("picked text", "picked text"), (None, None)])
def test_copy_selection_on_linux_restores_the_clipboard(monkeypatch, selected, expected) -> None:
    import subprocess

    from talkies import injector

    clipboard = {"value": "what the user copied"}
    keys = []

    def run(command, *, input_text=None):
        if command[:3] == ["xclip", "-selection", "clipboard"] and command[3] == "-in":
            clipboard["value"] = input_text
        elif command[0] == "xdotool" and command[1] == "key":
            keys.append(command[-1])
            if selected is not None:
                clipboard["value"] = selected  # the app copied its selection
        elif command[0] == "xdotool":
            return subprocess.CompletedProcess(command, 0, "", "")
        return subprocess.CompletedProcess(command, 0, clipboard["value"], "")

    monkeypatch.setattr(injector, "_run", run)
    monkeypatch.setattr(injector.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(injector, "active_window_id", lambda: "7")
    monkeypatch.setattr(injector, "active_window_paste_shortcut", lambda _w=None: "ctrl+v")
    monkeypatch.setattr(injector.time, "sleep", lambda _s: None)
    assert injector.TextInjector().copy_selection() == expected
    assert keys == ["ctrl+c"]
    assert clipboard["value"] == "what the user copied"
