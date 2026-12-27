"""
Automatic backups: --auto-backup backs up without asking anything, and --update-schedule adds
the cron job that runs it. Both use auto-backups in the config.
"""

import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from shlex import quote
from shutil import which
from typing import NamedTuple

from crontab import CronSlices

from .ai import TOOLS
from .config import ConfigKeys, config_repo_path, get_config, get_config_path
from .git_wrapper import DotfilesRepo, SyncError
from .messages import Messages
from .printing import (
    print_blue_bold,
    print_path_blue,
    print_path_yellow,
    print_red_bold,
    print_yellow_bold,
)
from .sync.merge import CONFLICT, FROM_REPO, MERGED
from .sync.plan import make_plan

# Ends the line in the crontab that belongs to shallow-backup
CRON_MARKER = "# shallow-backup"
# Some versions of cron silently cut off longer commands
MAX_CRON_COMMAND_LENGTH = 990
# Programs that a backup runs. Cron's own PATH doesn't have most of them.
PROGRAMS = (
    "git",
    "trufflehog",
    "pre-commit",
    "brew",
    "cargo",
    "gem",
    "node",
    "npm",
    "pip",
    "pip3",
    "code",
    "port",
)
# When the log gets bigger than this, only the last half of it is kept
MAX_LOG_SIZE = 1_000_000
SYSTEM_PATH = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")
# Cron doesn't have the variables from the user's shell. These are where shallow-backup, and
# the programs that it runs, look for their files.
VARIABLES = (
    "SHALLOW_BACKUP_CONFIG_DIR",
    # To sign commits
    "GNUPGHOME",
    "GIT_CONFIG_GLOBAL",
    "GIT_SSH_COMMAND",
    "CARGO_HOME",
    "GEM_HOME",
    "NPM_CONFIG_USERCONFIG",
)
# These are only needed if they aren't the default. The command shouldn't get too long.
XDG_DEFAULTS = {
    "XDG_CONFIG_HOME": "~/.config",
    "XDG_DATA_HOME": "~/.local/share",
    "XDG_CACHE_HOME": "~/.cache",
    "XDG_STATE_HOME": "~/.local/state",
}


class AutoBackupError(Exception):
    """Automatic backups can't be scheduled or run. Nothing has been changed."""


class Settings(NamedTuple):
    interval: str | None
    push: bool


def is_valid_interval(interval) -> bool:
    if not isinstance(interval, str) or "\n" in interval:
        return False
    fields = interval.split()
    # CronSlices also accepts "daily" without the @, and rejects repeated spaces
    return (
        len(fields) == 5 or interval.strip().startswith("@")
    ) and CronSlices.is_valid(" ".join(fields))


def get_settings(config: dict) -> Settings | None:
    """Read auto-backups from the config. None if it isn't there."""
    settings = config.get(ConfigKeys.AUTO_BACKUPS)
    if settings is None:
        return None
    if not isinstance(settings, dict):
        raise AutoBackupError(Messages.AUTO_BACKUPS_INVALID)
    interval = settings.get(ConfigKeys.AUTO_BACKUPS_INTERVAL)
    if interval is not None:
        if not is_valid_interval(interval):
            raise AutoBackupError(
                Messages.AUTO_BACKUPS_INVALID_INTERVAL.format(interval=interval)
            )
        interval = " ".join(interval.split())
    push = settings.get(ConfigKeys.AUTO_BACKUPS_PUSH, False)
    if not isinstance(push, bool):
        raise AutoBackupError(Messages.AUTO_BACKUPS_INVALID_PUSH.format(value=push))
    return Settings(interval, push)


# Log


def log_path() -> Path:
    """Where the cron job writes its output."""
    state_home = os.environ.get("XDG_STATE_HOME") or os.path.expanduser(
        "~/.local/state"
    )
    return Path(state_home, "shallow-backup", "auto-backup.log")


def start_log_entry() -> None:
    """Print when the backup started, and keep the log from growing forever."""
    # Otherwise, the output of git and other programs is logged before ours
    sys.stdout.reconfigure(line_buffering=True)
    log = log_path()
    try:
        if log.stat().st_size > MAX_LOG_SIZE:
            _, _, end = log.read_bytes()[-MAX_LOG_SIZE // 2 :].partition(b"\n")
            # In place, because the cron job has it open
            log.write_bytes(end)
    except OSError:
        pass  # There's no log, or it can't be changed. Back up anyway.
    now = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    print_blue_bold(Messages.AUTO_BACKUP_STARTED.format(time=now))


# Schedule


def cron_path() -> str:
    """The part of $PATH that backups need. All of it can be too long for a crontab."""
    needed = set(SYSTEM_PATH)
    # Every AI tool, so that the schedule still works if you change ai_tool
    programs = [*PROGRAMS, *(tool.command[0] for tool in TOOLS.values())]
    needed.update(os.path.dirname(found) for p in programs if (found := which(p)))
    # In the same order, so that the same version of each program is used
    current = os.environ.get("PATH", "").split(os.pathsep)
    directories = [d for d in current if d in needed and os.path.isabs(d)]
    return os.pathsep.join(dict.fromkeys([*directories, *SYSTEM_PATH]))


def cron_line(interval: str) -> str:
    """The line in the crontab that runs --auto-backup."""
    variables = {"PATH": cron_path()}
    variables.update((v, os.environ[v]) for v in VARIABLES if os.getenv(v))
    variables.update(
        (name, os.environ[name])
        for name, default in XDG_DEFAULTS.items()
        if os.getenv(name) not in (None, "", os.path.expanduser(default))
    )
    executable = which("shallow-backup")
    program = (
        quote(os.path.abspath(executable))
        if executable
        else f"{quote(sys.executable)} -m shallow_backup"
    )
    assignments = [f"{name}={quote(value)}" for name, value in variables.items()]
    log = log_path()
    backup = " ".join([*assignments, program, "--auto-backup"])
    # In a variable, because the path can be long. Cron mails the output of echo, if the
    # computer has a mail server.
    command = (
        f'D={quote(str(log.parent))}; mkdir -p "$D"; {backup} >> "$D/{log.name}" 2>&1 '
        f'|| echo "{Messages.AUTO_BACKUP_FAILED} $D/{log.name}"'
    ).replace("%", r"\%")  # Cron turns % into a newline
    if "\n" in command or len(command.encode()) > MAX_CRON_COMMAND_LENGTH:
        raise AutoBackupError(Messages.CRON_COMMAND_INVALID.format(command=command))
    return f"{interval} {command} {CRON_MARKER}"


def is_our_line(line: str) -> bool:
    line = line.strip()
    return line.endswith(f" {CRON_MARKER}") and not line.startswith("#")


def replace_our_line(crontab: str, new_line: str | None) -> str:
    """
    Add, replace or remove shallow-backup's line, and keep everything else exactly as it is.
    python-crontab isn't used for this, because it loses some variables (like `A = b`) and
    reformats other jobs.
    """
    lines = [
        line for line in crontab.splitlines(keepends=True) if not is_our_line(line)
    ]
    if new_line:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        lines.append(new_line + "\n")
    return "".join(lines)


def run_crontab(*args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            ["crontab", *args],
            input=stdin,
            capture_output=True,
            encoding="utf-8",
            errors="surrogateescape",
            env={**os.environ, "LC_ALL": "C"},
            check=False,
        )
    except FileNotFoundError as err:
        raise AutoBackupError(Messages.CRONTAB_NOT_INSTALLED) from err


def read_crontab() -> str:
    result = run_crontab("-l")
    if result.returncode == 0:
        return result.stdout
    if "no crontab for" in result.stderr:
        return ""
    # Don't guess that it's empty, or writing it would delete the user's jobs
    raise AutoBackupError(Messages.CRONTAB_FAILED.format(error=result.stderr.strip()))


def update_schedule(dry_run: bool = False) -> int:
    """
    Make the crontab match the config.
    :return: Exit code
    """
    try:
        settings = get_settings(get_config())
        new_line = (
            cron_line(settings.interval) if settings and settings.interval else None
        )
        current = read_crontab()
        updated = replace_our_line(current, new_line)
        our_lines = [line.strip() for line in current.splitlines() if is_our_line(line)]
        if our_lines == ([new_line] if new_line else []):
            message = (
                Messages.SCHEDULE_UP_TO_DATE if new_line else Messages.NOT_SCHEDULED
            )
            print_blue_bold(message.format(path=get_config_path()))
            return 0
        if dry_run:
            if new_line:
                print_path_yellow(Messages.DRY_RUN_SCHEDULE, new_line)
            else:
                print_yellow_bold(Messages.DRY_RUN_UNSCHEDULE)
            return 0
        result = run_crontab("-", stdin=updated)
        if result.returncode != 0:
            raise AutoBackupError(
                Messages.CRONTAB_FAILED.format(error=result.stderr.strip())
            )
    except AutoBackupError as err:
        print_red_bold(str(err))
        return 1
    if new_line:
        print_path_blue(Messages.SCHEDULED, new_line)
        print_path_blue(Messages.AUTO_BACKUP_LOG, str(log_path()))
        if sys.platform == "darwin":
            print_yellow_bold(Messages.SCHEDULE_MACOS_NOTE)
    else:
        print_blue_bold(Messages.UNSCHEDULED)
    return 0


# Backup


def newer_in_repo(dotfiles_path: str, deletes_missing: bool) -> list[str]:
    """
    Dotfiles that changed in the repo since they were last synced with this computer. Backing
    up would revert them.
    :param deletes_missing: The backup deletes dotfiles that aren't on this computer.
    """
    plan = make_plan(
        DotfilesRepo(dotfiles_path),
        os.path.expanduser("~"),
        get_config(),
        config_repo_path(),
    )
    return [
        item.path
        for item in plan.of_kind(FROM_REPO, MERGED, CONFLICT)
        if item.path not in plan.no_install
        and item.repo != plan.installed.get(item.path)
        and (deletes_missing or item.path in plan.installed)
    ]


def prepare_auto_backup(repo_path: str, dotfiles_path: str) -> Settings:
    """
    Check that it's safe to back up when nobody is there to look at the changes. Exits if not.
    :param repo_path: The backup's repo. The same as dotfiles_path in dotfiles-only mode.
    """
    try:
        settings = get_settings(get_config())
        if settings is None:
            raise AutoBackupError(Messages.AUTO_BACKUPS_NOT_CONFIGURED)
        if not os.path.exists(os.path.join(repo_path, ".git")):
            raise AutoBackupError(Messages.AUTO_BACKUP_NO_REPO.format(path=repo_path))
        newer = newer_in_repo(dotfiles_path, deletes_missing=repo_path != dotfiles_path)
        if newer:
            raise AutoBackupError(
                Messages.AUTO_BACKUP_NEWER_IN_REPO.format(files=", ".join(newer))
            )
    except (AutoBackupError, SyncError) as err:
        print_red_bold(str(err))
        sys.exit(1)
    return settings
