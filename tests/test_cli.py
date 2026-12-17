from conftest import make_auth

from codex_rotate.cli import _display_width, cmd_list


def test_list_columns_align_with_wide_characters(store, capsys):
    store.register("acc1", make_auth("alice"))
    store.register("acc2", make_auth("bob"))
    cmd_list(store, None)
    header, *rows = capsys.readouterr().out.splitlines()[:3]
    start = _display_width(header[: header.index("Email")])
    for row, email in zip(rows, ("alice@", "bob@"), strict=True):
        assert _display_width(row[: row.index(email)]) == start
