from __future__ import annotations

import os
import re
import subprocess
import sys
from dataclasses import dataclass
from shlex import quote
from shutil import which

from .config import ConfigKeys
from .messages import Messages
from .printing import (
    print_blue_bold,
    print_path_blue,
    print_path_yellow,
    print_red_bold,
    print_yellow_bold,
)

CRON_MARKER = "# shallow-backup"

CRON_MACROS = frozenset(
    {
        "@yearly",
        "@annually",
        "@monthly",
        "@weekly",
        "@daily",
        "@midnight",
        "@hourly",
        "@reboot",
    }
)

VALID_TARGETS = ("all", "dotfiles", "configs", "packages", "fonts")

MONTH_NAMES = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}

DOW_NAMES = {
    "sun": 0,
    "mon": 1,
    "tue": 2,
    "wed": 3,
    "thu": 4,
    "fri": 5,
    "sat": 6,
}

FIELD_SPECS = (
    (0, 59, {}),  # minute
    (0, 23, {}),  # hour
    (1, 31, {}),  # day of month
    (1, 12, MONTH_NAMES),  # month
    (0, 7, DOW_NAMES),  # day of week
)


@dataclass(frozen=True)
class AutoBackupSettings:
    interval: str | None
    auto_push: bool = False
    target: str = "all"


def _parse_cron_value(
    token: str, min_val: int, max_val: int, names: dict[str, int]
) -> int | None:
    if re.fullmatch(r"\d+", token):
        val = int(token)
        return val if min_val <= val <= max_val else None
    lower = token.lower()
    if lower in names:
        return names[lower]
    return None


def _is_valid_cron_field(
    field: str, min_val: int, max_val: int, names: dict[str, int]
) -> bool:
    if not field:
        return False
    for part in field.split(","):
        if not part:
            return False
        if "/" in part:
            pieces = part.split("/")
            if len(pieces) != 2:
                return False
            base, step_str = pieces
            if not re.fullmatch(r"[1-9]\d*", step_str):
                return False
            step = int(step_str)
            max_step = max_val if min_val == 1 else max_val
            if step > max_step and not (min_val == 0 and max_val == 0):
                return False
        else:
            base = part

        if base == "*":
            continue
        if "-" in base:
            bounds = base.split("-")
            if len(bounds) != 2:
                return False
            start = _parse_cron_value(bounds[0], min_val, max_val, names)
            end = _parse_cron_value(bounds[1], min_val, max_val, names)
            if (
                names is DOW_NAMES
                and bounds[1].lower() == "sun"
                and start is not None
                and start > 0
            ):
                end = 7
            if start is None or end is None or start > end:
                return False
        else:
            if _parse_cron_value(base, min_val, max_val, names) is None:
                return False
    return True


def is_valid_cron_interval(interval: str) -> bool:
    """Return True if interval is valid 5-field crontab syntax or a standard @macro."""
    if not isinstance(interval, str) or "\n" in interval or "\r" in interval:
        return False
    stripped = interval.strip()
    if not stripped:
        return False
    if stripped.lower() in CRON_MACROS:
        return True
    fields = stripped.split()
    if len(fields) != 5:
        return False
    return all(
        _is_valid_cron_field(field, min_val, max_val, names)
        for field, (min_val, max_val, names) in zip(fields, FIELD_SPECS)
    )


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
        normalized_interval = " ".join(raw_interval.strip().split())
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


def format_cron_line(interval: str, command: str | None = None) -> str:
    """Format a single crontab entry managed by shallow-backup."""
    cmd = command or get_shallow_backup_command()
    return f"{interval} {cmd} {CRON_MARKER}"


def is_managed_cron_line(line: str) -> bool:
    """Return True if a crontab line is managed by shallow-backup."""
    stripped = line.strip()
    return not stripped.startswith("#") and stripped.endswith(f" {CRON_MARKER}")


def update_crontab_content(
    existing_content: str, interval: str | None, command: str | None = None
) -> tuple[str, bool]:
    """
    Insert, update, or remove the shallow-backup cron entry in crontab text.
    Returns (new_content, changed).
    """
    existing_lines = existing_content.splitlines()
    normalized_existing = "\n".join(existing_lines) + ("\n" if existing_lines else "")

    if interval is None:
        kept = [line for line in existing_lines if not is_managed_cron_line(line)]
        new_content = "\n".join(kept) + ("\n" if kept else "")
        return new_content, new_content != normalized_existing

    new_line = format_cron_line(interval, command=command)
    updated_lines: list[str] = []
    replaced = False
    for line in existing_lines:
        if is_managed_cron_line(line):
            if not replaced:
                updated_lines.append(new_line)
                replaced = True
        else:
            updated_lines.append(line)
    if not replaced:
        updated_lines.append(new_line)

    new_content = "\n".join(updated_lines) + "\n"
    return new_content, new_content != normalized_existing


def read_crontab() -> str:
    """Read the current user's crontab, returning '' if none exists yet."""
    try:
        proc = subprocess.run(
            ["crontab", "-l"], capture_output=True, text=True, check=False
        )
    except FileNotFoundError as exc:
        raise RuntimeError(Messages.CRONTAB_NOT_FOUND) from exc

    if proc.returncode == 0:
        return proc.stdout
    stderr = (proc.stderr or "").strip()
    if "no crontab for" in stderr.lower():
        return ""
    raise RuntimeError(Messages.CRONTAB_READ_FAILED.format(error=stderr))


def write_crontab(content: str) -> None:
    """Write updated crontab content for the current user."""
    try:
        if not content.strip():
            proc = subprocess.run(
                ["crontab", "-r"], capture_output=True, text=True, check=False
            )
            stderr = (proc.stderr or "").strip()
            if proc.returncode == 0 or "no crontab for" in stderr.lower():
                return
        proc = subprocess.run(
            ["crontab", "-"],
            input=content,
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError as exc:
        raise RuntimeError(Messages.CRONTAB_NOT_FOUND) from exc

    if proc.returncode != 0:
        stderr = (proc.stderr or "").strip()
        raise RuntimeError(Messages.CRONTAB_WRITE_FAILED.format(error=stderr))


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
        existing = read_crontab()
        new_content, changed = update_crontab_content(existing, settings.interval)
        if not changed:
            return True
        if dry_run:
            if settings.interval:
                print_path_yellow(
                    Messages.DRY_RUN_CRON_SET, format_cron_line(settings.interval)
                )
            else:
                print_yellow_bold(Messages.DRY_RUN_CRON_REMOVE)
            return True
        write_crontab(new_content)
    except RuntimeError as err:
        print_red_bold(str(err))
        return False

    if settings.interval:
        print_path_blue(Messages.CRON_UPDATED, format_cron_line(settings.interval))
    else:
        print_blue_bold(Messages.CRON_REMOVED)
    return True
