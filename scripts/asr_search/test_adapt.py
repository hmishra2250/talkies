import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

SPEC = importlib.util.spec_from_file_location("adapt_study", Path(__file__).with_name("adapt.py"))
A = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(A)


def rows():
    return [
        dict(
            id=f"{day}-{i}",
            cluster=day,
            prompt_id=f"p{day}{i}",
            reference=f"{day} word {i}",
            audio=f"/{day}/{i}",
            label="public",
            language="en",
            duration=3,
            source="danielrosehill/Tech-Sentences@2031b9db data/train-one.parquet",
        )
        for day, n in [("one", 50), ("two", 40), ("three", 30)]
        for i in range(n)
    ]


def test_splits_are_disjoint_and_deterministic():
    parts = A.partitions(rows())
    assert {s: len(v) for s, v in parts.items()} == dict(train=40, dev=10, test=20)
    assert parts == A.partitions(list(reversed(rows())))
    days = [{r["cluster"] for r in v} for v in parts.values()]
    assert all(not a & b for i, a in enumerate(days) for b in days[i + 1 :])


def test_duplicates_and_nonpublic_rejected():
    data = rows()
    for r in data:
        r["reference"] = "same"
    with pytest.raises(ValueError):
        A.partitions(data)
    data = rows()
    for r in data:
        r["label"] = "owner"
    with pytest.raises(ValueError):
        A.partitions(data)


def test_normalized_metrics_count_term_tradeoff():
    def words(t):
        return t.casefold().split()

    def counts(a, b):
        return (sum(x != y for x, y in zip(a, b, strict=False)) + abs(len(a) - len(b)), len(a))

    scorer = SimpleNamespace(
        norm_words=words, counts=counts, term_present=lambda t, h, case: t in h.split()
    )
    data = [
        dict(reference="Alpha", target_terms=["Alpha"]),
        dict(reference="Beta", target_terms=["Beta"]),
    ]
    stats = A.statistics(data, ["Alpha", "Other"], ["Wrong", "Beta"], scorer)
    assert stats["terms_gained"] == stats["terms_lost"] == 1
    assert stats["delta_pp"] == 0
    assert stats["better_clips"] == stats["worse_clips"] == 1
    assert len(stats["paired_ci95"]) == 2


def test_absolute_paths_fail_before_model_loading(tmp_path):
    with pytest.raises(ValueError, match="Absolute"):
        A.run(Path("relative"), tmp_path)
