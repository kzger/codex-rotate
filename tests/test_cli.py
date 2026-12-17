import json

from conftest import make_auth

from codex_rotate import wizard
from codex_rotate.cli import _display_width, cmd_list, main
from codex_rotate.store import DEFAULT_SETTINGS


def test_list_columns_align_with_wide_characters(store, capsys):
    store.register("acc1", make_auth("alice"))
    store.register("acc2", make_auth("bob"))
    cmd_list(store, None)
    header, *rows = capsys.readouterr().out.splitlines()[:3]
    start = _display_width(header[: header.index("Email")])
    for row, email in zip(rows, ("alice@", "bob@"), strict=True):
        assert _display_width(row[: row.index(email)]) == start


def answers(monkeypatch, *values):
    it = iter(values)

    def fake_input(_prompt):
        value = next(it)
        if isinstance(value, type):
            raise value
        return value

    monkeypatch.setattr("builtins.input", fake_input)


def test_config_list_is_json(paths, store, capsys, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(paths.codex_home))
    monkeypatch.setenv("CODEX_ROTATE_HOME", str(paths.store_dir))
    assert main(["config", "auto_continue", "true"]) == 0
    capsys.readouterr()
    assert main(["config", "--list"]) == 0
    assert json.loads(capsys.readouterr().out)["auto_continue"] is True


def test_wizard_covers_every_setting():
    assert list(wizard.QUESTIONS) == list(DEFAULT_SETTINGS)


def test_wizard_saves_changes_and_retries_bad_input(store, monkeypatch, capsys):
    answers(monkeypatch, "abc", "200", "90", "y", "", "2", "", "")
    assert wizard.run(store) == 0
    expected = {"threshold": 90.0, "auto_continue": True, "on_all_exhausted": "wait"}
    assert store.settings() == {**DEFAULT_SETTINGS, **expected}
    assert capsys.readouterr().out.count("請重新輸入") == 2


def test_wizard_cancel_saves_nothing(store, monkeypatch):
    answers(monkeypatch, "90", "y", KeyboardInterrupt)
    assert wizard.run(store) == 1
    assert store.settings() == DEFAULT_SETTINGS
