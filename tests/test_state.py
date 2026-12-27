import json
import subprocess
import sys
from importlib import import_module
from pathlib import Path

import pytest
from click.testing import CliRunner

from shallow_backup import state

main = import_module("shallow_backup.__main__")


@pytest.fixture
def other_run(sandbox):
    """Another process that holds the lock."""
    code = (
        "from shallow_backup.state import acquire_lock\n"
        "acquire_lock(); print('locked', flush=True); input()"
    )
    with subprocess.Popen(
        [sys.executable, "-c", code],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        cwd=Path(main.__file__).parent.parent,  # To import shallow_backup
    ) as process:
        assert process.stdout.readline() == "locked\n"
        yield process
        process.kill()


def test_automatic_backup_gives_up_if_another_run_is_open(
    sandbox, other_run, monkeypatch
):
    monkeypatch.setattr(main, "AUTO_BACKUP_LOCK_TIMEOUT_SECONDS", 0)
    result = CliRunner().invoke(main.cli, ["--auto-backup"])
    assert result.exit_code == 1
    assert "another shallow-backup is still running" in result.output
    assert state.read_last_run().exit_code == 1


@pytest.mark.parametrize(
    "args",
    [
        ["--backup-all"],
        ["--backup-dots"],
        ["--reinstall-dots"],
        ["--sync-dots"],
        ["--update-schedule"],
        ["--remove-schedule"],
        ["--destroy-backup"],
        ["full menu"],
        ["dotfiles menu"],
    ],
)
def test_runs_that_change_something_wait(sandbox, other_run, monkeypatch, args):
    settings = {"auto-backups": {"schedule": "@daily"}}
    if args == ["--remove-schedule"]:
        agents = sandbox.home / "Library" / "LaunchAgents"
        agents.mkdir(parents=True)
        (agents / "com.github.alichtman.shallow-backup.plist").touch()
    if args == ["dotfiles menu"]:
        (sandbox.root / "dots").mkdir()
        settings["dotfiles_path"] = str(sandbox.root / "dots")
    sandbox.config_path.write_text(json.dumps({**sandbox.read_config(), **settings}))
    monkeypatch.setattr("platform.system", lambda: "Darwin")
    monkeypatch.setattr(main, "main_menu_prompt", lambda: "back up all")
    monkeypatch.setattr(
        "shallow_backup.dotfiles_only.dotfiles_menu_prompt", lambda: "back up dotfiles"
    )

    def give_up(_):
        raise KeyboardInterrupt

    monkeypatch.setattr(state.time, "sleep", give_up)
    flags = [arg for arg in args if arg.startswith("--")]
    result = CliRunner().invoke(main.cli, flags)
    assert "Another shallow-backup is running" in result.output, result.exception
    assert result.exit_code == 1


def test_log_is_private(sandbox):
    state.state_dir().mkdir(parents=True)
    state.save_last_run(0)
    assert state.state_dir().stat().st_mode & 0o777 == 0o700


def test_other_runs_wait(sandbox, other_run, monkeypatch, capsys):
    def finish(_):
        other_run.kill()
        other_run.wait()

    monkeypatch.setattr(state.time, "sleep", finish)
    state.acquire_lock()
    assert "Another shallow-backup is running" in capsys.readouterr().out


def test_ctrl_c_while_waiting(sandbox, other_run, monkeypatch):
    def interrupt(_):
        raise KeyboardInterrupt

    monkeypatch.setattr(state.time, "sleep", interrupt)
    with pytest.raises(KeyboardInterrupt):
        state.acquire_lock()
    assert state._lock_file is None


@pytest.mark.parametrize(
    "args", [["--show-logs"], ["--backup-all", "--dry-run"], ["--version"]]
)
def test_runs_that_change_nothing_do_not_wait(sandbox, other_run, args):
    assert "Waiting" not in CliRunner().invoke(main.cli, args).output


def test_lock_is_released_after_each_run(sandbox):
    CliRunner().invoke(main.cli, ["--auto-backup"])
    assert state._lock_file is None


@pytest.mark.parametrize("contents", ["", "[]", '{"finished": 1}', "null"])
def test_invalid_last_run(sandbox, contents):
    state.state_dir().mkdir(parents=True)
    state.last_run_path().write_text(contents)
    assert state.read_last_run() is None


def test_state_directory_that_cannot_be_written(sandbox, capsys):
    state.state_dir().parent.mkdir(parents=True)
    state.state_dir().write_text("a file")
    state.acquire_lock()
    state.save_last_run(0)
    assert capsys.readouterr().out.count("Couldn't write") == 2
