"""
Files about this computer, in $XDG_STATE_HOME/shallow-backup: the log and the result of
automatic backups, and a lock that keeps two runs from changing the backup at once.
"""

import json
import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple

from filelock import FileLock, Timeout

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

_lock: FileLock | None = None


def acquire_lock(timeout: float | None = None) -> None:
    """
    Wait until no other run is changing the backup. The system releases the lock if
    shallow-backup is killed.
    :param timeout: Exit after this many seconds. Otherwise, wait until Ctrl-C.
    """
    global _lock
    if _lock:
        return
    try:
        create_state_dir()
        # The fallback wouldn't be released if shallow-backup is killed
        lock = FileLock(
            state_dir() / "lock", thread_local=False, fallback_to_soft=False
        )
        try:
            lock.acquire(timeout=0)
        except Timeout:
            print_yellow_bold(Messages.WAITING_FOR_OTHER_RUN)
            lock.acquire(timeout=-1 if timeout is None else timeout)
    except Timeout:
        print_red_bold(Messages.OTHER_RUN_TOO_SLOW)
        sys.exit(1)
    except OSError as err:
        print_yellow_bold(Messages.STATE_NOT_SAVED.format(error=err))
        return
    _lock = lock


def release_lock() -> None:
    global _lock
    if _lock:
        _lock.release()
        _lock = None


@contextmanager
def locked():
    """Hold the lock, unless this run already does."""
    if _lock:
        yield
        return
    acquire_lock()
    try:
        yield
    finally:
        release_lock()
