"""Details are review prompts with exact UTF-16 spans, never a correctness claim."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
SOURCE = Path(__file__).parents[1] / "src/talkies/web/js/details.js"
pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the local detail scanner")


def scan(text: object, limit: object = 100) -> dict:
    code = (
        SOURCE.read_text()
        + "\nconsole.log(JSON.stringify(checkDetails(...JSON.parse(process.argv[1]))));"
    )
    result = subprocess.run(
        [str(NODE), "-e", code, json.dumps([text, limit])],
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    )
    return json.loads(result.stdout)


def slices(text: str, result: dict) -> list[tuple[str, str]]:
    encoded = text.encode("utf-16-le")
    return [
        (encoded[match["start"] * 2 : match["end"] * 2].decode("utf-16-le"), match["kind"])
        for match in result["matches"]
    ]


def test_exact_values_are_whole_ordered_nonoverlapping_spans() -> None:
    text = (
        "Email ana+dev@example.org, open https://example.org:8080/api?q=1. "
        "Edit src/AuthProvider.tsx and run --log-level=info -q. "
        "Send $1,234.50 before November 11, 2026 at 9:20. "
        "Use getUserById for APT-0426-903 and USER_ID."
    )
    result = scan(text)
    assert slices(text, result) == [
        ("ana+dev@example.org", "Email address"),
        ("https://example.org:8080/api?q=1", "Web address"),
        ("src/AuthProvider.tsx", "File or code"),
        ("--log-level=info", "Option"),
        ("-q", "Option"),
        ("$1,234.50", "Number"),
        ("November 11, 2026", "Date"),
        ("9:20", "Time"),
        ("getUserById", "Name or identifier"),
        ("APT-0426-903", "Name or identifier"),
        ("USER_ID", "Name or identifier"),
    ]
    assert result["more"] is False
    assert all(
        a["end"] <= b["start"]
        for a, b in zip(result["matches"], result["matches"][1:], strict=False)
    )


def test_unconverted_spoken_values_and_letters_are_reviewable() -> None:
    text = (
        "Send it to ana at example dot org. The file is finance slash budgets slash ops "
        "underscore q3 dot xlsx. Twelve point five percent is wrong. "
        "Use twelve point five percent and four hundred dollars. "
        "The name is N I C O S A G E."
    )
    values = slices(text, scan(text))
    assert ("ana at example dot org", "Spoken detail") in values
    assert ("finance slash budgets slash ops underscore q3 dot xlsx", "Spoken detail") in values
    assert ("Twelve point five percent", "Spoken detail") in values
    assert ("twelve point five percent", "Spoken detail") in values
    assert ("four hundred dollars", "Spoken detail") in values
    assert ("N I C O S A G E", "Name or identifier") in values


def test_emoji_and_non_latin_text_preserve_dom_offsets() -> None:
    text = "🎙️ नमस्ते，€42.50 and https://example.org/🌱."
    values = slices(text, scan(text))
    assert values == [("€42.50", "Number"), ("https://example.org/🌱", "Web address")]
    assert scan("前API後 éAPI слово123") == {"matches": [], "more": False}


def test_versions_units_and_partly_spoken_email_keep_their_context() -> None:
    text = (
        "Keep V5.16.46 and v2.9.9. The amount is 70.4 mmol/L, 42 kg or 10 minutes. "
        "Write faye-holt at marketlane.example.org or payroll dash ops at example dot org."
    )
    assert slices(text, scan(text)) == [
        ("V5.16.46", "Name or identifier"),
        ("v2.9.9", "Name or identifier"),
        ("70.4 mmol/L", "Number"),
        ("42 kg", "Number"),
        ("10 minutes", "Number"),
        ("faye-holt at marketlane.example.org", "Spoken detail"),
        ("payroll dash ops at example dot org", "Spoken detail"),
    ]


@pytest.mark.parametrize("text", ["", None, {}, [], 42, "I will send the update after lunch."])
def test_empty_or_plain_prose_does_not_claim_verification(text: object) -> None:
    assert scan(text) == {"matches": [], "more": False}


def test_many_adjacent_values_have_a_bounded_honest_result() -> None:
    text = " ".join(str(number) for number in range(350))
    result = scan(text)
    assert len(result["matches"]) == 100
    assert result["more"] is True
    assert slices(text, result)[0] == ("0", "Number")
    assert slices(text, result)[-1] == ("99", "Number")
    assert scan(text, 1)["matches"] == result["matches"][:1]
    assert scan(text, 0) == {"matches": [], "more": True}
    assert len(scan(text, 10000)["matches"]) == 200
    assert scan("Plain prose", 0) == {"matches": [], "more": False}


def test_hostile_text_has_only_literal_spans() -> None:
    text = '<script>send("ana@example.org")</script> & --output=<img src=x onerror=alert(1)>'
    result = scan(text)
    assert all(set(match) == {"start", "end", "kind"} for match in result["matches"])
    assert ("ana@example.org", "Email address") in slices(text, result)
    assert all(0 <= match["start"] < match["end"] <= len(text) for match in result["matches"])


def test_long_transcript_stops_at_the_scan_bound() -> None:
    # Build this in Node to stay below the operating system's argument length limit.
    code = (
        SOURCE.read_text()
        + '\nconst t = "a".repeat(500000) + " 42";'
        + "console.log(JSON.stringify(checkDetails(t)));"
    )
    result = subprocess.run(
        [str(NODE), "-e", code], capture_output=True, text=True, check=True, timeout=10
    )
    assert json.loads(result.stdout) == {"matches": [], "more": True}


def test_repeated_delimiters_and_long_paths_do_not_stall_the_window() -> None:
    code = (
        SOURCE.read_text()
        + '\nfor (const text of [".".repeat(500000), "a/".repeat(200000),'
        + '"@".repeat(500000), "one ".repeat(60000)]) {'
        + "const result = checkDetails(text);"
        + "if (result.matches.length > 100) throw Error('Unbounded output'); }"
        + "console.log('done');"
    )
    result = subprocess.run(
        [str(NODE), "-e", code], capture_output=True, text=True, check=True, timeout=10
    )
    assert result.stdout.strip() == "done"


def test_clock_phrases_keep_meridiem_and_zone_without_converting() -> None:
    text = (
        "Start at 9 30 a.m. Pacific, then 4:09 PM PT. "
        "End at 23:15:02 UTC. Four oh nine PM stays as spoken. "
        "Meet at 10:00 Monday and 7 PM Today."
    )
    assert slices(text, scan(text)) == [
        ("9 30 a.m. Pacific", "Time"),
        ("4:09 PM PT", "Time"),
        ("23:15:02 UTC", "Time"),
        ("Four oh nine PM", "Time"),
        ("10:00", "Time"),
        ("7 PM", "Time"),
    ]


def test_explicit_commands_remain_whole_and_do_not_execute_or_rewrite() -> None:
    text = "Review `git push --force origin main` and `rm -rf /tmp/example`. git is useful."
    assert slices(text, scan(text)) == [
        ("git push --force origin main", "Command"),
        ("rm -rf /tmp/example", "Command"),
    ]
    assert all(
        kind != "Command"
        for _, kind in slices("`git status\nrm -rf example`", scan("`git status\nrm -rf example`"))
    )
