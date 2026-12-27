"""
Automatic backups: --auto-backup backs up without asking anything, and --auto-backup-on
makes the operating system run it. Both use auto-backups in the config.
"""

import os
import platform
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime
from shutil import which
from typing import NamedTuple

import click

from .config import ConfigKeys, config_repo_path, get_config, get_config_path
from .git_wrapper import DotfilesRepo, SyncError
from .messages import Messages
from .printing import (
    print_blue_bold,
    print_details,
    print_path_yellow,
    print_red_bold,
    print_yellow_bold,
    printed_errors,
)
from .schedule import (
    SCHEDULE_VARIABLE,
    AutoBackupError,
    Job,
    Scheduler,
    get_scheduler,
    parse_interval,
)
from .state import locked, log_path, read_last_run, release_lock, save_last_run
from .sync.merge import CONFLICT, FROM_REPO, MERGED
from .sync.plan import make_plan
from .utils import contract_home

# When the log gets bigger than this, only the last half of it is kept
MAX_LOG_SIZE = 1_000_000
# A scheduled backup that hangs would keep the lock, and nobody would be told about it
RUN_LIMIT_SECONDS = 15 * 60
# Notifications only have room for a few lines
MAX_REASON_LENGTH = 120
SYSTEM_PATH = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")
# Schedulers don't have the variables from the user's shell. These are where shallow-backup, and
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
# These are only needed if they aren't the default
XDG_DEFAULTS = {
    "XDG_CONFIG_HOME": "~/.config",
    "XDG_DATA_HOME": "~/.local/share",
    "XDG_CACHE_HOME": "~/.cache",
    "XDG_STATE_HOME": "~/.local/state",
}


class Settings(NamedTuple):
    interval: str | None
    push: bool


def get_settings(config: dict) -> Settings | None:
    """Read auto-backups from the config. None if it isn't there."""
    settings = config.get(ConfigKeys.AUTO_BACKUPS)
    if settings is None:
        return None
    if not isinstance(settings, dict):
        raise AutoBackupError(Messages.AUTO_BACKUPS_INVALID)
    # Otherwise, a typo would turn off the schedule
    known = {ConfigKeys.AUTO_BACKUPS_SCHEDULE, ConfigKeys.AUTO_BACKUPS_PUSH}
    if unknown := settings.keys() - known:
        raise AutoBackupError(
            Messages.AUTO_BACKUPS_UNKNOWN.format(
                unknown=", ".join(sorted(unknown)), known=", ".join(sorted(known))
            )
        )
    interval = settings.get(ConfigKeys.AUTO_BACKUPS_SCHEDULE)
    if interval is not None:
        interval = parse_interval(interval).text
    push = settings.get(ConfigKeys.AUTO_BACKUPS_PUSH, False)
    if not isinstance(push, bool):
        raise AutoBackupError(Messages.AUTO_BACKUPS_INVALID_PUSH.format(value=push))
    return Settings(interval, push)


# Running


_run_started = False


def start_log_entry(dry_run: bool = False) -> None:
    """Print when the backup started, and keep the log from growing forever."""
    global _run_started
    _run_started = not dry_run
    printed_errors.clear()
    # Otherwise, the output of git and other programs is logged before ours
    sys.stdout.reconfigure(line_buffering=True)
    log = log_path()
    try:
        if not dry_run and log.stat().st_size > MAX_LOG_SIZE:
            _, _, end = log.read_bytes()[-MAX_LOG_SIZE // 2 :].partition(b"\n")
            # In place, because the scheduler has it open
            log.write_bytes(end)
    except OSError:
        pass  # There's no log, or it can't be changed. Back up anyway.
    now = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    print_blue_bold(Messages.AUTO_BACKUP_STARTED.format(time=now))


def limit_run_time() -> None:
    """Stop a scheduled backup if it takes too long. Call this once it has the lock."""

    def stop(*_):
        print_red_bold(Messages.AUTO_BACKUP_TOO_SLOW)
        sys.exit(1)

    if os.environ.get(SCHEDULE_VARIABLE):
        signal.signal(signal.SIGALRM, stop)
        signal.alarm(RUN_LIMIT_SECONDS)


@contextmanager
def report_result():
    """When an automatic backup ends, however it ends, save the result and show failures."""
    global _run_started
    _run_started = False
    exit_code = 1
    crash = None
    try:
        yield
        exit_code = 0
    except SystemExit as err:
        if _run_started and err.code is None:
            # Something else ended the run, before the backup returned its exit code
            sys.exit(exit_code)
        exit_code = err.code if isinstance(err.code, int) else int(err.code is not None)
        raise
    except Exception as err:
        crash = f"{type(err).__name__}: {err}"
        raise
    finally:
        signal.alarm(0)
        release_lock()
        if _run_started:
            _run_started = False
            save_last_run(exit_code)
            if exit_code and os.environ.get(SCHEDULE_VARIABLE):
                notify(
                    Messages.AUTO_BACKUP_FAILED_TITLE,
                    Messages.AUTO_BACKUP_FAILED_DETAILS.format(
                        reason=failure_reason(crash)
                    ),
                )


def failure_reason(crash: str | None) -> str:
    """One short line. The first error is usually the cause of the others."""
    errors = [error for error in printed_errors if not error.startswith("WARNING")]
    error = crash or next(iter(errors), Messages.AUTO_BACKUP_FAILED_UNKNOWN)
    line = error.strip().partition("\n")[0].removeprefix("ERROR: ")
    if len(line) > MAX_REASON_LENGTH:
        return line[: MAX_REASON_LENGTH - 3] + "..."
    return line


def notify(title: str, message: str) -> None:
    """
    Show a desktop notification, if that's possible. It has to say what's wrong, because
    clicking it can't open the log: on macOS, it opens Script Editor.
    """
    if platform.system() == "Darwin":
        # The text is an argument, so it can't be read as AppleScript
        script = "display notification (item 1 of argv) with title (item 2 of argv)"
        command = ["osascript", "-e", "on run argv", "-e", script, "-e", "end run"]
        command += [message, title]
    else:
        command = ["notify-send", "--app-name=shallow-backup", title, message]
    try:
        subprocess.run(command, capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        pass


# Schedule


def job_path() -> str:
    """The user's $PATH, because conditions in the config can use any program in it."""
    current = os.environ.get("PATH", "").split(os.pathsep)
    directories = [d for d in current if os.path.isabs(d)]
    return os.pathsep.join(dict.fromkeys([*directories, *SYSTEM_PATH]))


def make_job(interval: str) -> Job:
    """What the scheduler has to run, with the variables from this shell that it needs."""
    environment = {"PATH": job_path()}
    environment.update((v, os.environ[v]) for v in VARIABLES if os.getenv(v))
    environment.update(
        (name, os.environ[name])
        for name, default in XDG_DEFAULTS.items()
        if os.getenv(name) not in (None, "", os.path.expanduser(default))
    )
    executable = which("shallow-backup")
    program = (
        [os.path.abspath(executable)]
        if executable
        else [sys.executable, "-m", "shallow_backup"]
    )
    return Job(interval, (*program, "--auto-backup"), environment, log_path())


def print_schedule(scheduler: Scheduler, title: str, interval: str) -> None:
    details = {Messages.SCHEDULE_LABEL: parse_interval(interval).describe()}
    if next_run := scheduler.next_run():
        details[Messages.NEXT_RUN_LABEL] = next_run.strftime(
            "%A, %Y-%m-%d %H:%M %Z"
        ).strip()
    details[Messages.LOGS_LABEL] = contract_home(str(log_path()))
    print_details(title, details)


def schedule(scheduler: Scheduler, interval: str) -> None:
    """Install the schedule on this computer, and say when it runs."""
    # Replacing the schedule would stop a backup that it's running
    with locked():
        was_installed = scheduler.is_installed()
        try:
            scheduler.install(make_job(interval))
        except BaseException as err:  # Ctrl-C can also interrupt putting it back
            if was_installed and is_lost(scheduler):
                message = f"{err}\n{Messages.SCHEDULE_LOST}".strip()
                raise AutoBackupError(message) from err
            raise
    print_schedule(scheduler, Messages.SCHEDULED, interval)
    if note := scheduler.note():
        print_yellow_bold(note)


def is_lost(scheduler: Scheduler) -> bool:
    try:
        return not scheduler.is_installed()
    except AutoBackupError:
        return True


def unschedule(scheduler: Scheduler) -> None:
    with locked():
        scheduler.uninstall()
    print_blue_bold(Messages.UNSCHEDULED)


def exit_code_of(change: Callable[[], None]) -> int:
    """Print the error if a change to the schedule fails."""
    try:
        change()
    except AutoBackupError as err:
        print_red_bold(str(err))
        return 1
    return 0


def turn_on(dry_run: bool = False) -> int:
    """
    Install the schedule from the config on this computer, or change it to match.
    :return: Exit code
    """

    def install():
        scheduler = get_scheduler()
        settings = get_settings(get_config())
        if not (settings and settings.interval):
            raise AutoBackupError(Messages.NO_SCHEDULE.format(path=get_config_path()))
        job = make_job(settings.interval)
        scheduler.check(job)
        if scheduler.is_installed(job):
            print_schedule(scheduler, Messages.SCHEDULE_UP_TO_DATE, settings.interval)
        elif dry_run:
            description = parse_interval(settings.interval).describe()
            print_path_yellow(Messages.DRY_RUN_SCHEDULE, description)
        else:
            schedule(scheduler, settings.interval)

    return exit_code_of(install)


def turn_off(dry_run: bool = False) -> int:
    """
    Stop automatic backups on this computer, without changing the config.
    :return: Exit code
    """

    def remove():
        scheduler = get_scheduler()
        if not scheduler.has_leftovers():
            print_blue_bold(Messages.NOT_SCHEDULED)
        elif dry_run:
            print_yellow_bold(Messages.DRY_RUN_UNSCHEDULE)
        else:
            unschedule(scheduler)

    return exit_code_of(remove)


def describe_schedule() -> str:
    """The state of automatic backups on this computer, for the menu."""
    try:
        scheduler = get_scheduler()
    except AutoBackupError:
        return Messages.STATE_NOT_SUPPORTED
    try:
        settings = get_settings(get_config())
        configured = settings.interval if settings else None
        installed = scheduler.installed_interval()
        if installed is None:
            return Messages.STATE_NOT_INSTALLED if configured else Messages.STATE_OFF
        description = parse_interval(installed).describe()
    except AutoBackupError:
        return Messages.STATE_ERROR
    if configured is None:
        return Messages.STATE_NOT_IN_CONFIG.format(schedule=description)
    if configured != installed:
        return Messages.STATE_CONFIG_CHANGED.format(schedule=description)
    return description


def run_scheduled_backup(dry_run: bool = False) -> int:
    """
    Run the backup through the scheduler, to test that it works there too.
    :return: Exit code
    """

    def run():
        scheduler = get_scheduler()
        if not scheduler.is_installed():
            raise AutoBackupError(Messages.STATE_NOT_INSTALLED_ERROR)
        if dry_run:
            print_yellow_bold(Messages.DRY_RUN_RUN_NOW)
            return
        print_blue_bold(Messages.RUNNING_NOW.format(scheduler=scheduler.name))
        started = time.time()
        scheduler.run_now()
        print_last_log_entry()
        result = read_last_run()
        if result is None or result.finished < started:
            raise AutoBackupError(Messages.RUN_DID_NOT_START.format(path=log_path()))
        if result.exit_code:
            raise AutoBackupError(Messages.AUTO_BACKUP_FAILED.format(path=log_path()))
        print_blue_bold(Messages.RUN_WORKED)

    return exit_code_of(run)


def print_last_log_entry() -> None:
    try:
        lines = log_path().read_text(errors="replace").splitlines()
    except OSError:
        return
    marker = Messages.AUTO_BACKUP_STARTED.partition("{")[0].strip()
    starts = [number for number, line in enumerate(lines) if marker in line]
    print("\n".join(lines[starts[-1] if starts else -50 :]))


def show_logs() -> int:
    """
    Open the log in $PAGER, at the end. Prints it if this isn't a terminal.
    :return: Exit code
    """
    try:
        log = log_path().read_text(errors="replace")
    except FileNotFoundError:
        print_path_yellow(Messages.NO_LOG, str(log_path()))
        return 1
    lines = [log.strip("\n"), ""]
    if result := read_last_run():
        when = datetime.fromtimestamp(result.finished).strftime("%Y-%m-%d %H:%M")
        message = (
            Messages.LAST_RUN_FAILED if result.exit_code else Messages.LAST_RUN_WORKED
        )
        lines.append(message.format(time=when))
    lines.append(f"{Messages.LOGS_LABEL} {log_path()}")
    # Like git, show colors, and don't wait for a key if everything fits on the screen. Pagers
    # that use less, such as bat, read this too. Others start at the beginning.
    os.environ["LESS"] = f"{os.environ.get('LESS') or '-FRX'} +G"
    click.echo_via_pager("\n".join(lines), color=sys.stdout.isatty())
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
