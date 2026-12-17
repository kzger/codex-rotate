import json

from conftest import make_auth

from codex_rotate.cli import _display_width, cmd_list, main


def test_list_columns_align_with_wide_characters(store, capsys):
    store.register("acc1", make_auth("alice"))
    store.register("acc2", make_auth("bob"))
    cmd_list(store, None)
    header, *rows = capsys.readouterr().out.splitlines()[:3]
    start = _display_width(header[: header.index("Email")])
    for row, email in zip(rows, ("alice@", "bob@"), strict=True):
        assert _display_width(row[: row.index(email)]) == start


def test_config_edits_a_value_and_explains_how(paths, store, capsys, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(paths.codex_home))
    monkeypatch.setenv("CODEX_ROTATE_HOME", str(paths.store_dir))
    assert main(["config", "auto_continue", "true"]) == 0
    capsys.readouterr()
    assert main(["config"]) == 0
    out, err = capsys.readouterr()
    assert json.loads(out)["auto_continue"] is True  # stdout stays valid JSON
    assert "config <鍵> <值>" in err
