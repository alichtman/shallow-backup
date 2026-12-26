from __future__ import annotations

import json
import subprocess
from importlib import import_module

import pytest
from click.testing import CliRunner
from crontab import CronTab

from shallow_backup.config import ConfigKeys
from shallow_backup.cron import (
    CRON_COMMENT,
    AutoBackupSettings,
    apply_auto_backup_to_crontab,
    ensure_cron_path,
    get_auto_backup_settings,
    get_shallow_backup_command,
    is_valid_cron_interval,
    sync_cron_job,
)

main = import_module("shallow_backup.__main__")
cron_module = import_module("shallow_backup.cron")


def run(*args, exit_code=0):
    result = CliRunner().invoke(main.cli, ["--no-splash", *args])
    assert result.exit_code == exit_code, (result.output, result.exception)
    return result.output


def git_cmd(path, *args):
    return subprocess.run(
        ["git", "-C", str(path), *args], check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def fake_crontab(monkeypatch):
    """Redirect CronTab(user=True) to an in-memory crontab tracked across calls."""
    state = {"tab": "", "writes": 0}

    class InMemoryCronTab(CronTab):
        def __init__(self, *args, **kwargs):
            if kwargs.get("user"):
                super().__init__(tab=state["tab"])
            else:
                super().__init__(*args, **kwargs)

        def write(self, filename=None, user=None, errors=False):
            state["tab"] = self.render()
            state["writes"] += 1

    monkeypatch.setattr(cron_module, "CronTab", InMemoryCronTab)
    return state


@pytest.mark.parametrize(
    "interval",
    [
        "@daily",
        "@DAILY",
        "@hourly",
        "@weekly",
        "@monthly",
        "@yearly",
        "@annually",
        "@midnight",
        "@reboot",
        "0 0 * * *",
        "*/15 9-17 * * 1-5",
        "0,30 12 1,15 jan-jun mon,wed,fri",
        "  5   4  *   *   sun  ",
    ],
)
def test_valid_cron_intervals(interval):
    assert is_valid_cron_interval(interval)


@pytest.mark.parametrize(
    "interval",
    [
        "",
        "   ",
        "@invalid",
        "@daily extra",
        "* * * *",
        "* * * * * *",
        "60 0 * * *",
        "0 24 * * *",
        "0 0 0 * *",
        "0 0 32 * *",
        "0 0 * 13 *",
        "0 0 * * 8",
        "0 0 * * *\n* * * * * rm -rf /",
        "not a cron",
    ],
)
def test_invalid_cron_intervals(interval):
    assert not is_valid_cron_interval(interval)


def test_get_auto_backup_settings_defaults():
    assert get_auto_backup_settings({}) == AutoBackupSettings(
        interval=None, auto_push=False, target="all"
    )
    assert get_auto_backup_settings(
        {ConfigKeys.DOTFILES_PATH: "~/dots"}
    ) == AutoBackupSettings(interval=None, auto_push=False, target="dotfiles")


def test_get_auto_backup_settings_valid():
    settings = get_auto_backup_settings(
        {
            ConfigKeys.AUTO_BACKUPS: {
                "interval": "  0   2 * * * ",
                "auto_push": True,
                "target": "dotfiles",
            }
        }
    )
    assert settings == AutoBackupSettings(
        interval="0 2 * * *", auto_push=True, target="dotfiles"
    )


@pytest.mark.parametrize(
    "config",
    [
        {ConfigKeys.AUTO_BACKUPS: "daily"},
        {ConfigKeys.AUTO_BACKUPS: {"interval": "bad cron"}},
        {ConfigKeys.AUTO_BACKUPS: {"interval": "@daily", "auto_push": "yes"}},
        {ConfigKeys.AUTO_BACKUPS: {"interval": "@daily", "target": "unknown"}},
        {
            ConfigKeys.DOTFILES_PATH: "~/dots",
            ConfigKeys.AUTO_BACKUPS: {"interval": "@daily", "target": "packages"},
        },
    ],
)
def test_get_auto_backup_settings_invalid(config):
    with pytest.raises(ValueError):
        get_auto_backup_settings(config)


def test_apply_auto_backup_to_crontab_lifecycle():
    cron = CronTab(tab="0 3 * * * /usr/bin/other-job # other\n")

    line, changed = apply_auto_backup_to_crontab(
        cron, "0 12 * * *", command="/bin/sb --auto-backup"
    )
    assert changed is True
    assert line is not None
    assert "/usr/bin/other-job" in cron.render()
    assert len(list(cron.find_comment(CRON_COMMENT))) == 1

    # Idempotent when nothing changed
    _, changed_again = apply_auto_backup_to_crontab(
        cron, "0 12 * * *", command="/bin/sb --auto-backup"
    )
    assert changed_again is False

    # Updates schedule in place
    updated_line, updated = apply_auto_backup_to_crontab(
        cron, "@daily", command="/bin/sb --auto-backup"
    )
    assert updated is True
    assert updated_line is not None
    assert "@daily" in cron.render()
    assert len(list(cron.find_comment(CRON_COMMENT))) == 1

    # Removes managed job while preserving unrelated entries
    removed_line, removed = apply_auto_backup_to_crontab(cron, None)
    assert removed_line is None
    assert removed is True
    assert list(cron.find_comment(CRON_COMMENT)) == []
    assert "/usr/bin/other-job" in cron.render()

    # Removing again is a no-op
    _, removed_again = apply_auto_backup_to_crontab(cron, None)
    assert removed_again is False


def test_apply_auto_backup_deduplicates_and_reenables():
    cron = CronTab(
        tab=(
            "# 0 1 * * * /old/sb --auto-backup # shallow-backup\n"
            "0 2 * * * /dup/sb --auto-backup # shallow-backup\n"
        )
    )
    _, changed = apply_auto_backup_to_crontab(
        cron, "30 4 * * *", command="/new/sb --auto-backup"
    )
    assert changed is True
    jobs = list(cron.find_comment(CRON_COMMENT))
    assert len(jobs) == 1
    assert jobs[0].is_enabled()
    assert str(jobs[0].slices) == "30 4 * * *"


def test_get_shallow_backup_command(monkeypatch):
    monkeypatch.setattr(cron_module, "which", lambda _: "/usr/local/bin/shallow-backup")
    assert (
        get_shallow_backup_command()
        == "/usr/local/bin/shallow-backup --auto-backup"
    )

    monkeypatch.setattr(cron_module, "which", lambda _: None)
    cmd = get_shallow_backup_command()
    assert "-m shallow_backup --auto-backup" in cmd


def test_ensure_cron_path(sandbox, monkeypatch):
    local_bin = sandbox.home / ".local" / "bin"
    local_bin.mkdir(parents=True)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    ensure_cron_path()
    assert str(local_bin) in cron_module.os.environ["PATH"].split(cron_module.os.pathsep)


def test_cli_cron_set_update_and_disable(sandbox, fake_crontab):
    fake_crontab["tab"] = "15 1 * * * /usr/bin/keep # keep\n"

    output = run("--cron", "0 6 * * *")
    assert "Updated crontab entry:" in output
    assert sandbox.read_config()[ConfigKeys.AUTO_BACKUPS] == {"interval": "0 6 * * *"}
    assert "--auto-backup # shallow-backup" in fake_crontab["tab"]
    assert "/usr/bin/keep" in fake_crontab["tab"]

    # Preserves extra auto-backups keys like auto_push/target when updating schedule
    sandbox.write_config(
        **{
            ConfigKeys.AUTO_BACKUPS: {
                "interval": "0 6 * * *",
                "auto_push": True,
                "target": "dotfiles",
            }
        }
    )
    run("--cron", "@weekly")
    assert sandbox.read_config()[ConfigKeys.AUTO_BACKUPS] == {
        "interval": "@weekly",
        "auto_push": True,
        "target": "dotfiles",
    }
    assert "@weekly" in fake_crontab["tab"]

    output = run("--cron", "off")
    assert "Removed shallow-backup crontab entry" in output
    assert sandbox.read_config()[ConfigKeys.AUTO_BACKUPS]["interval"] is None
    assert "shallow-backup" not in fake_crontab["tab"]
    assert "/usr/bin/keep" in fake_crontab["tab"]


def test_cli_cron_dry_run_changes_nothing(sandbox, fake_crontab):
    before_config = sandbox.config_path.read_text()
    output = run("--cron", "@daily", "--dry-run")
    assert "Dry run: Would have set crontab entry:" in output
    assert sandbox.config_path.read_text() == before_config
    assert fake_crontab["tab"] == ""
    assert fake_crontab["writes"] == 0


def test_cli_cron_invalid_interval_exits_nonzero(sandbox, fake_crontab):
    before_config = sandbox.config_path.read_text()
    output = run("--cron", "invalid schedule", exit_code=1)
    assert "Invalid cron interval" in output
    assert sandbox.config_path.read_text() == before_config
    assert fake_crontab["writes"] == 0


def test_sync_cron_job_handles_missing_crontab_binary(monkeypatch):
    def missing_crontab(*args, **kwargs):
        raise FileNotFoundError("crontab")

    monkeypatch.setattr(cron_module, "CronTab", missing_crontab)
    assert not sync_cron_job(
        {ConfigKeys.AUTO_BACKUPS: {"interval": "@daily"}}
    )


def test_delete_config_removes_cron_job(sandbox, fake_crontab):
    run("--cron", "@daily")
    assert "shallow-backup" in fake_crontab["tab"]

    run("--delete-config")
    assert not sandbox.config_path.exists()
    assert "shallow-backup" not in fake_crontab["tab"]


def test_edit_config_syncs_and_removes_cron_job(sandbox, fake_crontab, monkeypatch):
    editor = sandbox.bin / "add-cron-editor"
    editor.write_text(
        "#!/bin/sh\n"
        f'"{cron_module.sys.executable}" -c \'import json, sys; p = sys.argv[1]; '
        'c = json.load(open(p)); c["auto-backups"] = {"interval": "@hourly"}; '
        "json.dump(c, open(p, \"w\"))' \"$1\"\n"
    )
    editor.chmod(0o755)
    monkeypatch.setenv("EDITOR", str(editor))

    run("--edit")
    assert "@hourly" in fake_crontab["tab"]

    remove_editor = sandbox.bin / "remove-cron-editor"
    remove_editor.write_text(
        "#!/bin/sh\n"
        f'"{cron_module.sys.executable}" -c \'import json, sys; p = sys.argv[1]; '
        'c = json.load(open(p)); c.pop("auto-backups", None); '
        "json.dump(c, open(p, \"w\"))' \"$1\"\n"
    )
    remove_editor.chmod(0o755)
    monkeypatch.setenv("EDITOR", str(remove_editor))

    run("--edit")
    assert "shallow-backup" not in fake_crontab["tab"]


def test_auto_backup_full_mode_commits_and_pushes_non_interactively(sandbox, answer):
    """End-to-end automated backup with no interactive answers allowed."""
    sandbox.stub("trufflehog")
    sandbox.stub("pre-commit")
    answer()  # Any prompt fails the test

    remote = sandbox.root / "remote.git"
    subprocess.run(
        ["git", "init", "-q", "--bare", str(remote)], check=True
    )

    source = sandbox.root / "tool.conf"
    source.write_text("v1")
    sandbox.write_config(
        dotfiles={str(source): {}},
        config_mapping={},
        **{
            ConfigKeys.AUTO_BACKUPS: {
                "interval": "@daily",
                "auto_push": False,
                "target": "dotfiles",
            }
        },
    )

    run("--auto-backup", "--remote", str(remote))

    backed_up = sandbox.backup / "dotfiles" / f":{str(source)[1:]}"
    assert backed_up.read_text() == "v1"
    assert (
        git_cmd(sandbox.backup, "log", "-1", "--format=%s").strip()
        == "Automated backup by shallow-backup"
    )
    # auto_push is False, so remote still has no commits
    assert git_cmd(remote, "branch", "--list").strip() == ""

    # Enable auto_push and update file
    source.write_text("v2")
    config = sandbox.read_config()
    config[ConfigKeys.AUTO_BACKUPS]["auto_push"] = True
    sandbox.config_path.write_text(json.dumps(config))

    run("--auto-backup")
    assert backed_up.read_text() == "v2"
    assert (
        git_cmd(remote, "log", "-1", "--format=%s").strip()
        == "Automated backup by shallow-backup"
    )


def test_auto_backup_dotfiles_only_mode(sandbox, answer):
    """End-to-end automated backup in dotfiles-only mode with no prompts."""
    sandbox.stub("trufflehog")
    sandbox.stub("pre-commit")
    answer()

    dots = sandbox.home / "dotfiles"
    dots.mkdir()
    git_cmd(dots, "init", "-q")
    (sandbox.home / ".zshrc").write_text("export EDITOR=vim\n")

    sandbox.write_config(
        dotfiles={".zshrc": {}},
        dotfiles_path="~/dotfiles",
        config_mapping={},
        **{ConfigKeys.AUTO_BACKUPS: {"interval": "@daily", "auto_push": False}},
    )

    run("--auto-backup")
    assert (dots / ".zshrc").read_text() == "export EDITOR=vim\n"
    assert (
        git_cmd(dots, "log", "-1", "--format=%s").strip()
        == "Automated backup by shallow-backup"
    )


def test_auto_backup_dry_run_changes_nothing(sandbox, answer):
    sandbox.stub("trufflehog")
    sandbox.stub("pre-commit")
    answer()

    source = sandbox.root / "tool.conf"
    source.write_text("v1")
    sandbox.write_config(
        dotfiles={str(source): {}},
        **{ConfigKeys.AUTO_BACKUPS: {"interval": "@daily", "target": "dotfiles"}},
    )
    sandbox.backup.rmdir()

    run("--auto-backup", "--dry-run")
    assert not sandbox.backup.exists()
    assert sandbox.calls() == []
