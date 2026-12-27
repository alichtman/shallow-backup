"""
Schedules backups on Linux, with a systemd user service and timer. A backup that was missed
because the computer was asleep or off runs once, as soon as the timer is active again.
"""

import os
import re
import shlex
import subprocess
from contextlib import suppress
from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path

from ..messages import Messages
from .interval import Interval, Values, parse_interval
from .job import SCHEDULE_VARIABLE, AutoBackupError, Job

SERVICE_NAME = "shallow-backup.service"
TIMER_NAME = "shallow-backup.timer"
# The first one with everything that's used here. The newest is the : in ExecStart.
MIN_VERSION = 244
WEEKDAYS = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")

SERVICE = """\
# Written by shallow-backup --auto-backup-on
[Unit]
Description=Automatic backup with shallow-backup

[Service]
Type=oneshot
ExecStart={command}
{environment}
StandardOutput=append:{log}
StandardError=append:{log}
"""
TIMER = """\
# Written by shallow-backup --auto-backup-on
[Unit]
Description=Automatic backups with shallow-backup

[Timer]
{calendar}
Persistent=true
AccuracySec=1s

[Install]
WantedBy=timers.target
"""


def calendar_expressions(interval: Interval) -> list[str]:
    """
    Translate an interval to OnCalendar. Days and weekdays get separate expressions, because
    systemd needs both of them to match if they're in the same one.
    """

    def values(numbers: Values) -> str:
        return "*" if numbers is None else ",".join(map(str, numbers))

    month = values(interval.months)
    time = f"{values(interval.hours)}:{values(interval.minutes)}:00"
    expressions = []
    if interval.days is not None or interval.weekdays is None:
        expressions.append(f"*-{month}-{values(interval.days)} {time}")
    if interval.weekdays is not None:
        weekdays = ",".join(WEEKDAYS[day] for day in interval.weekdays)
        expressions.append(f"{weekdays} *-{month}-* {time}")
    return expressions


def exec_start(command: tuple[str, ...]) -> str:
    """
    A shell starts the program, because systemd refuses quotes and backslashes in its path, but
    not in arguments. The : keeps systemd from replacing variables like $HOME.
    """
    shell = (":/bin/sh", "-c", 'exec "$0" "$@"')
    return " ".join(map(quote, (*shell, *command)))


def quote(text: str) -> str:
    """Quote an item in a unit file. % would start a specifier."""
    text = text.replace("\\", r"\\").replace('"', r"\"").replace("%", "%%")
    return f'"{text}"'


def unit_files(job: Job) -> dict[str, str]:
    environment = {**job.environment, SCHEDULE_VARIABLE: job.interval}
    service = SERVICE.format(
        command=exec_start(job.command),
        environment="\n".join(
            f"Environment={quote(f'{name}={value}')}"
            for name, value in environment.items()
        ),
        log=str(job.log).replace("%", "%%"),
    )
    timer = TIMER.format(
        calendar="\n".join(
            f"OnCalendar={expression}"
            for expression in calendar_expressions(parse_interval(job.interval))
        )
    )
    return {SERVICE_NAME: service, TIMER_NAME: timer}


class SystemdScheduler:
    name = "systemd"

    def run(self, *command: str) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(
                command,
                capture_output=True,
                text=True,
                errors="replace",
                check=False,
                # So that times are in a time zone that can be read
                env={**os.environ, "TZ": "UTC"},
            )
        except OSError as err:
            raise self.error(err) from err

    def systemctl(self, *args: str) -> str:
        result = self.run("systemctl", "--user", *args)
        if result.returncode != 0:
            raise self.error((result.stderr or result.stdout).strip())
        return result.stdout

    def error(self, reason) -> AutoBackupError:
        return AutoBackupError(
            Messages.SCHEDULER_FAILED.format(scheduler=self.name, error=reason)
        )

    @cached_property
    def directory(self) -> Path:
        """
        Where systemd looks for the user's units. Only systemd knows, because its
        $XDG_CONFIG_HOME can be different from this shell's.
        """
        result = self.run(
            "systemctl", "--user", "show", "--property=UnitPath", "--value"
        )
        if result.returncode != 0:
            raise AutoBackupError(
                Messages.SYSTEMD_NOT_WORKING.format(error=result.stderr.strip())
            )
        # Older versions can't show paths with spaces
        if "[unprintable]" not in result.stdout:
            for path in shlex.split(result.stdout):
                # The user's own directory is before the ones for all users
                if path.endswith("/systemd/user"):
                    return Path(re.sub(r"\\([$`])", r"\1", path))
        config_home = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
        return Path(config_home, "systemd", "user")

    @property
    def enabled_link(self) -> Path:
        """What systemctl enable makes, so that the timer starts at login."""
        return self.directory / "timers.target.wants" / TIMER_NAME

    def read_files(self) -> dict[str, str]:
        """The unit files that exist."""
        files = {}
        for name in (SERVICE_NAME, TIMER_NAME):
            with suppress(OSError, ValueError):
                files[name] = (self.directory / name).read_text()
        return files

    def timer_state(self) -> dict[str, str]:
        """Doesn't fail if there's no timer, but does if systemd can't be reached."""
        output = self.systemctl(
            "show", "--property=ActiveState,UnitFileState", TIMER_NAME
        )
        return dict(line.split("=", 1) for line in output.splitlines() if "=" in line)

    def is_active(self) -> bool:
        state = self.timer_state()
        return (state.get("ActiveState"), state.get("UnitFileState")) == (
            "active",
            "enabled",
        )

    def write_files(self, files: dict[str, str]) -> None:
        """Only replaces files that are different, and only once all of them are written."""
        old = self.read_files()
        changed = {
            self.directory / name: contents
            for name, contents in files.items()
            if old.get(name) != contents
        }
        new = {path: path.with_name(f"{path.name}.new") for path in changed}
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            for path, contents in changed.items():
                new[path].write_text(contents)
            for path in changed:
                new[path].replace(path)
        except OSError as err:
            raise self.error(err) from err
        finally:
            for path in new.values():
                with suppress(OSError):
                    path.unlink(missing_ok=True)

    def start_timer(self) -> None:
        """The timer has to be stopped."""
        # Forget the last run. Otherwise, a backup can start right away, as if it had been missed.
        self.systemctl("clean", "--what=state", TIMER_NAME)
        self.systemctl("enable", "--quiet", TIMER_NAME)
        self.systemctl("start", TIMER_NAME)
        if not self.is_active():
            raise self.error(f"{TIMER_NAME} isn't active.")

    def stop_timer(self) -> None:
        """Works without its file too, because systemd keeps running a timer without one."""
        if self.timer_state().get("ActiveState") != "inactive":
            self.systemctl("stop", TIMER_NAME)
        self.reset_failed()

    def reset_failed(self) -> None:
        # Units that failed stay loaded until then. Fails if they aren't loaded.
        for name in (TIMER_NAME, SERVICE_NAME):
            self.run("systemctl", "--user", "reset-failed", name)

    def remove(self, *paths: Path) -> None:
        try:
            for path in paths:
                path.unlink(missing_ok=True)
        except OSError as err:
            raise self.error(err) from err

    def put_back(self, old: dict[str, str], enabled: bool, active: bool) -> None:
        """Undo a failed installation. The old files are never deleted."""
        if not old:
            self.uninstall()
            return
        self.write_files(old)
        self.remove(
            *(self.directory / name for name in {SERVICE_NAME, TIMER_NAME} - old.keys())
        )
        self.stop_timer()
        self.systemctl("daemon-reload")
        if active:
            self.start_timer()
        elif not enabled:
            self.remove(self.enabled_link)

    # The interface in job.py

    def check(self, job: Job) -> None:
        texts = (*job.command, *job.environment.values(), str(job.log))
        if any(re.search(r"[\x00-\x08\x0a-\x1f\x7f]", text) for text in texts):
            raise self.error(
                "There's a line break or another control character in a path or variable."
            )
        unit_files(job)
        version = re.match(r"systemd (\d+)", self.run("systemctl", "--version").stdout)
        if version and int(version[1]) < MIN_VERSION:
            raise AutoBackupError(
                Messages.SYSTEMD_TOO_OLD.format(
                    needed=MIN_VERSION, installed=version[1]
                )
            )
        _ = self.directory  # Fails if systemd doesn't work for this user

    def install(self, job: Job) -> None:
        self.check(job)
        old = self.read_files()
        was_active = self.is_active()
        was_enabled = self.enabled_link.is_symlink()
        try:
            # systemd doesn't create the directory
            job.log.parent.mkdir(parents=True, exist_ok=True)
            # Before the files change, because a running timer could start a backup then
            self.stop_timer()
            self.write_files(unit_files(job))
            self.systemctl("daemon-reload")
            self.start_timer()
        except BaseException as err:
            self.put_back(old, was_enabled, was_active)
            if isinstance(err, OSError):
                raise self.error(err) from err
            raise

    def uninstall(self) -> None:
        if not self.has_leftovers():
            return
        self.stop_timer()
        if TIMER_NAME in self.read_files():
            # Deletes the time of the last run. start_timer() does it too, so it can fail here.
            self.run("systemctl", "--user", "clean", "--what=state", TIMER_NAME)
        # Not with systemctl disable, which needs the timer's file
        self.remove(
            self.enabled_link,
            self.directory / SERVICE_NAME,
            self.directory / TIMER_NAME,
        )
        with suppress(OSError):  # Other timers can be in it
            self.enabled_link.parent.rmdir()
        self.systemctl("daemon-reload")
        self.reset_failed()

    def is_installed(self, job: Job | None = None) -> bool:
        files = self.read_files()
        if len(files) != 2 or (job and files != unit_files(job)):
            return False
        return self.is_active()

    def has_leftovers(self) -> bool:
        return (
            bool(self.read_files())
            or self.enabled_link.is_symlink()
            or self.timer_state().get("ActiveState") != "inactive"
        )

    def installed_interval(self) -> str | None:
        if not self.is_installed():
            return None
        service = self.read_files().get(SERVICE_NAME, "")
        match = re.search(
            rf'^Environment="{SCHEDULE_VARIABLE}=(.+)"$', service, re.MULTILINE
        )
        return match and match[1]

    def next_run(self) -> datetime | None:
        """
        From systemd, because it can be different from what the crontab syntax says: systemd
        skips times that don't exist when daylight saving time starts, and doesn't use this
        shell's $TZ.
        """
        output = self.systemctl(
            "show", "--property=NextElapseUSecRealtime", "--value", TIMER_NAME
        )
        found = re.search(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", output)
        if not found:
            return None
        return datetime.fromisoformat(found[0]).replace(tzinfo=UTC).astimezone()

    def run_now(self) -> None:
        # Waits until it ends. Also fails if the backup does, which its result says better.
        self.run("systemctl", "--user", "start", SERVICE_NAME)

    def note(self) -> str | None:
        user = str(os.getuid())
        result = self.run("loginctl", "show-user", user, "--property=Linger", "--value")
        return Messages.LINGER_NOTE if result.stdout.strip() == "no" else None
