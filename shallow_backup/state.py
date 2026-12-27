"""
Files about this computer, in $XDG_STATE_HOME/shallow-backup: the log and the result of
automatic backups, and a lock that keeps two runs from changing the backup at once.
"""

import fcntl
import json
import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple

from .messages import Messages
from .printing import print_red_bold, print_yellow_bold

# How long an automatic backup waits for another run, which can be waiting for an answer
AUTO_BACKUP_LOCK_TIMEOUT_SECONDS = 600


def state_dir() -> Path:
    state_home = os.environ.get("XDG_STATE_HOME") or os.path.expanduser(
        "~/.local/state"
    )
    return Path(state_home, "shallow-backup")


def create_state_dir() -> None:
    """Only for this user, because the log can include what trufflehog found."""
    state_dir().mkdir(parents=True, exist_ok=True)
    state_dir().chmod(0o700)


def log_path() -> Path:
    """Where scheduled backups write their output."""
    return state_dir() / "auto-backup.log"


# Result of the last automatic backup


class LastRun(NamedTuple):
    finished: float
    exit_code: int


def last_run_path() -> Path:
    return state_dir() / "last-auto-backup.json"


def save_last_run(exit_code: int) -> None:
    try:
        create_state_dir()
        run = LastRun(time.time(), exit_code)
        last_run_path().write_text(json.dumps(run._asdict()))
    except OSError as err:
        print_yellow_bold(Messages.STATE_NOT_SAVED.format(error=err))


def read_last_run() -> LastRun | None:
    try:
        return LastRun(**json.loads(last_run_path().read_text()))
    except (OSError, ValueError, TypeError):
        return None


# Lock

_lock_file = None


def acquire_lock(timeout: float | None = None) -> None:
    """
    Wait until no other run is changing the backup. The system releases the lock if
    shallow-backup is killed.
    :param timeout: Exit after this many seconds. Otherwise, wait until Ctrl-C.
    """
    global _lock_file
    if _lock_file:
        return
    try:
        create_state_dir()
        file = open(state_dir() / "lock", "a")  # noqa: SIM115 - stays open
    except OSError as err:
        print_yellow_bold(Messages.STATE_NOT_SAVED.format(error=err))
        return
    started = time.monotonic()
    waiting = False
    try:
        while True:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if not waiting:
                    print_yellow_bold(Messages.WAITING_FOR_OTHER_RUN)
                    waiting = True
                if timeout is not None and time.monotonic() - started >= timeout:
                    print_red_bold(Messages.OTHER_RUN_TOO_SLOW)
                    sys.exit(1)
                time.sleep(0.2)
    except BaseException:
        file.close()
        raise
    _lock_file = file


def release_lock() -> None:
    global _lock_file
    if _lock_file:
        _lock_file.close()
        _lock_file = None


@contextmanager
def locked():
    """Hold the lock, unless this run already does."""
    if _lock_file:
        yield
        return
    acquire_lock()
    try:
        yield
    finally:
        release_lock()
