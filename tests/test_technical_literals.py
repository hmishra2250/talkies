"""Technical tokens survive formatting, including punctuation words inside them."""

import pytest

from talkies.text import normalize_text, spoken_punctuation


@pytest.mark.parametrize(
    "text",
    [
        "Run python report.py --period 2026-10, and check totals.",
        "python report.py --period=2026-10",
        "Set --colon and --comma to true.",
        "Use --full-stop=never.",
        "Check path/to/period.txt",
        "Show src/comma/sample.py",
        "Open .period and ../colon.txt",
        r"Read C:\logs\period.txt",
        "Send an email to lisa.period@example.org",
        "Email comma@period.example.org.",
        "Visit https://period.example.org/colon?key=comma#semicolon",
        "Set --mode=comma.",
        "The key is config.period and the other is module.colon.",
    ],
)
def test_existing_technical_tokens_keep_their_literal_spelling(text):
    assert spoken_punctuation(text) == text
    assert normalize_text(text) == text
    assert normalize_text(text, code=True, numbers=True) == text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Use --period comma then stop period", "Use --period, then stop."),
        ("Read period.txt comma then stop period", "Read period.txt, then stop."),
        (
            "Send to a.period@example.org comma then stop period",
            "Send to a.period@example.org, then stop.",
        ),
        ("Hello,comma, world period.", "Hello, world."),
        ("Ready. Period. Next line. Done period", "Ready.\nDone."),
        ("Hello period", "Hello."),
    ],
)
def test_punctuation_commands_next_to_technical_tokens_still_work(text, expected):
    assert normalize_text(text, code=True, numbers=True) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("curl dash I https://example.org", "curl -I https://example.org"),
        ("Run curl dash X POST", "Run curl -X POST"),
        (
            "iptables dash A INPUT dash s 10.41.8.9 dash j DROP",
            "iptables -A INPUT -s 10.41.8.9 -j DROP",
        ),
        ("ip6tables dash A INPUT dash j DROP", "ip6tables -A INPUT -j DROP"),
        ("Run npm test double dash double dash grep auth", "Run npm test -- --grep auth"),
        ("Run npm test dash dash double dash watch", "Run npm test -- --watch"),
        ("Run npm test double-dash double-dash watch", "Run npm test -- --watch"),
    ],
)
def test_spoken_command_flags_keep_case_and_argument_separator(text, expected):
    assert normalize_text(text, code=True, spoken_commands=False) == expected
    assert normalize_text(text, code=True, numbers=True) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Email jane at example dot org", "Email jane@example.org"),
        ("Send to jane dot doe at example dot org.", "Send to jane.doe@example.org."),
        ("Copy ops underscore team at example dot com", "Copy ops_team@example.com"),
        ("Contact sam plus billing at example dot co dot uk", "Contact sam+billing@example.co.uk"),
        ("Email j a n e dot d o e at example dot org", "Email jane.doe@example.org"),
        ("Email jane at example.org", "Email jane@example.org"),
        ("Email jane at sub dot example dot org, please", "Email jane@sub.example.org, please"),
        (
            "Email ops dash eu at test dash mail dot example dot net",
            "Email ops-eu@test-mail.example.net",
        ),
        ("jane dot doe at example dot org", "jane.doe@example.org"),
        ("My email is jane at example dot com", "My email is jane@example.com"),
        (
            "My email is fred at example dot com and his is billy at example dot org",
            "My email is fred@example.com and his is billy at example.org",
        ),
        ("The email is jane dot doe at example dot com", "The email is jane.doe@example.com"),
        ("Email me at john dot smith at example dot com", "Email me at john.smith@example.com"),
        ("Email me at jane at example dot com", "Email me at jane@example.com"),
        (
            "Reach me at bob underscore jones at example dot com",
            "Reach me at bob_jones@example.com",
        ),
        ("Forward it to jane at example dot com", "Forward it to jane@example.com"),
        (
            "Email jane at example dot org comma then stop period",
            "Email jane@example.org, then stop.",
        ),
    ],
)
def test_explicit_spoken_email_addresses_have_bounded_components(text, expected):
    assert normalize_text(text, code=True) == expected
    assert normalize_text(text, code=False, spoken_commands=False) == text


@pytest.mark.parametrize(
    "text",
    [
        "jane at example dot org",
        "We meet at example dot com",
        "Look at example dot org",
        "I arrive at six dot com",
        "Our team is at example dot com",
        "Send jane at example to the next room",
        "Send jane at example dot mystery",
        "Email literal jane at example dot org",
        "The phrase at example dot com is odd",
        "They stay at the hotel",
        "Send this to people at example dot com who asked",
        "Send a note to everyone at example dot com",
        "Email someone at example dot com",
        "My email is hosted at example dot com",
        "My email is down at example dot com",
        "My email is broken at example dot com",
        "My email is waiting at example dot com",
        "My email is stuck at example dot com",
        "My email is available at example dot com.",
        "Her email is found at example dot com",
        "My email is new at example dot com",
        "The inbox is blocked at example dot com",
        "You can reach me at example dot com",
    ],
)
def test_ambiguous_at_phrases_are_not_invented_email_addresses(text):
    result = normalize_text(text, code=True, spoken_commands=False)
    assert "@" not in result


@pytest.mark.parametrize(
    "text",
    [
        "The mail arrived at six dot com",
        "The address changed at six dot com",
        "The inbox opens at six dot com",
        "Email Lisa. We meet at example dot org",
        "Email Lisa and meet at example dot org",
        "Email the report and arrive at example dot org",
        "Contact us at example dot com",
        "Send it to Lisa Smith at example dot org",
        "Contact Lisa Smith at example dot org",
        "Email Lisa S M I T H at example dot org",
        "Email jane at example dot org dot unknown",
        "Email jane at -example dot org",
        "Email jane..doe at example dot org",
        "Email jane at exam_ple dot org",
        "Email " + "a" * 65 + " at example dot org",
        "Email jane at " + "a" * 64 + " dot org",
    ],
)
def test_email_phrases_do_not_consume_part_of_a_name_or_invalid_address(text):
    assert "@" not in normalize_text(text, code=True, spoken_commands=False)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "Visit H T T P S colon slash slash example dot com slash health",
            "Visit https://example.com/health",
        ),
        (
            "Visit h t t p colon slash slash localhost colon 8000 slash api",
            "Visit http://localhost:8000/api",
        ),
        (
            "Open w s s colon slash slash example dot com slash events",
            "Open wss://example.com/events",
        ),
        ("Visit example dot c o m", "Visit example.com"),
        ("Visit service dot a i", "Visit service.ai"),
        ("Visit service dot d e v", "Visit service.dev"),
    ],
)
def test_spelled_protocols_and_domain_suffixes_have_explicit_boundaries(text, expected):
    assert normalize_text(text, code=True) == expected
    assert normalize_text(text, code=False, spoken_commands=False) == text


def test_spelled_protocol_names_in_prose_stay_as_said():
    text = "The initials H T T P S are on the page"
    assert normalize_text(text, code=True) == text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Email " + "a" * 64 + " at example dot org", "Email " + "a" * 64 + "@example.org"),
        ("Email jane at " + "b" * 63 + " dot org", "Email jane@" + "b" * 63 + ".org"),
        ("The address is jane at example dot org", "The address is jane@example.org"),
        ("The address: jane at example dot org", "The address: jane@example.org"),
        ("My inbox is jane at example dot org", "My inbox is jane@example.org"),
        (
            "Email jane at example dot org and cc ops dot team at example dot net",
            "Email jane@example.org and cc ops.team@example.net",
        ),
    ],
)
def test_explicit_email_labels_boundaries_and_multiple_addresses(text, expected):
    assert normalize_text(text, code=True, spoken_commands=False) == expected


@pytest.mark.parametrize(
    ("speech", "expected"),
    [
        (
            "Run python export.py double dash period 2026-10",
            "Run python export.py --period 2026-10",
        ),
        ("python export.py dash dash period equals 30", "python export.py --period=30"),
        ("Run python export.py double dash period", "Run python export.py double dash period"),
        ("The double dash period 1999 ended.", "The double dash period 1999 ended."),
    ],
)
def test_spoken_period_flag_needs_a_command_and_a_value(speech, expected):
    assert normalize_text(speech, code=True, spoken_commands=False) == expected
    if "--period" in expected:
        assert normalize_text(speech, code=True) == expected
