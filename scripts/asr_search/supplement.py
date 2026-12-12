"""Post-selection warning counts. Does not alter frozen decisions or access new audio."""

from collections import Counter

import confirm
from batch import BASES, EXP, ROOT, batch, owner, r
from search import RULES

SOURCE = EXP / "asr-next/critical/critical.py"
AUDIT = r.load_module("search_supplemental", SOURCE)


def compare(rows, baseline, trial, rule):
    added, cleared = Counter(), Counter()
    warned = resolved = 0
    for row, (before, _), (candidate, _) in zip(rows, baseline, trial, strict=True):
        if row["slice"] == "silence":
            continue
        ref = row["reference"]
        old = set(AUDIT.check(ref, before))
        new = set(AUDIT.check(ref, RULES[rule](candidate)))
        added.update(new - old)
        cleared.update(old - new)
        warned += bool(new - old)
        resolved += bool(old - new)
    return dict(
        lines_with_added_categories=warned,
        added=dict(added),
        lines_with_cleared_categories=resolved,
        cleared=dict(cleared),
    )


def audit():
    result = {
        "scope": "post-selection warnings only, no reranking",
        "audit_sha256": r.digest(SOURCE),
    }
    choices = r.read_json(ROOT / "selection.json")["finalists"]
    for stage, rows in (("development", owner()), ("public", confirm.public_cases())):
        result[stage] = {}
        for base in BASES:
            chosen = choices[base]
            r.require(chosen["engine"] == base, "Expected same-engine finalist")
            receipt = r.read_json(ROOT / f"{stage}-{base}" / "receipt.json")
            table, _ = batch(stage, base, receipt["identity"]["profiles"], rows)
            result[stage][base] = compare(
                rows, table["raw"], table[chosen["audio"]], chosen["rule"]
            )
    return result
