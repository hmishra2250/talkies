"""Whether the computer is on mains power (power.py), from what each system says."""

from __future__ import annotations

import ctypes
from pathlib import Path
from types import SimpleNamespace

import pytest

from talkies import power


def _supply(folder: Path, name: str, **files: str) -> None:
    (folder / name).mkdir()
    for file, text in files.items():
        (folder / name / file).write_text(text + "\n", encoding="utf-8")


@pytest.mark.parametrize(
    ("supplies", "mains"),
    [
        ([], True),  # a desktop
        ([{"type": "Mains", "online": "1"}], True),
        ([{"type": "Mains", "online": "1"}, {"type": "Battery", "status": "Charging"}], True),
        ([{"type": "Mains", "online": "1"}, {"type": "Battery", "status": "Not charging"}], True),
        ([{"type": "Mains", "online": "0"}, {"type": "Battery", "status": "Discharging"}], False),
        # USB-C; two batteries, of which one is used at a time; a charger too weak for the work.
        ([{"type": "USB", "online": "1"}, {"type": "Battery", "status": "Unknown"}], True),
        (
            [
                {"type": "Mains", "online": "0"},
                {"type": "Battery", "status": "Not charging"},
                {"type": "Battery", "status": "Discharging"},
            ],
            False,
        ),
        ([{"type": "USB", "online": "1"}, {"type": "Battery", "status": "Discharging"}], False),
        # No charger is listed: the battery says it, or nothing does.
        ([{"type": "Battery", "status": "Full"}], True),
        ([{"type": "Battery", "status": "Unknown"}], False),
        # A mouse on a desktop computer.
        ([{"type": "Battery", "scope": "Device", "status": "Discharging"}], True),
    ],
)
def test_linux_reads_it_from_its_power_supplies(
    tmp_path: Path, monkeypatch, supplies: list[dict[str, str]], mains: bool
) -> None:
    for number, files in enumerate(supplies):
        _supply(tmp_path, f"supply{number}", **files)
    monkeypatch.setattr(power, "IS_MACOS", False)
    monkeypatch.setattr(power, "SUPPLIES", tmp_path)
    assert power.on_mains() is mains


def test_linux_without_the_folder_has_no_battery(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(power, "IS_MACOS", False)
    monkeypatch.setattr(power, "SUPPLIES", tmp_path / "none")
    assert power.on_mains() is True


@pytest.mark.parametrize(("left", "mains"), [(-2.0, True), (-1.0, False), (5400.0, False)])
def test_a_mac_says_it_in_one_call(monkeypatch, left: float, mains: bool) -> None:
    class Estimate:
        def __call__(self) -> float:
            assert self.restype is ctypes.c_double  # without it ctypes would read an int
            return left

    monkeypatch.setattr(power, "IS_MACOS", True)
    monkeypatch.setattr(
        power.ctypes, "CDLL", lambda _path: SimpleNamespace(IOPSGetTimeRemainingEstimate=Estimate())
    )
    assert power.on_mains() is mains


@pytest.mark.parametrize("wrong", [OSError("no such library"), AttributeError("no such call")])
def test_what_cannot_be_told_counts_as_a_battery(monkeypatch, wrong: Exception) -> None:
    def library(_path: str) -> object:
        raise wrong

    monkeypatch.setattr(power, "IS_MACOS", True)
    monkeypatch.setattr(power.ctypes, "CDLL", library)
    assert power.on_mains() is False
