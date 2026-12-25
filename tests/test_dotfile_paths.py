import pytest

from shallow_backup import reinstall
from shallow_backup.backup import backup_all, backup_dotfiles
from shallow_backup.reinstall import reinstall_all_sb, reinstall_dots_sb


@pytest.fixture
def dots(sandbox):
    path = sandbox.backup / "dotfiles"
    path.mkdir()
    return path


def reinstall_dots(sandbox, dots, **kwargs):
    # home_path defaults to the real home directory, so it must always be passed.
    reinstall_dots_sb(str(dots) + "/", home_path=str(sandbox.home), **kwargs)


def test_absolute_path_round_trip(sandbox, dots):
    """Absolute paths are stored with a ':' prefix, then restored in place."""
    source = sandbox.root / "etc" / "tool.conf"
    source.parent.mkdir()
    source.write_text("original")
    sandbox.write_config(dotfiles={str(source): {}})

    backup_dotfiles(str(dots), skip=True)
    assert (dots / f":{str(source)[1:]}").read_text() == "original"

    source.write_text("changed")
    reinstall_dots(sandbox, dots)
    assert source.read_text() == "original"


def test_backup_defaults_to_home(sandbox, dots):
    (sandbox.home / ".zshenv").write_text("zsh")
    sandbox.write_config(dotfiles={".zshenv": {}})
    backup_dotfiles(str(dots), skip=True)
    assert (dots / ".zshenv").read_text() == "zsh"


def test_backup_path_with_spaces(sandbox, dots):
    (sandbox.home / ".my config").write_text("data")
    sandbox.write_config(dotfiles={".my config": {}})
    backup_dotfiles(str(dots), home_path=str(sandbox.home), skip=True)
    assert (dots / ".my config").exists()


def test_backup_dry_run(sandbox, dots, capsys):
    (dots / "old").write_text("keep me")
    (sandbox.home / ".zshenv").write_text("zsh")
    (sandbox.home / ".ssh").mkdir()
    sandbox.write_config(dotfiles={".zshenv": {}, ".ssh": {}})

    backup_dotfiles(str(dots), dry_run=True, verbose=True, home_path=str(sandbox.home))

    assert [path.name for path in dots.iterdir()] == ["old"]
    output = capsys.readouterr().out
    assert ".zshenv" in output
    assert ".ssh" in output


def test_reinstall_respects_conditions(sandbox, dots):
    for name in (".yes", ".no"):
        (dots / name).write_text(name)
    sandbox.write_config(
        dotfiles={
            ".yes": {"reinstall_condition": "true"},
            ".no": {"reinstall_condition": "false"},
        }
    )
    reinstall_dots(sandbox, dots)
    assert (sandbox.home / ".yes").exists()
    assert not (sandbox.home / ".no").exists()


def test_reinstall_dry_run(sandbox, dots, capsys):
    (dots / ".zshenv").write_text("zsh")
    sandbox.write_config(dotfiles={".zshenv": {}})
    reinstall_dots(sandbox, dots, dry_run=True, verbose=True)
    assert not (sandbox.home / ".zshenv").exists()
    assert ".zshenv" in capsys.readouterr().out


def test_reinstall_reports_a_file_where_a_folder_is_needed(sandbox, dots, capsys):
    (dots / ".config").mkdir()
    (dots / ".config" / "tool").write_text("new")
    (sandbox.home / ".config").write_text("I am a file")
    sandbox.write_config(dotfiles={".config": {}})

    reinstall_dots(sandbox, dots)

    assert (sandbox.home / ".config").read_text() == "I am a file"
    assert "require manual resolution" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (PermissionError(13, "denied", "/x/.git/objects/ab/cd"), " - /x/.git\n"),
        (FileNotFoundError(2, "missing", "/x/gone"), "ERROR: "),
    ],
)
def test_reinstall_reports_copy_errors(
    sandbox, dots, monkeypatch, capsys, error, message
):
    def fail(*_):
        raise error

    (dots / ".zshenv").write_text("zsh")
    sandbox.write_config(dotfiles={".zshenv": {}})
    monkeypatch.setattr(reinstall, "copy", fail)

    reinstall_dots(sandbox, dots)
    assert message in capsys.readouterr().out


def test_all_functions_call_every_section(monkeypatch):
    calls = []

    def record(module, name):
        monkeypatch.setattr(
            f"shallow_backup.{module}.{name}",
            lambda path, **kwargs: calls.append((name, path, kwargs["dry_run"])),
        )

    for name in ("dotfiles", "packages", "fonts", "configs"):
        record("backup", f"backup_{name}")
    for name in ("dots", "packages", "fonts", "configs"):
        record("reinstall", f"reinstall_{name}_sb")

    backup_all("d", "p", "f", "c", dry_run=True)
    reinstall_all_sb("d", "p", "f", "c", dry_run=True)

    assert calls == [
        ("backup_dotfiles", "d", True),
        ("backup_packages", "p", True),
        ("backup_fonts", "f", True),
        ("backup_configs", "c", True),
        ("reinstall_dots_sb", "d", True),
        ("reinstall_packages_sb", "p", True),
        ("reinstall_fonts_sb", "f", True),
        ("reinstall_configs_sb", "c", True),
    ]
