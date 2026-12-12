"""Fixed offline vocabulary treatments for development search.

The 40-word glossary is Run 14's existing enriched glossary, so results with it
remain development results. Expanded terms come from an explicit product-name
allowlist found in public project documentation at commit 41a902a, dated before
Run 14. No evaluation text, recognition output, personal dictionary or inferred
aliases enter the vocabulary. Expansion cannot establish a user's intended words.

``shipped`` and ``guard`` reproduce their existing policies, including known false
replacements. New policies protect quoted literals, digit-bearing tokens, paths,
flags and other code-like spans. ``case`` changes case only. ``exact`` additionally
joins capitalized words with identical letters, without approximate matching.
The expanded guard requires a 0.1 similarity margin for approximate names and is experimental.
"""

from __future__ import annotations

import hashlib
import importlib.util
import re
import subprocess
import sys
from collections.abc import Callable
from difflib import SequenceMatcher
from pathlib import Path

BASE_REVISION = "41a902a9e9599279a754ce7a6750b948021e98ea"
DOCUMENTS = ("README.md", "docs/guide.md", "docs/architecture.md", "docs/mcp.md")
PROJECT_NAMES = frozenset(
    [
        "Talkies",
        "NVIDIA",
        "Parakeet",
        "Whisper",
        "PostgreSQL",
        "TypeScript",
        "Kubernetes",
        "GitHub",
        "JavaScript",
        "Python",
        "AppKit",
        "PyAV",
        "FFmpeg",
        "GNOME",
        "Wayland",
        "Xorg",
        "Ubuntu",
        "Debian",
        "Ollama",
        "OpenAI",
        "WebKit",
        "CoreAudio",
        "SQLite",
        "HuggingFace",
    ]
)
TOKEN = re.compile(r"[^\W\d_]+", re.UNICODE)
LITERAL = re.compile(
    r"`[^`\n]*`|\"[^\"\n]*\"|'[^'\n]*'|"
    r"(?<!\w)(?:--?[\w-]+(?:=[^\s]+)?|(?:[./~][\w.-]+)+(?:/[\w.-]+)*|"
    r"[\w.+-]*\d[\w.+-]*|[\w.+-]+(?:[._=/][\w.+/-]+)+)"
)


def _words(path: Path) -> tuple[str, ...]:
    words = tuple(path.read_text(encoding="utf-8").split())
    if len(words) != 40 or len(set(words)) != 40:
        raise ValueError("Expected the existing 40-term Run 14 vocabulary")
    return words


def expanded_terms(repo: Path) -> tuple[str, ...]:
    """Read only named pre-study documentation from a fixed Git commit."""
    content = "\n".join(
        subprocess.check_output(
            ["git", "-C", str(repo), "show", f"{BASE_REVISION}:{name}"], text=True
        )
        for name in DOCUMENTS
    )
    seen = set(re.findall(r"[A-Za-z]+", content))
    return tuple(sorted(PROJECT_NAMES & seen))


def provenance(exp: Path, repo: Path) -> dict:
    """Small public manifest for reports. Paths and user vocabulary are omitted."""
    guard = exp / "run14-vocab/harness/vocab_guarded.py"
    dictionary = Path("/usr/share/dict/words")
    return {
        "base_revision": BASE_REVISION,
        "documents": list(DOCUMENTS),
        "existing_vocabulary_sha256": hashlib.sha256(
            (exp / "run14-vocab/vocabulary.txt").read_bytes()
        ).hexdigest(),
        "guard_sha256": hashlib.sha256(guard.read_bytes()).hexdigest(),
        "system_word_list_sha256": (
            hashlib.sha256(dictionary.read_bytes()).hexdigest() if dictionary.is_file() else None
        ),
        "expanded_terms": list(expanded_terms(repo)),
        "scope": "development glossary enriched for previous errors; no independent outcome",
    }


def _protected(text: str, proposal: str) -> bool:
    spans = [(m.start(), m.end()) for m in LITERAL.finditer(text)]
    for operation, start, end, _, _ in SequenceMatcher(
        None, text, proposal, autojunk=False
    ).get_opcodes():
        if operation == "equal":
            continue
        if any((start < b and end > a) or (start == end and a <= start <= b) for a, b in spans):
            return False
    return True


def protect(rule: Callable[[str], str]) -> Callable[[str], str]:
    """Refuse the entire proposed edit if a literal span would change."""

    def apply(text: str) -> str:
        proposal = rule(text)
        return proposal if _protected(text, proposal) else text

    return apply


def exact_rule(words: tuple[str, ...], *, joins: bool = False) -> Callable[[str], str]:
    """Unambiguous alphabetic matches only, without fuzzy names or version aliases."""
    targets: dict[str, set[str]] = {}
    for term in sorted(set(words)):
        if term.isalpha():
            targets.setdefault(term.casefold(), set()).add(term)
    canonical = {key: next(iter(values)) for key, values in targets.items() if len(values) == 1}

    def apply(text: str) -> str:
        tokens = list(TOKEN.finditer(text))
        replacements = []
        i = 0
        while i < len(tokens):
            for size in (3, 2, 1) if joins else (1,):
                group = tokens[i : i + size]
                if len(group) != size:
                    continue
                start, end = group[0].start(), group[-1].end()
                if any(
                    not re.fullmatch(r"[ -]", text[a.end() : b.start()])
                    for a, b in zip(group, group[1:], strict=False)
                ):
                    continue
                # Do not capitalize lowercase words that may be commands or ordinary speech.
                if any(not token.group()[0].isupper() for token in group):
                    continue
                heard = "".join(token.group() for token in group)
                target = canonical.get(heard.casefold())
                if target and target != text[start:end]:
                    replacements.append((start, end, target))
                    i += size
                    break
            else:
                i += 1
                continue
        for start, end, target in reversed(replacements):
            text = text[:start] + target + text[end:]
        return text

    return protect(apply)


def unambiguous(rule: Callable[[str], str], words: tuple[str, ...]) -> Callable[[str], str]:
    """Refuse fuzzy replacements when two eligible names score almost equally."""
    names = tuple(sorted({w for w in words if w.isalpha() and w[:1].isupper() and not w.isupper()}))

    def apply(text: str) -> str:
        proposal = rule(text)
        before, after = list(TOKEN.finditer(text)), list(TOKEN.finditer(proposal))
        old = [m.group() for m in before]
        new = [m.group() for m in after]
        for operation, start, end, a, b in SequenceMatcher(
            None, old, new, autojunk=False
        ).get_opcodes():
            if operation == "equal":
                continue
            source, target = "".join(old[start:end]), "".join(new[a:b])
            if source.casefold() == target.casefold():
                continue
            # The original policy's fuzzy replacement operates on one alphabetic name.
            if end - start != 1 or b - a != 1:
                return text
            scores = sorted(
                (
                    SequenceMatcher(None, source.casefold(), name.casefold()).ratio()
                    for name in names
                    if abs(len(name) - len(source)) <= 1
                ),
                reverse=True,
            )
            if not scores or scores[0] < 0.8 or (len(scores) > 1 and scores[0] - scores[1] < 0.1):
                return text
        return proposal

    return protect(apply)


def build(exp: Path, repo: Path) -> dict[str, Callable[[str], str]]:
    """Build eight fixed treatments without touching recordings or app settings."""
    sys.path.insert(0, str(repo / "src"))
    from talkies.text import apply_vocabulary

    path = exp / "run14-vocab/harness/vocab_guarded.py"
    spec = importlib.util.spec_from_file_location("asr_search_frozen_guard", path)
    if spec is None or spec.loader is None:
        raise ValueError("Frozen guard unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    original = _words(exp / "run14-vocab/vocabulary.txt")
    expanded = tuple(sorted(set(original) | set(expanded_terms(repo))))
    return {
        "off": lambda text: text,
        "shipped": lambda text: apply_vocabulary(text, original),
        "guard": lambda text: module.apply_vocabulary_guarded(text, original),
        "case": exact_rule(original),
        "exact": exact_rule(original, joins=True),
        "expanded_case": exact_rule(expanded),
        "expanded_exact": exact_rule(expanded, joins=True),
        "expanded_guard": unambiguous(
            lambda text: module.apply_vocabulary_guarded(text, expanded), expanded
        ),
    }
