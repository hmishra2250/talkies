"""Only the dedicated consent flag can send this one external English test clip."""

import json
import os
import wave

import pytest

from talkies import assemblyai, benchmark, cli, cloud_comparison, config
from talkies.store import TranscriptStore


@pytest.fixture
def compare(tmp_path, monkeypatch):
    for var in ("HOME", "XDG_RUNTIME_DIR", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(var, str(tmp_path / var))
    monkeypatch.setenv("ASSEMBLYAI_API_KEY", "fake-key")
    monkeypatch.setattr(cli, "_first_run", lambda _: pytest.fail("unexpected setup or daemon"))
    monkeypatch.setattr(assemblyai, "transcribe", lambda *a, **kw: pytest.fail("unexpected send"))
    path = tmp_path / "clip.wav"
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, 48000, 0, "NONE", ""))
        audio.writeframes(b"\0\0" * 4800)
    with path.open("ab") as f:
        f.write(b"private-metadata")
    ref = tmp_path / "reference.txt"
    ref.write_text("One two three.")
    calls = []

    def local(pairs, names, options):
        assert options.offline and options.language == "en"
        assert "ASSEMBLYAI_API_KEY" not in os.environ
        assert pairs[0].reference_text == "One two three."
        calls.append(pairs[0].audio_path.read_bytes())
        return {
            "models": [
                {
                    "actual_model": "local",
                    "status": "ok",
                    "load_seconds": 1,
                    "elapsed_seconds": 0.2,
                    "cases": [{"hypothesis": "one two three"}],
                }
            ]
        }

    monkeypatch.setattr(benchmark, "run_benchmark", local)
    return path, ref, calls, ["compare-cloud", str(path), "--reference", str(ref)]


SEND = "--send-to-assemblyai"


def test_local_only_even_with_key_and_named_cloud_model(compare, capsys):
    path, ref, calls, args = compare
    assert cli.main([*args, "--cloud-model", assemblyai.SYNC]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["local"]["wer"] == 0 and data["local"]["raw_wer"] > 0
    assert "text" not in data["local"] and data["cloud"] is None
    assert len(calls) == 1 and b"private-metadata" not in calls[0]
    assert "ASSEMBLYAI_API_KEY" in os.environ
    with pytest.raises(SystemExit):
        cli.main([*args, "--send"])


@pytest.mark.parametrize("model", assemblyai.MODELS)
def test_scored_side_by_side_on_same_samples_no_metadata_or_reference(
    compare, model, monkeypatch, capsys
):
    _, _, calls, args = compare

    def cloud(data, *, key, model):
        assert key == "fake-key" and calls == [data] and b"private-metadata" not in data
        return assemblyai.Result(
            "One two.", model, "deleted" if model == assemblyai.ASYNC else "not_applicable", 2
        )

    monkeypatch.setattr(assemblyai, "transcribe", cloud)
    assert cli.main([*args, "--cloud-model", model, SEND, "--show-text"]) == 0
    captured = capsys.readouterr()
    assert "fake-key" not in captured.out + captured.err
    report = json.loads(captured.out)
    assert report["audio_seconds"] == 0.1
    assert report["cloud"]["model"] == model and report["cloud"]["wer"] == pytest.approx(1 / 3)
    assert report["cloud"]["request_and_cleanup_seconds"] == 2
    assert report["local"]["recognition_seconds"] == 0.2
    assert report["cloud"]["text"] == "One two."


@pytest.mark.parametrize(
    "case",
    [
        "config",
        "key",
        "long",
        "empty",
        "truncated",
        "hardlink",
        "symlink",
        "internal",
        "history",
        "voices",
        "db",
        "damaged",
    ],
)
def test_never_sends_or_runs_an_engine_with_unsafe_inputs(
    compare, tmp_path, monkeypatch, case, capsys
):
    path, ref, calls, args = compare
    if case == "config":
        config.save_setting("behavior", "never_send", True)
    elif case == "key":
        monkeypatch.delenv("ASSEMBLYAI_API_KEY")
    elif case == "long":
        ref.write_bytes(b"one" + b" " * 32000)
    elif case == "empty":
        ref.write_text("...!")
    elif case == "truncated":
        path.write_bytes(path.read_bytes()[:60])
    elif case == "hardlink":
        (tmp_path / "other.wav").hardlink_to(path)
    elif case == "symlink":
        path.symlink_to(path.rename(tmp_path / "source.wav"))
    elif case == "internal":
        config.data_dir().mkdir(parents=True)
        args[1] = str(path.rename(config.data_dir() / "speech.wav"))
    elif case in {"history", "voices"}:
        TranscriptStore().save(
            mode="meeting",
            text="private",
            raw_text="private",
            note_path=None,
            audio_path=path if case == "history" else None,
            metadata={"private": True, "voices_audio": str(path) if case == "voices" else None},
        )
    elif case == "db":
        config.state_dir().mkdir(parents=True)
        (config.state_dir() / "history.sqlite3").write_bytes(b"broken")
    else:
        config.config_dir().mkdir(parents=True)
        (config.config_dir() / "config.toml").write_text("not valid =")
    assert cli.main([*args, SEND]) == 1
    assert not calls and "fake-key" not in capsys.readouterr().err


def test_failed_local_model_does_not_automatically_send(compare, monkeypatch, capsys):
    *_, args = compare
    monkeypatch.setattr(
        benchmark, "run_benchmark", lambda *_: {"models": [{"status": "failed", "error": "secret"}]}
    )
    assert cli.main([*args, SEND]) == 1
    assert "secret" not in capsys.readouterr().err


def test_changed_privacy_while_scoring_blocks_transfer(compare, monkeypatch):
    *_, args = compare
    monkeypatch.setattr(
        cloud_comparison, "_local", lambda *_: config.save_setting("behavior", "never_send", True)
    )
    monkeypatch.setattr(
        assemblyai, "transcribe", lambda *a, **kw: assemblyai.outbound.check(assemblyai.TRIP)
    )
    assert cli.main([*args, SEND]) == 1


@pytest.mark.parametrize("error", [True, False])
def test_surfaces_failed_cloud_cleanup_even_when_words_returned(
    compare, monkeypatch, capsys, error
):
    *_, args = compare

    def remote(*a, **kw):
        if error:
            raise assemblyai.Error("timeout", cleanup="delete_failed", remote_id="known-id")
        return assemblyai.Result(
            "private cloud text", assemblyai.ASYNC, "delete_failed", 2, "known-id"
        )

    monkeypatch.setattr(assemblyai, "transcribe", remote)
    assert cli.main([*args, SEND]) == 1
    output = capsys.readouterr()
    assert "known-id" in output.err and "unconfirmed" in output.err
    assert "private cloud text" not in output.out + output.err
