import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import batch
import confirm
from search import measure, reasons


def test_completeness_and_blank_output(tmp_path):
    f = tmp_path / "rows"
    rows = [dict(id="a", text="", arm="v3", status="ok", elapsed_s=0.2)]
    summary = dict(summary=dict(arm="v3", status="ok", cases=1, failures=0, resumed_rows=0))
    f.write_text("\n".join(map(json.dumps, [*rows, summary])))
    assert batch.checked(f, "v3", ["a"])[0][0]["text"] == ""
    for ids in (["b"], ["a", "a"], []):
        with pytest.raises(ValueError):
            batch.checked(f, "v3", ids)
    rows[0]["status"] = "failed"
    f.write_text("\n".join(map(json.dumps, [*rows, summary])))
    with pytest.raises(ValueError):
        batch.checked(f, "v3", ["a"])


def test_critical_misses_do_not_cancel_each_other():
    inputs = [dict(reference=t, duration=2, slice="C") for t in ("Do not go.", "Use 15.", "Yes.")]
    control = [("Do not go.", 50), ("Use 50.", 100), ("Yes.", 50)]
    proposal = [("Do go.", 50), ("Use 15.", 100), ("", 50)]
    b = measure(inputs, control, control, "off")
    v = measure(inputs, control, proposal, "off")
    assert v["new_critical"] == 1 and v["new_blank"] == 1
    assert {"critical", "blank"} <= set(reasons(v, b))
    assert "critical" in confirm.blockers(v, b)


def test_silence_scored_separately():
    inputs = [dict(reference="", duration=2, slice="silence")] * 2
    control = [("noise", 10), ("", 10)]
    trial = [("", 10), ("noise", 10)]
    b = measure(inputs, control, control, "off", True)
    v = measure(inputs, control, trial, "off", True)
    assert v["wer"] is None and v["new_false_speech"] == v["false_speech"] == 1
    assert confirm.blockers(v, b) == ["silent clips"]


def test_acoustic_replacement_not_charged_as_vocab_gain():
    rows = [dict(reference="GitHub", slice="V", terms=["GitHub"], duration=2)]
    a = measure(rows, [("Get hub", 10)], [("GitHub", 10)], "off")
    assert a["gained"] == 1 and a["unsupported"] == a["lost"] == 0


def test_gate_avoids_silence_and_loud_inputs():
    import numpy as np

    assert not confirm.quiet(np.zeros(3200))
    assert not confirm.quiet(np.full(3200, 0.03))
    y = np.r_[np.zeros(1600), np.full(1600, 0.03)]
    assert confirm.quiet(y)
    assert not confirm.quiet(10 * y)
    assert not confirm.quiet(0.01 * y)
