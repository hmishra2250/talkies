import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SPEC = importlib.util.spec_from_file_location(
    "search_decoder", Path(__file__).with_name("decoder.py")
)
D = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(D)


def runtime():
    def recognise(samples, *, words=False, careful=False):
        return {"samples": samples, "words": words, "careful": careful}

    class Nano:
        def __init__(self):
            self.identity = {"runtime": "fake"}
            self.model = SimpleNamespace(generate=lambda *a, **kw: None)

    class Arm:
        def __init__(self, name):
            self.identity = {"arm": name}
            self.v3 = SimpleNamespace(engine=SimpleNamespace(_recognise=recognise))

    class Candidate(Arm):
        def __init__(self, name):
            super().__init__(name)
            self.label = name
            self.nano = Nano()

    return SimpleNamespace(
        Candidate=Candidate,
        R=SimpleNamespace(
            MAC=True,
            NanoMLX=Nano,
            Arm=Arm,
            nano_format=SimpleNamespace(format_text=lambda text: (text.upper(), ["formatted"])),
            base=SimpleNamespace(ARMS={"v3": "baseline-v3", "nano-c2": "baseline-c2"}),
        ),
    )


def test_registration_preserves_baselines_and_closure_names():
    module = runtime()
    D.register(module)
    assert module.R.base.ARMS["v3"] == "baseline-v3"
    assert module.R.base.ARMS["nano-c2"] == "baseline-c2"
    assert set(module.R.base.ARMS) == set(D.ENGINES)
    for name in D.NANO_SETTINGS:
        assert module.R.base.ARMS[name]().identity["arm"] == name


@pytest.mark.parametrize("name", D.NANO_SETTINGS)
def test_supported_modes_forwarded_and_formatter_bypassed(monkeypatch, name):
    module = runtime()
    arm = D.nano_variant(module, name)
    calls = []
    arm.nano.model.generate = lambda samples, **kw: (
        calls.append((samples, kw)) or SimpleNamespace(text=" heard ")
    )
    monkeypatch.setattr(D.importlib, "import_module", lambda _: SimpleNamespace(array=lambda x: x))
    assert arm.nano.call([0.1]) == "heard"
    assert calls == [
        (
            [0.1],
            {
                "language": "en",
                "transcript_mode": D.NANO_SETTINGS[name]["transcript_mode"],
                "max_tokens": 1024,
            },
        )
    ]
    result = module.R.nano_format.format_text("speech")
    assert result == (
        ("SPEECH", ["formatted"]) if D.NANO_SETTINGS[name]["formatter"] else ("speech", [])
    )
    assert arm.nano.identity["max_tokens"] == 1024


def test_beam_uses_existing_careful_recognition_for_every_piece():
    module = runtime()
    arm = D.beam_variant(module)
    assert arm.v3.engine._recognise([1], words=True) == {
        "samples": [1],
        "words": True,
        "careful": True,
    }
    assert arm.identity["search_settings"]["beam_size"] == 5


def test_variants_fail_when_runtime_cannot_support_them():
    module = runtime()
    module.R.MAC = False
    with pytest.raises(ValueError):
        D.nano_variant(module, "nano-clean")
    with pytest.raises(ValueError):
        D.beam_variant(module)


@pytest.mark.parametrize("problem", ["duplicate", "relative", "missing", "zero", "nan", "bool"])
def test_input_completeness(tmp_path, problem):
    audio = tmp_path / "take.wav"
    audio.write_bytes(b"fixture")
    row = {"id": "a", "audio": str(audio), "duration": 1}
    cases = [row]
    if problem == "duplicate":
        cases.append(row)
    elif problem == "relative":
        row["audio"] = "take.wav"
    elif problem == "missing":
        row["audio"] = str(tmp_path / "absent.wav")
    else:
        row["duration"] = {"zero": 0, "nan": float("nan"), "bool": True}[problem]
    path = tmp_path / "cases.jsonl"
    path.write_text("\n".join(map(json.dumps, cases)))
    with pytest.raises(ValueError):
        D.validate_cases(path)


def test_cli_runs_native_schema_and_preserves_environment_isolation(tmp_path, monkeypatch):
    exp = tmp_path / "experiments"
    harness = exp / "run13-nano-c2/harness"
    harness.mkdir(parents=True)
    (harness / "run13_arm.py").write_text("fixture source")
    audio = tmp_path / "take.wav"
    audio.write_bytes(b"fixture")
    cases, output = tmp_path / "cases.jsonl", tmp_path / "out.jsonl"
    cases.write_text(json.dumps({"id": "a", "audio": str(audio), "duration": 1}) + "\n")
    module = runtime()
    seen = []

    def main():
        seen.append(sys.argv.copy())
        records = [
            {"id": "a", "arm": "v3", "text": "fixture", "status": "ok", "elapsed_s": 0.1},
            {
                "summary": {
                    "arm": "v3",
                    "cases": 1,
                    "failures": 0,
                    "status": "ok",
                    "identity": {"test": True},
                }
            },
        ]
        output.write_text("\n".join(map(json.dumps, records)) + "\n")
        return 0

    module.R.base.main = main
    monkeypatch.setattr(D.os, "environ", dict(D.os.environ))
    monkeypatch.setenv("RUN11_INJECT", "/not/a/real/injection")
    monkeypatch.setenv("RUN11_NANO_PATH", "/not/a/model")
    monkeypatch.setenv("TALKIES_EXPERIMENTAL_V3_PCMM", "/not/a/model")
    monkeypatch.setattr(D.importlib, "import_module", lambda _: module)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    monkeypatch.setattr(sys, "argv", sys.argv.copy())
    assert D.main([str(exp), "v3", str(cases), str(output), "--timing"]) == 0
    assert seen[0][1:] == ["v3", str(cases), str(output), "--timing"]
    records = [json.loads(row) for row in output.read_text().splitlines()]
    assert records[0]["text"] == "fixture" and records[0]["elapsed_s"] == 0.1
    assert records[-1]["summary"]["identity"] == {"test": True}
    assert len(records[-1]["summary"]["search_harness"]["sha256"]) == 64
    assert D.os.environ["HF_HUB_OFFLINE"] == "1"
    assert D.os.environ["TRANSFORMERS_OFFLINE"] == "1"
    assert "RUN11_INJECT" not in D.os.environ
    assert "RUN11_NANO_PATH" not in D.os.environ
    assert "TALKIES_EXPERIMENTAL_V3_PCMM" not in D.os.environ
    with pytest.raises(SystemExit):
        D.main([str(exp), "v3", str(cases), str(output)])
