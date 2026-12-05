import sqlite3
from pathlib import Path

from talkies import cli, config


def make_database(path: Path) -> Path:
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE Dictionary (id TEXT, phrase TEXT, replacement TEXT, isDeleted INTEGER,"
        " isSnippet INTEGER)"
    )
    connection.commit()
    connection.close()
    return path


def test_import_wispr_writes_prompt_and_replacements(tmp_path, monkeypatch) -> None:
    config_path = tmp_path / "config.toml"
    monkeypatch.setattr(config, "config_dir", lambda: tmp_path)
    monkeypatch.setattr(cli, "load_config", lambda: config.load_config(config_path))

    class Entries:
        vocabulary = ["Talkies", "Zetta"]

        def talkies_replacements(self, *, include_snippets=False):
            return {"tlk": "Talkies"}

        def initial_prompt(self):
            return "Glossary: Talkies, Zetta."

    from talkies import wispr

    monkeypatch.setattr(wispr, "read_dictionary", lambda _database: Entries())
    database = make_database(tmp_path / "flow.sqlite")
    assert cli.main(["import-wispr", "--database", str(database)]) == 0
    saved = config.load_config(config_path)
    assert saved.transcription.initial_prompt == "Glossary: Talkies, Zetta."
    assert saved.replacements["tlk"] == "Talkies"


def test_import_wispr_reports_a_missing_database(tmp_path, capsys) -> None:
    assert cli.main(["import-wispr", "--database", str(tmp_path / "none.sqlite")]) == 1
    assert "no Wispr Flow database" in capsys.readouterr().err
