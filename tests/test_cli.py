from importlib import import_module
from unittest.mock import MagicMock

import git
import pytest
from click.testing import CliRunner

from shallow_backup import backup
from shallow_backup.constants import ProjInfo

main = import_module("shallow_backup.__main__")

# Everything that reads or writes user data, or talks to git.
SIDE_EFFECTS = [
    "backup_all",
    "backup_configs",
    "backup_dotfiles",
    "backup_fonts",
    "backup_packages",
    "reinstall_all",
    "reinstall_configs",
    "reinstall_dotfiles",
    "reinstall_fonts",
    "reinstall_packages",
    "git_add_all_commit_push",
    "git_set_remote",
    "git_url_prompt",
    "handle_separate_git_dir_in_dotfiles",
    "move_backup_prompt",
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
        ("--reinstall-dots", "reinstall_dotfiles", "dotfiles"),
        ("--reinstall-configs", "reinstall_configs", "configs"),
        ("--reinstall-packages", "reinstall_packages", "packages"),
        ("--reinstall-fonts", "reinstall_fonts", "fonts"),
    ],
)
def test_reinstall_flags(sandbox, mocks, flag, function, folder):
    run(flag, "--dry-run")
    # --dry-run implies --verbose
    getattr(mocks, function).assert_called_once_with(
        str(sandbox.backup / folder), dry_run=True, verbose=True
    )
    assert called(mocks) == [function]


def test_reinstall_all_flag(mocks, answer):
    answer()
    run("--reinstall-all")
    assert called(mocks) == ["reinstall_all"]


@pytest.mark.parametrize(
    ("choice", "expected"),
    [
        (" Back up all", "backup_all"),
        (" Back up dotfiles", "backup_dotfiles"),
        (" Back up configs", "backup_configs"),
        (" Back up packages", "backup_packages"),
        (" Back up fonts", "backup_fonts"),
        (" Reinstall all", "reinstall_all"),
        (" Reinstall dotfiles", "reinstall_dotfiles"),
        (" Reinstall configs", "reinstall_configs"),
        (" Reinstall packages", "reinstall_packages"),
        (" Reinstall fonts", "reinstall_fonts"),
        (" Add path to config", "add_to_config_prompt"),
        (" Remove path from config", "remove_from_config_prompt"),
        (" Edit config", "edit_config"),
        (" Move backup", "move_backup_prompt"),
    ],
)
def test_menu(mocks, answer, choice, expected):
    answer(choice)
    run()
    names = called(mocks)
    assert names[0] == expected
    assert ("git_add_all_commit_push" in names) is choice.startswith(" Back up")


@pytest.mark.parametrize(("choice", "survives"), [(" Yes", False), (" No", True)])
def test_menu_destroy_backup(sandbox, mocks, answer, choice, survives):
    answer(" Destroy backup", choice)
    run()
    assert sandbox.backup.exists() is survives


@pytest.mark.parametrize("args", [(), ("--dry-run",)])
@pytest.mark.parametrize("target", ["all", "dotfiles", "configs", "packages", "fonts"])
@pytest.mark.parametrize("action", ["Back up", "Reinstall"])
def test_menu_passes_on_dry_run(mocks, answer, monkeypatch, action, target, args):
    record = MagicMock()
    monkeypatch.setattr(main, "record_matching_files", record)
    dry_run = bool(args)
    answer(f" {action} {target}")
    run(*args)

    prefix = "backup" if action == "Back up" else "reinstall"
    options = getattr(mocks, f"{prefix}_{target}").call_args.kwargs
    # --dry-run implies --verbose
    assert options == {"dry_run": dry_run, "verbose": dry_run}
    if action == "Back up":
        mocks.git_add_all_commit_push.assert_called_once_with(
            None if dry_run else "repo", dry_run=dry_run
        )
    assert record.called is (not dry_run and target in ("all", "dotfiles"))


def test_menu_dry_run_does_not_move_the_backup(mocks, answer):
    answer(" Move backup")
    run("--dry-run")
    assert called(mocks) == []


def test_menu_dry_run_does_not_destroy_backup(sandbox, mocks, answer):
    answer(" Destroy backup", " Yes")
    assert "Would have deleted" in run("--dry-run")
    assert sandbox.backup.exists()


def snapshot(root):
    """Contents of every file (None for directories) under a path."""
    return {
        path: path.read_bytes() if path.is_file() else None for path in root.rglob("*")
    }


@pytest.mark.parametrize(
    ("args", "choice"),
    [
        (["--destroy-backup"], None),
        (["--delete-config"], None),
        (["--edit"], None),
        (["--add-dot", "/bin/sh"], None),
        (["--backup-all"], None),
        (["--backup-dots", "--backup-path", "elsewhere"], None),
        (["--backup-dots", "--remote", "url"], None),
        (["--reinstall-dots"], None),
        ([], " Back up all"),
        ([], " Reinstall dotfiles"),
        ([], " Add path to config"),
        ([], " Remove path from config"),
        ([], " Edit config"),
        ([], " Move backup"),
        ([], " Destroy backup"),
        (["--backup-path", "elsewhere"], None),
        (["--backup-dots", "--backup-fonts"], None),
    ],
)
@pytest.mark.parametrize("state", ["no directory", "no repo", "dirty repos"])
def test_dry_run_changes_no_files(sandbox, answer, monkeypatch, args, choice, state):
    """Nothing mocked but the menu. Any other prompt fails the test."""
    for tool in ("trufflehog", "pre-commit", "fake-editor"):
        sandbox.stub(tool)
    monkeypatch.setenv("EDITOR", "fake-editor")
    source = sandbox.root / "tool.conf"
    source.write_text("installed")
    sandbox.write_config(dotfiles={str(source): {}})
    dotfiles = sandbox.backup / "dotfiles"
    if state == "no directory":
        sandbox.backup.rmdir()
    else:
        dotfiles.mkdir()
        (dotfiles / f":{str(source)[1:]}").parent.mkdir(parents=True)
        (dotfiles / f":{str(source)[1:]}").write_text("backed up")
    if state == "dirty repos":
        git.Repo.init(dotfiles)
        git.Repo.init(sandbox.backup)
    answer(*[choice] if choice else [])
    before = snapshot(sandbox.root)

    # Reinstalling without a backup is an error
    reinstalling = "--reinstall-dots" in args or choice == " Reinstall dotfiles"
    run("--dry-run", *args, exit_code=int(reinstalling and state == "no directory"))

    assert snapshot(sandbox.root) == before
    assert sandbox.calls() == []


def test_dry_run_uses_the_new_path(sandbox, mocks):
    new_path = sandbox.root / "elsewhere"
    run("--dry-run", "--backup-path", str(new_path), "--backup-dots")
    mocks.backup_dotfiles.assert_called_once_with(
        str(new_path / "dotfiles"), dry_run=True, verbose=True, skip=True
    )
    assert sandbox.read_config()["backup_path"] == str(sandbox.backup)


@pytest.mark.parametrize("flag", ["--backup-path", "--new-path"])
def test_backup_path(sandbox, mocks, flag):
    new_path = sandbox.root / "elsewhere"
    run(flag, str(new_path), "--backup-dots")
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
    assert f"  v{ProjInfo.VERSION} by Aaron Lichtman" in result.output
    assert f"  {ProjInfo.URL}\n" in result.output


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


@pytest.mark.parametrize(
    ("args", "choice"),
    [
        (["--backup-dots"], None),
        (["--backup-all"], None),
        ([], " Back up dotfiles"),
        ([], " Back up all"),
    ],
)
def test_copy_errors_are_summarized_at_the_end(
    sandbox, mocks, answer, monkeypatch, args, choice
):
    """https://github.com/alichtman/shallow-backup/issues/347"""
    monkeypatch.setattr(main, "backup_dotfiles", backup.backup_dotfiles)
    monkeypatch.setattr(main, "backup_all", backup.backup_all)
    monkeypatch.setattr(backup, "backup_packages", mocks.backup_packages)
    monkeypatch.setattr(backup, "backup_fonts", mocks.backup_fonts)
    mocks.git_add_all_commit_push.side_effect = lambda *_, **__: print("COMMITTING")
    (sandbox.home / ".vimrc").write_text("vim")
    (sandbox.home / ".zshrc").symlink_to(sandbox.home / "gone")
    sandbox.write_config(dotfiles={".vimrc": {}, ".zshrc": {}}, config_mapping={})
    answer(*[choice, " Yes"] if choice else [])

    output = run(*args, exit_code=1)

    assert (sandbox.backup / "dotfiles" / ".vimrc").read_text() == "vim"
    summary = output.partition("COMMITTING")[2]
    assert "This backup is incomplete" in summary
    assert " - ~/.zshrc" in summary
    assert ".vimrc" not in summary


@pytest.mark.parametrize(
    ("error", "exit_code"),
    [(SystemExit(), 1), (SystemExit(3), 3), (KeyboardInterrupt(), 1)],
)
def test_copy_errors_are_summarized_if_the_run_is_cut_short(
    sandbox, mocks, monkeypatch, error, exit_code
):
    monkeypatch.setattr(main, "backup_dotfiles", backup.backup_dotfiles)
    mocks.git_add_all_commit_push.side_effect = error
    (sandbox.home / ".zshrc").symlink_to(sandbox.home / "gone")
    sandbox.write_config(dotfiles={".zshrc": {}}, config_mapping={})
    assert " - ~/.zshrc" in run("--backup-dots", exit_code=exit_code)


def test_no_summary_without_copy_errors(sandbox, mocks, monkeypatch):
    monkeypatch.setattr(main, "backup_dotfiles", backup.backup_dotfiles)
    (sandbox.home / ".zshrc").write_text("zsh")
    sandbox.write_config(dotfiles={".zshrc": {}, ".vimrc": {}}, config_mapping={})
    assert "incomplete" not in run("--backup-dots")


@pytest.mark.parametrize("action", ["backup", "reinstall"])
def test_every_section_that_was_passed_is_used(mocks, action):
    run(f"--{action}-fonts", f"--{action}-dots", f"--{action}-configs")
    names = [name for name in called(mocks) if name.startswith(action)]
    # Always in the same order
    expected = ["dotfiles", "fonts", "configs"]
    assert names == [f"{action}_{section}" for section in expected]
    commits = mocks.git_add_all_commit_push.call_count
    assert commits == (1 if action == "backup" else 0)


def test_all_includes_the_other_sections(mocks):
    run("--backup-all", "--backup-fonts")
    assert called(mocks) == [
        "backup_all",
        "handle_separate_git_dir_in_dotfiles",
        "git_add_all_commit_push",
    ]


@pytest.mark.parametrize(
    "args",
    [
        ["--backup-dots", "--reinstall-fonts"],
        ["--backup-dots", "--sync-dots"],
        ["--auto-backup", "--backup-all"],
        ["--edit", "--backup-dots"],
        ["--destroy-backup", "--delete-config"],
        ["--destroy-backup", "--backup-path", "elsewhere"],
        ["--destroy-backup", "--manage", "everything"],
        ["--restore-dots-from-repo", "url", "--backup-path", "elsewhere"],
        ["--dots-repo", "a", "--backup-path", "b"],
        ["--backup-path", "a", "--manage", "dotfiles"],
    ],
)
def test_conflicting_flags_do_nothing(sandbox, mocks, args):
    before = snapshot(sandbox.root)
    assert "can't be used together" in run(*args, exit_code=2)
    assert called(mocks) == []
    assert snapshot(sandbox.root) == before


def test_backup_path_alone_only_sets_the_path(sandbox, mocks, answer):
    answer()
    run("--backup-path", "~/full")
    assert sandbox.read_config()["backup_path"] == "~/full"
    assert "manage" not in sandbox.read_config()
    assert called(mocks) == []


def test_help_has_every_option_once():
    names = [name for section in main.HELP_SECTIONS.values() for name in section]
    options = [param.name for param in main.cli.params if not param.hidden]
    assert sorted(names) == sorted(options)
    output = run("--help")
    assert "--new-path" not in output
    assert "--help" in output


def test_dropped_flag_is_refused():
    assert "No such option" in run("--no-new-backup-path-prompt", exit_code=2)
