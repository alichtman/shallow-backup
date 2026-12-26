from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from shlex import quote
from shutil import which

from crontab import CronSlices, CronTab

from .config import ConfigKeys, get_config_path, write_config
from .messages import Messages
from .printing import (
    print_blue_bold,
    print_path_blue,
    print_path_yellow,
    print_red_bold,
    print_yellow_bold,
)

CRON_COMMENT = "shallow-backup"

VALID_TARGETS = ("all", "dotfiles", "configs", "packages", "fonts")

DISABLE_TOKENS = frozenset({"", "off", "none", "false", "disable"})


@dataclass(frozen=True)
class AutoBackupSettings:
    interval: str | None
    auto_push: bool = False
    target: str = "all"


def is_valid_cron_interval(interval: str) -> bool:
    """Return True if interval is valid 5-field crontab syntax or a standard @macro."""
    if not isinstance(interval, str) or "\n" in interval or "\r" in interval:
        return False
    stripped = interval.strip()
    if not stripped:
        return False
    if stripped.startswith("@"):
        if len(stripped.split()) != 1:
            return False
        return bool(CronSlices.is_valid(stripped.lower()))
    if len(stripped.split()) != 5:
        return False
    return bool(CronSlices.is_valid(stripped))


def _normalize_interval(interval: str) -> str:
    stripped = interval.strip()
    if stripped.startswith("@"):
        return stripped.lower()
    return " ".join(stripped.split())


def get_auto_backup_settings(config: dict) -> AutoBackupSettings:
    """
    Validate and extract auto-backups settings from config.
    Raises ValueError (after printing an error message) if invalid.
    """
    default_target = "dotfiles" if config.get(ConfigKeys.DOTFILES_PATH) else "all"
    raw = config.get(ConfigKeys.AUTO_BACKUPS)
    if raw in (None, False, {}):
        return AutoBackupSettings(
            interval=None, auto_push=False, target=default_target
        )
    if not isinstance(raw, dict):
        print_red_bold(Messages.INVALID_AUTO_BACKUPS_CONFIG)
        raise ValueError(Messages.INVALID_AUTO_BACKUPS_CONFIG)

    raw_interval = raw.get(ConfigKeys.AUTO_BACKUPS_INTERVAL)
    if raw_interval in (None, "", False):
        normalized_interval = None
    elif isinstance(raw_interval, str) and is_valid_cron_interval(raw_interval):
        normalized_interval = _normalize_interval(raw_interval)
    else:
        msg = Messages.INVALID_CRON_INTERVAL.format(interval=raw_interval)
        print_red_bold(msg)
        raise ValueError(msg)

    auto_push = raw.get(ConfigKeys.AUTO_BACKUPS_PUSH, False)
    if not isinstance(auto_push, bool):
        msg = Messages.INVALID_AUTO_PUSH_VALUE.format(value=auto_push)
        print_red_bold(msg)
        raise ValueError(msg)

    target = raw.get(ConfigKeys.AUTO_BACKUPS_TARGET, default_target)
    if target not in VALID_TARGETS:
        msg = Messages.INVALID_AUTO_BACKUP_TARGET.format(target=target)
        print_red_bold(msg)
        raise ValueError(msg)
    if config.get(ConfigKeys.DOTFILES_PATH) and target not in ("dotfiles", "all"):
        msg = Messages.ONLY_DOTFILES_SUPPORTED.format(
            path=config[ConfigKeys.DOTFILES_PATH]
        )
        print_red_bold(msg)
        raise ValueError(msg)

    return AutoBackupSettings(
        interval=normalized_interval,
        auto_push=auto_push,
        target=target,
    )


def get_shallow_backup_command() -> str:
    """Return the shell-safe command to run an automated shallow-backup."""
    executable = which("shallow-backup")
    if executable:
        return f"{quote(os.path.abspath(executable))} --auto-backup"
    return f"{quote(sys.executable)} -m shallow_backup --auto-backup"


def apply_auto_backup_to_crontab(
    cron: CronTab, interval: str | None, command: str | None = None
) -> tuple[str | None, bool]:
    """
    Insert, update, or remove the shallow-backup job in a CronTab object.
    Returns (rendered_job_line_or_None, changed).
    """
    before = cron.render()
    existing_jobs = list(cron.find_comment(CRON_COMMENT))

    if interval is None:
        if not existing_jobs:
            return None, False
        cron.remove_all(comment=CRON_COMMENT)
        return None, cron.render() != before

    cmd = command or get_shallow_backup_command()
    if len(existing_jobs) == 1:
        job = existing_jobs[0]
        job.set_command(cmd)
        job.enable(True)
        job.setall(interval)
    else:
        cron.remove_all(comment=CRON_COMMENT)
        job = cron.new(command=cmd, comment=CRON_COMMENT)
        job.setall(interval)

    return str(job), cron.render() != before


def ensure_cron_path() -> None:
    """Ensure common user/package-manager bin directories are on PATH under cron."""
    home = os.path.expanduser("~")
    extra_dirs = [
        "/opt/homebrew/bin",
        "/opt/homebrew/sbin",
        "/usr/local/bin",
        "/usr/local/sbin",
        os.path.join(home, ".local", "bin"),
        os.path.join(home, ".cargo", "bin"),
    ]
    current_parts = os.environ.get("PATH", "").split(os.pathsep)
    for directory in extra_dirs:
        if directory not in current_parts and os.path.isdir(directory):
            current_parts.append(directory)
    os.environ["PATH"] = os.pathsep.join(part for part in current_parts if part)


def sync_cron_job(
    config: dict, dry_run: bool = False, force_check: bool = False
) -> bool:
    """
    Synchronize the user's crontab with the `auto-backups` config entry.
    Returns True on success (or no-op), False if validation or crontab failed.
    """
    if ConfigKeys.AUTO_BACKUPS not in config and not force_check:
        return True

    try:
        settings = get_auto_backup_settings(config)
    except ValueError:
        return False

    try:
        cron = CronTab(user=True)
        job_line, changed = apply_auto_backup_to_crontab(cron, settings.interval)
        if not changed:
            return True
        if dry_run:
            if job_line is not None:
                print_path_yellow(Messages.DRY_RUN_CRON_SET, job_line)
            else:
                print_yellow_bold(Messages.DRY_RUN_CRON_REMOVE)
            return True
        cron.write()
    except FileNotFoundError:
        print_red_bold(Messages.CRONTAB_NOT_FOUND)
        return False
    except (OSError, ValueError) as err:
        print_red_bold(Messages.CRONTAB_ERROR.format(error=err))
        return False

    if job_line is not None:
        print_path_blue(Messages.CRON_UPDATED, job_line)
    else:
        print_blue_bold(Messages.CRON_REMOVED)
    return True


def set_cron_schedule(config: dict, schedule: str, dry_run: bool = False) -> bool:
    """
    Set or disable the automated backup cron schedule in config and sync crontab.
    Pass 'off', 'none', 'disable', or '' to remove the cron job.
    """
    stripped = schedule.strip()
    if stripped.lower() in DISABLE_TOKENS:
        existing_auto = config.get(ConfigKeys.AUTO_BACKUPS)
        if isinstance(existing_auto, dict):
            updated = {
                **config,
                ConfigKeys.AUTO_BACKUPS: {
                    **existing_auto,
                    ConfigKeys.AUTO_BACKUPS_INTERVAL: None,
                },
            }
        else:
            updated = {k: v for k, v in config.items() if k != ConfigKeys.AUTO_BACKUPS}
    elif is_valid_cron_interval(stripped):
        existing_auto = config.get(ConfigKeys.AUTO_BACKUPS)
        base_auto = existing_auto if isinstance(existing_auto, dict) else {}
        updated = {
            **config,
            ConfigKeys.AUTO_BACKUPS: {
                **base_auto,
                ConfigKeys.AUTO_BACKUPS_INTERVAL: _normalize_interval(stripped),
            },
        }
    else:
        print_red_bold(Messages.INVALID_CRON_INTERVAL.format(interval=schedule))
        return False

    if not sync_cron_job(updated, dry_run=dry_run, force_check=True):
        return False

    if dry_run:
        print_path_yellow(Messages.DRY_RUN_CONFIG, get_config_path())
    else:
        write_config(updated)
    return True
