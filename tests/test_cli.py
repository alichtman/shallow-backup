from importlib import import_module
from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner

main = import_module("shallow_backup.__main__")

# Everything that reads or writes user data, or talks to git.
SIDE_EFFECTS = [
    "backup_all",
    "backup_configs",
    "backup_dotfiles",
    "backup_fonts",
    "backup_packages",
    "reinstall_all_sb",
    "reinstall_configs_sb",
    "reinstall_dots_sb",
    "reinstall_fonts_sb",
    "reinstall_packages_sb",
    "git_add_all_commit_push",
    "git_set_remote",
    "git_url_prompt",
    "handle_separate_git_dir_in_dotfiles",
    "path_update_prompt",
    "add_to_config_prompt",
    "remove_from_config_prompt",
    "edit_config",
]


@pytest.fixture
def mocks(sandbox, monkeypatch):
    mocks = MagicMock()
    for name in SIDE_EFFECTS:
        monkeypatch.setattr(main, name, getattr(mocks, name))
    monkeypatch.setattr(main, "safe_git_init", mocks.safe_git_init)
    mocks.safe_git_init.return_value = ("repo", False)
    return mocks


def run(*args, exit_code=0):
    result = CliRunner().invoke(main.cli, ["--no-splash", *args])
    assert result.exit_code == exit_code, (result.output, result.exception)
    return result.output


def called(mocks):
    """Names of the side effects that ran, ignoring the setup every run does."""
    return [call[0] for call in mocks.mock_calls if call[0] != "safe_git_init"]


def test_version(mocks):
    assert "by Aaron Lichtman" in run("--version")
    assert called(mocks) == []


def test_add_dot(sandbox, mocks):
    (sandbox.home / ".zshenv").write_text("")
    run("--add-dot", str(sandbox.home / ".zshenv"))
    assert sandbox.read_config()["dotfiles"] == {".zshenv": {}}


def test_delete_config(sandbox, mocks):
    run("--delete-config")
    assert not sandbox.config_path.exists()


def test_destroy_backup(sandbox, mocks):
    run("--destroy-backup")
    assert not sandbox.backup.exists()


def test_edit(mocks):
    run("--edit")
    assert called(mocks) == ["edit_config"]


@pytest.mark.parametrize(
    ("flag", "function", "folders"),
    [
        ("--backup-all", "backup_all", ["dotfiles", "packages", "fonts", "configs"]),
        ("--backup-dots", "backup_dotfiles", ["dotfiles"]),
        ("--backup-configs", "backup_configs", ["configs"]),
        ("--backup-packages", "backup_packages", ["packages"]),
        ("--backup-fonts", "backup_fonts", ["fonts"]),
    ],
)
def test_backup_flags(sandbox, mocks, flag, function, folders):
    run(flag)
    getattr(mocks, function).assert_called_once_with(
        *[str(sandbox.backup / folder) for folder in folders],
        dry_run=False,
        verbose=False,
        skip=True,
    )
    mocks.git_add_all_commit_push.assert_called_once_with("repo", dry_run=False)


@pytest.mark.parametrize(
    ("flag", "function", "folder"),
    [
        ("--reinstall-dots", "reinstall_dots_sb", "dotfiles"),
        ("--reinstall-configs", "reinstall_configs_sb", "configs"),
        ("--reinstall-packages", "reinstall_packages_sb", "packages"),
        ("--reinstall-fonts", "reinstall_fonts_sb", "fonts"),
    ],
)
def test_reinstall_flags(sandbox, mocks, flag, function, folder):
    run(flag, "--dry-run")
    # --dry-run implies --verbose
    getattr(mocks, function).assert_called_once_with(
        str(sandbox.backup / folder), dry_run=True, verbose=True
    )
    assert called(mocks) == [function]


@pytest.mark.xfail(
    strict=True, reason="BUG: --reinstall-all shows the menu instead of reinstalling"
)
def test_reinstall_all_flag(mocks, answer):
    answer()
    run("--reinstall-all")
    assert called(mocks) == ["reinstall_all_sb"]


@pytest.mark.parametrize(
    ("choice", "expected"),
    [
        (" Back up all", "backup_all"),
        (" Back up dotfiles", "backup_dotfiles"),
        (" Back up configs", "backup_configs"),
        (" Back up packages", "backup_packages"),
        (" Back up fonts", "backup_fonts"),
        (" Reinstall all", "reinstall_all_sb"),
        (" Reinstall dotfiles", "reinstall_dots_sb"),
        (" Reinstall configs", "reinstall_configs_sb"),
        (" Reinstall packages", "reinstall_packages_sb"),
        (" Reinstall fonts", "reinstall_fonts_sb"),
        (" Add path to config", "add_to_config_prompt"),
        (" Remove path from config", "remove_from_config_prompt"),
        (" Edit config", "edit_config"),
    ],
)
def test_menu(mocks, answer, choice, expected):
    answer(choice)
    run()
    names = called(mocks)
    assert names[:2] == ["path_update_prompt", expected]
    assert ("git_add_all_commit_push" in names) is choice.startswith(" Back up")


@pytest.mark.parametrize(("choice", "survives"), [(" Yes", False), (" No", True)])
def test_menu_destroy_backup(sandbox, mocks, answer, choice, survives):
    answer(" Destroy backup", choice)
    run()
    assert sandbox.backup.exists() is survives


def test_new_path(sandbox, mocks):
    new_path = sandbox.root / "elsewhere"
    run("--new-path", str(new_path), "--backup-dots")
    assert sandbox.read_config()["backup_path"] == str(new_path)
    assert (new_path / ".gitignore").is_file()


def test_new_path_rejects_a_file(sandbox, mocks):
    run("--new-path", str(sandbox.config_path), "--backup-dots", exit_code=1)
    assert sandbox.read_config()["backup_path"] == str(sandbox.backup)
    assert called(mocks) == []


def test_new_repo_prompts_for_a_remote(mocks):
    mocks.safe_git_init.return_value = ("repo", True)
    run("--backup-dots")
    mocks.git_url_prompt.assert_called_once_with("repo")


def test_remote_flag(mocks):
    mocks.safe_git_init.return_value = ("repo", True)
    run("--backup-dots", "--remote", "url")
    mocks.git_set_remote.assert_called_once_with("repo", "url")
    mocks.git_url_prompt.assert_not_called()


def test_outdated_config_stops_the_run(sandbox, mocks):
    sandbox.config_path.write_text('{"backup_path": "x"}')
    assert "incompatible" in run("--backup-dots")
    assert called(mocks) == []


def test_invalid_config_syntax(sandbox, mocks):
    sandbox.config_path.write_text("{")
    assert "Invalid syntax" in run("--backup-dots", exit_code=1)


def test_splash_screen(mocks):
    result = CliRunner().invoke(main.cli, ["--backup-dots"])
    assert "by Aaron Lichtman" in result.output


def test_backup_dots_end_to_end(sandbox, answer):
    """Nothing mocked but the hook tools and the prompts."""
    sandbox.stub("trufflehog")
    sandbox.stub("pre-commit")
    # An absolute path, because relative ones resolve against the real home directory.
    source = sandbox.root / "tool.conf"
    source.write_text("tool")
    sandbox.write_config(dotfiles={str(source): {}})
    answer(" No", " No")  # Don't set a remote, and don't commit

    run("--backup-dots")

    backed_up = sandbox.backup / "dotfiles" / f":{str(source)[1:]}"
    assert backed_up.read_text() == "tool"
    assert (sandbox.backup / ".git").is_dir()
    assert "pre-commit install" in sandbox.calls()
