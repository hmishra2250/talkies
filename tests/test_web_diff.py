"""The History page's word diff, run in Node where it is installed."""

import json
import re
import shutil
import subprocess

import pytest

from talkies import dashboard


def _function(source: str, name: str) -> str:
    start = source.index(f"function {name}(")
    end = source.index("\n}\n", start) + 2
    return source[start:end]


def _word_diff(raw: str, text: str, options: dict | None = None) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed")
    source = (dashboard.WEB_ROOT / "app.js").read_text(encoding="utf-8")
    script = (
        _function(source, "esc")
        + _function(source, "wordDiff")
        + f"console.log(JSON.stringify(wordDiff({json.dumps(raw)}, {json.dumps(text)}, "
        + f"{json.dumps(options or {})})));"
    )
    output = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    return json.loads(output.stdout)


def test_compare_sees_words_only_added_or_only_left_out() -> None:
    added = _word_diff("Approve payment", "Do not approve payment", {"removed": True})
    assert added["changed"] and added["pairs"] == []  # nothing replaced, still different
    assert '<mark class="fix">Do not</mark>' in added["html"]
    left_out = _word_diff("Do not approve payment", "Approve payment", {"removed": True})
    assert left_out["changed"] and '<del class="fix">Do not</del>' in left_out["html"]
    assert not _word_diff("Approve payment.", "approve payment", {"removed": True})["changed"]
    # History's own diff (what was heard against what was written) shows no struck words.
    assert "<del" not in _word_diff("Do not approve payment", "Approve payment")["html"]


def test_compare_card_decides_sameness_on_any_change() -> None:
    source = (dashboard.WEB_ROOT / "app.js").read_text(encoding="utf-8")
    card = _function(source, "compareCard")
    assert re.search(r"const same = diff && !diff\.changed;", card)
