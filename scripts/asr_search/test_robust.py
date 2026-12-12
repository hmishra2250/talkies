import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

SPEC = importlib.util.spec_from_file_location("robust_study", Path(__file__).with_name("robust.py"))
R = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(R)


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
        for day, n in [
            ("2026-11-08", 110),
            ("2026-11-01", 50),
            ("2026-10-27", 44),
            ("2026-10-25", 24),
            ("2026-11-06", 15),
        ]
        for i in range(n)
    ]


def test_reserved_groups_disjoint_from_entire_old_day_and_pilot():
    groups, old = R.partitions(rows())
    assert {s: len(v) for s, v in groups.items()} == dict(train=100, dev=24, test=30)
    assert not any(r["cluster"] == "2026-10-27" for v in groups.values() for r in v)
    for key in ("id", "prompt_id", "audio", "reference"):
        assert not {r[key] for r in groups["test"]} & {r[key] for r in old}
    assert groups == R.partitions(list(reversed(rows())))[0]


def test_reserved_duplicate_refs_prevent_false_completion():
    data = rows()
    for r in data:
        if r["cluster"] in ("2026-10-25", "2026-11-06"):
            r["reference"] = "same phrase"
    with pytest.raises(ValueError, match="Insufficient disjoint test"):
        R.partitions(data)


def test_augmentation_scope_and_restore_on_exception():
    p = SimpleNamespace(samples=lambda row: row["x"])
    original = p.samples
    with R.attenuate(p, ids={"yes"}, factor=0.04):
        assert p.samples(dict(id="yes", x=100)) == 4
        assert p.samples(dict(id="no", x=100)) == 100
    assert p.samples is original
    with pytest.raises(RuntimeError), R.attenuate(p, factor=0.04):
        assert p.samples(dict(id="any", x=25)) == 1
        raise RuntimeError()
    assert p.samples is original


def test_critical_tradeoffs_are_counted():
    sc = SimpleNamespace(critical_tokens=lambda s: s.split())
    g = SimpleNamespace(
        classify=lambda token: ("NUM", "value"),
        judge=lambda terms, text: [dict(crit=t in text.split()) for t, c in terms],
    )
    result = R.critical(
        [dict(reference="15"), dict(reference="50")], ["15", "other"], ["bad", "50"], sc, g
    )
    assert result == dict(new_critical_misses=1, critical_recovered=1)


def test_relative_path_rejected_before_loading(tmp_path):
    with pytest.raises(ValueError, match="absolute"):
        R.run(Path("relative"), tmp_path)
