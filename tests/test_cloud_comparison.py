"""Only the dedicated consent flag can send this one external English test clip."""

import json
import os
import wave
from types import SimpleNamespace

import pytest

from talkies import assemblyai, benchmark, cli, cloud_comparison, config
from talkies.store import TranscriptStore

KEYS = {
    "ASSEMBLYAI_API_KEY": "fake-key",
    "CLOUDFLARE_API_TOKEN": "fake-cloudflare-token",
    "CLOUDFLARE_ACCOUNT_ID": "a" * 32,
    "GROQ_API_KEY": "fake-groq-key",
}
WHISPER = "@cf/openai/whisper"
TURBO = "@cf/openai/whisper-large-v3-turbo"
GROQ = "whisper-large-v3-turbo"
VTT = "WEBVTT\n\n00:00.000 --> 00:00.100\nOne two three.\n"


@pytest.fixture
def compare(tmp_path, monkeypatch):
    for var in ("HOME", "XDG_RUNTIME_DIR", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(var, str(tmp_path / var))
    for key, value in KEYS.items():
        monkeypatch.setenv(key, value)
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
        assert not KEYS.keys() & os.environ.keys()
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


@pytest.mark.parametrize("change", ["replace", "hardlink", "edit"])
def test_file_changed_during_recognition_requires_a_new_choice(
    compare, monkeypatch, speech_remote, change, capsys
):
    path, _, _, args = compare
    recognize = cloud_comparison._local

    def change_file(*a):
        result = recognize(*a)
        other = path.with_name("other.wav")
        if change == "replace":
            other.write_bytes(path.read_bytes())
            other.replace(path)
        elif change == "hardlink":
            other.hardlink_to(path)
        else:
            with path.open("ab") as audio:
                audio.write(b"edited")
        return result

    monkeypatch.setattr(cloud_comparison, "_local", change_file)
    assert cli.main([*args, "--send-to-cloudflare"]) == 1
    assert not speech_remote
    assert "changed" in capsys.readouterr().err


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


@pytest.fixture
def speech_remote(monkeypatch):
    from talkies import speech_api

    calls = []

    def remote(wav, *, model, key, account_id=""):
        assert b"private-metadata" not in wav
        assert b"One two three." not in wav
        calls.append((wav, model, key, account_id))
        return SimpleNamespace(text="One two three.", model=model, seconds=0.25, vtt=VTT)

    monkeypatch.setattr(speech_api, "transcribe", remote)
    return calls


@pytest.mark.parametrize("model", [WHISPER, TURBO, GROQ])
def test_naming_a_provider_model_does_not_authorize_transfer(compare, speech_remote, model, capsys):
    *_, args = compare
    assert cli.main([*args, "--cloud-model", model]) == 0
    assert json.loads(capsys.readouterr().out)["cloud"] is None
    assert speech_remote == []
    assert all(os.environ[key] == value for key, value in KEYS.items())


@pytest.mark.parametrize(
    ("flag", "model", "key", "account"),
    [
        (
            "--send-to-cloudflare",
            WHISPER,
            KEYS["CLOUDFLARE_API_TOKEN"],
            KEYS["CLOUDFLARE_ACCOUNT_ID"],
        ),
        (
            "--send-to-cloudflare",
            TURBO,
            KEYS["CLOUDFLARE_API_TOKEN"],
            KEYS["CLOUDFLARE_ACCOUNT_ID"],
        ),
        ("--send-to-groq", GROQ, KEYS["GROQ_API_KEY"], ""),
    ],
)
def test_provider_comparison_scores_the_same_snapshot_and_restores_credentials(
    compare, speech_remote, flag, model, key, account, capsys
):
    _, _, local, args = compare
    assert cli.main([*args, flag, "--cloud-model", model, "--show-text"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["cloud"]["model"] == model
    assert report["cloud"]["text"] == "One two three."
    assert report["cloud"]["wer"] == 0
    assert speech_remote == [(local[0], model, key, account)]
    assert all(os.environ[name] == value for name, value in KEYS.items())


@pytest.mark.parametrize("command", ["compare-cloud", "transcribe-cloud"])
@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("--send-to-assemblyai", "--send-to-cloudflare"),
        ("--send-to-assemblyai", "--send-to-groq"),
        ("--send-to-cloudflare", "--send-to-groq"),
    ],
)
def test_one_request_cannot_authorize_multiple_providers(
    compare, speech_remote, command, first, second
):
    path, _, local, args = compare
    actual = args if command == "compare-cloud" else [command, str(path)]
    with pytest.raises(SystemExit):
        cli.main([*actual, first, second])
    assert local == [] and speech_remote == []


@pytest.mark.parametrize("command", ["compare-cloud", "transcribe-cloud"])
@pytest.mark.parametrize(
    ("flag", "model"),
    [
        ("--send-to-cloudflare", GROQ),
        ("--send-to-groq", WHISPER),
        ("--send-to-assemblyai", TURBO),
    ],
)
def test_a_model_cannot_be_sent_to_a_different_provider(
    compare, speech_remote, command, flag, model
):
    path, _, local, args = compare
    actual = args if command == "compare-cloud" else [command, str(path)]
    assert cli.main([*actual, flag, "--cloud-model", model]) != 0
    assert local == [] and speech_remote == []


@pytest.mark.parametrize("flag", ["--send-to-cloudflare", "--send-to-groq"])
def test_transcribe_cloud_prints_plain_text_without_a_local_model(
    compare, speech_remote, flag, capsys
):
    path, _, local, _ = compare
    assert cli.main(["transcribe-cloud", str(path), flag]) == 0
    assert capsys.readouterr().out == "One two three.\n"
    assert len(speech_remote) == 1 and local == []
    assert speech_remote[0][1] == (WHISPER if flag == "--send-to-cloudflare" else GROQ)


def test_transcribe_cloud_requires_the_full_send_flag(compare, speech_remote):
    path, _, local, _ = compare
    for flags in ([], ["--send"], ["--send-to-cloud"]):
        with pytest.raises(SystemExit):
            cli.main(["transcribe-cloud", str(path), *flags])
    assert speech_remote == [] and local == []


def test_transcribe_cloud_json_contains_recognized_words_and_model(compare, speech_remote, capsys):
    path, _, local, _ = compare
    assert (
        cli.main(["transcribe-cloud", str(path), "--send-to-cloudflare", "--format", "json"]) == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["model"] == WHISPER and report["text"] == "One two three."
    assert local == [] and len(speech_remote) == 1


def test_transcribe_cloud_can_return_the_providers_vtt(compare, speech_remote, capsys):
    path, _, local, _ = compare
    assert cli.main(["transcribe-cloud", str(path), "--send-to-cloudflare", "--format", "vtt"]) == 0
    assert capsys.readouterr().out == VTT
    assert local == [] and len(speech_remote) == 1


@pytest.mark.parametrize("flag", ["--send-to-assemblyai", "--send-to-groq"])
def test_subtitle_requests_for_unsupported_providers_fail_before_upload(
    compare, speech_remote, flag
):
    path, _, local, _ = compare
    assert cli.main(["transcribe-cloud", str(path), flag, "--format", "vtt"]) != 0
    assert local == [] and speech_remote == []


def test_missing_provider_vtt_is_an_error_without_made_up_timestamps(
    compare, speech_remote, monkeypatch, capsys
):
    from talkies import speech_api

    path, _, _, _ = compare
    monkeypatch.setattr(
        speech_api,
        "transcribe",
        lambda *a, **kw: SimpleNamespace(text="One two three.", model=WHISPER, seconds=1, vtt=None),
    )
    assert cli.main(["transcribe-cloud", str(path), "--send-to-cloudflare", "--format", "vtt"]) != 0
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("command", ["compare-cloud", "transcribe-cloud"])
@pytest.mark.parametrize("flag", ["--send-to-cloudflare", "--send-to-groq"])
def test_never_send_blocks_each_new_provider_before_audio_is_read(
    compare, speech_remote, monkeypatch, command, flag
):
    path, _, local, args = compare
    config.save_setting("behavior", "never_send", True)
    monkeypatch.setattr(cloud_comparison, "_clip", lambda *_: pytest.fail("read blocked audio"))
    actual = args if command == "compare-cloud" else [command, str(path)]
    assert cli.main([*actual, flag]) != 0
    assert local == [] and speech_remote == []


@pytest.mark.parametrize("command", ["compare-cloud", "transcribe-cloud"])
@pytest.mark.parametrize(
    ("flag", "missing"),
    [
        ("--send-to-cloudflare", "CLOUDFLARE_API_TOKEN"),
        ("--send-to-cloudflare", "CLOUDFLARE_ACCOUNT_ID"),
        ("--send-to-groq", "GROQ_API_KEY"),
    ],
)
def test_missing_provider_credentials_do_not_start_recognition_or_upload(
    compare, speech_remote, monkeypatch, command, flag, missing, capsys
):
    path, _, local, args = compare
    monkeypatch.delenv(missing)
    actual = args if command == "compare-cloud" else [command, str(path)]
    assert cli.main([*actual, flag]) != 0
    assert local == [] and speech_remote == []
    output = capsys.readouterr()
    assert not any(value in output.out + output.err for value in KEYS.values())
    assert missing not in os.environ
    assert all(os.environ[key] == value for key, value in KEYS.items() if key != missing)


@pytest.mark.parametrize("flag", ["--send-to-cloudflare", "--send-to-groq"])
def test_transcribe_cloud_refuses_a_private_history_recording(compare, speech_remote, flag):
    path, _, local, _ = compare
    TranscriptStore().save(
        mode="meeting",
        text="private",
        raw_text="private",
        note_path=None,
        audio_path=path,
        metadata={"private": True},
    )
    assert cli.main(["transcribe-cloud", str(path), flag]) != 0
    assert local == [] and speech_remote == []


@pytest.mark.parametrize("flag", ["--send-to-cloudflare", "--send-to-groq"])
def test_local_failure_restores_all_keys_without_upload(compare, speech_remote, monkeypatch, flag):
    *_, args = compare
    monkeypatch.setattr(
        benchmark, "run_benchmark", lambda *_: {"models": [{"status": "failed", "error": "secret"}]}
    )
    assert cli.main([*args, flag]) != 0
    assert speech_remote == []
    assert all(os.environ[key] == value for key, value in KEYS.items())


@pytest.mark.parametrize("flag", ["--send-to-cloudflare", "--send-to-groq"])
def test_recording_imported_during_comparison_is_not_sent(
    compare, speech_remote, monkeypatch, flag
):
    path, _, _, args = compare
    old_local = cloud_comparison._local

    def import_then_recognize(*a):
        result = old_local(*a)
        TranscriptStore().save(
            mode="meeting",
            text="now private",
            raw_text="now private",
            note_path=None,
            audio_path=path,
            metadata={"private": True},
        )
        return result

    monkeypatch.setattr(cloud_comparison, "_local", import_then_recognize)
    assert cli.main([*args, flag]) != 0
    assert speech_remote == []


@pytest.mark.parametrize("flag", ["--send-to-cloudflare", "--send-to-groq"])
@pytest.mark.parametrize("unsafe", ["hardlink", "symlink", "internal", "truncated"])
def test_transcribe_cloud_refuses_unsafe_files_before_transfer(
    compare, speech_remote, tmp_path, unsafe, flag
):
    path, _, local, _ = compare
    if unsafe == "hardlink":
        (tmp_path / "alias.wav").hardlink_to(path)
    elif unsafe == "symlink":
        path.symlink_to(path.rename(tmp_path / "original.wav"))
    elif unsafe == "internal":
        config.data_dir().mkdir(parents=True)
        path = path.rename(config.data_dir() / "recording.wav")
    else:
        path.write_bytes(path.read_bytes()[:60])
    assert cli.main(["transcribe-cloud", str(path), flag]) != 0
    assert speech_remote == [] and local == []


@pytest.mark.parametrize("model", assemblyai.MODELS)
def test_transcribe_cloud_assemblyai_does_not_need_a_local_model(
    compare, monkeypatch, capsys, model
):
    path, _, local, _ = compare
    sent = []

    def remote(wav, *, key, model):
        assert b"private-metadata" not in wav
        sent.append(model)
        return assemblyai.Result("one two three", model, "deleted", 0.5)

    monkeypatch.setattr(assemblyai, "transcribe", remote)
    assert cli.main(["transcribe-cloud", str(path), SEND, "--cloud-model", model]) == 0
    assert capsys.readouterr().out == "one two three\n"
    assert sent == [model] and local == []


@pytest.mark.parametrize("command", ["compare-cloud", "transcribe-cloud"])
def test_remote_failure_restores_credentials_and_does_not_print_transcript(
    compare, speech_remote, monkeypatch, command, capsys
):
    from talkies import speech_api

    path, _, _, args = compare

    def remote(*a, **kw):
        raise speech_api.Error("connection_failed")

    monkeypatch.setattr(speech_api, "transcribe", remote)
    actual = args if command == "compare-cloud" else [command, str(path)]
    assert cli.main([*actual, "--send-to-cloudflare"]) != 0
    output = capsys.readouterr()
    assert output.out == ""
    assert not any(value in output.err for value in KEYS.values())
    assert all(os.environ[key] == value for key, value in KEYS.items())


def test_untrusted_text_cannot_emit_terminal_controls(compare, speech_remote, monkeypatch, capsys):
    from talkies import speech_api

    path = compare[0]
    monkeypatch.setattr(
        speech_api,
        "transcribe",
        lambda *a, **kw: speech_api.Result("hello\x1b[2J\x9bहिन्दी", GROQ, 1),
    )
    assert cli.main(["transcribe-cloud", str(path), "--send-to-groq"]) == 0
    assert capsys.readouterr().out == "hello[2Jहिन्दी\n"


def test_invalid_vtt_is_not_printed(compare, speech_remote, monkeypatch, capsys):
    from talkies import speech_api

    path = compare[0]
    monkeypatch.setattr(
        speech_api,
        "transcribe",
        lambda *a, **kw: speech_api.Result("private", WHISPER, 1, "no caption header"),
    )
    assert cli.main(["transcribe-cloud", str(path), "--send-to-cloudflare", "--format", "vtt"]) == 1
    captured = capsys.readouterr()
    assert not captured.out
    assert "invalid VTT" in captured.err
    assert "no caption header" not in captured.err
