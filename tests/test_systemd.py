import json
import os
import subprocess
import time
from importlib import import_module
from pathlib import Path

import pytest
from click.testing import CliRunner

from shallow_backup import auto_backup
from shallow_backup.schedule import parse_interval
from shallow_backup.schedule.systemd import (
    SystemdScheduler,
    calendar_expressions,
    quote,
)

main = import_module("shallow_backup.__main__")


@pytest.mark.parametrize(
    ("text", "expressions"),
    [
        ("0 9 * * *", ["*-*-* 9:0:00"]),
        ("* * * * *", ["*-*-* *:*:00"]),
        ("*/20 9-11 * * *", ["*-*-* 9,10,11:0,20,40:00"]),
        ("0 9 * jan *", ["*-1-* 9:0:00"]),
        ("0 9 * * 7,mon", ["Sun,Mon *-*-* 9:0:00"]),
        # Either one. systemd would need both to match in the same expression.
        ("0 9 1,15 3 mon", ["*-3-1,15 9:0:00", "Mon *-3-* 9:0:00"]),
    ],
)
def test_calendar_expressions(text, expressions):
    assert calendar_expressions(parse_interval(text)) == expressions


def test_quote():
    assert quote(r'a "b" \c 5% $d') == r'"a \"b\" \\c 5%% $d"'


@pytest.fixture
def linux(sandbox, monkeypatch):
    monkeypatch.setattr("platform.system", lambda: "Linux")
    for name in (*auto_backup.VARIABLES, *auto_backup.XDG_DEFAULTS):
        monkeypatch.delenv(name, raising=False)
    sandbox.stub("shallow-backup")
    sandbox.units = sandbox.home / ".config" / "systemd" / "user"

    def run(*args, interval=None, exit_code=0):
        if interval:
            config = {**sandbox.read_config(), "auto-backups": {"schedule": interval}}
            sandbox.config_path.write_text(json.dumps(config))
        result = CliRunner().invoke(main.cli, args)
        assert result.exit_code == exit_code, (result.output, result.exception)
        return result.output

    sandbox.run = run
    return sandbox


TIMER, SERVICE = "shallow-backup.timer", "shallow-backup.service"


def units(directory):
    """Everything in the directory, also what isn't a unit file."""
    if not directory.exists():
        return {}
    return {
        str(path.relative_to(directory)): path.read_text() if path.is_file() else None
        for path in directory.rglob("*")
    }


def is_on(linux, systemd):
    """Active now and after the next login, with the files that systemd has loaded."""
    loaded = {path.name: path.read_text() for path in (systemd / "loaded").iterdir()}
    files = units(linux.units)
    return (
        (systemd / "active").exists()
        and (linux.units / "timers.target.wants" / TIMER).is_symlink()
        and loaded == {name: files[name] for name in (SERVICE, TIMER)}
    )


def test_schedule(linux, scheduler, monkeypatch):
    systemd = scheduler.systemd
    monkeypatch.setenv("GNUPGHOME", "/my 50% $keys")
    scheduler.linger.write_text("no\n")
    output = linux.run("--auto-backup-on", interval="0 9 * * *")
    assert "at 09:00 every day" in output
    assert "loginctl enable-linger" in output
    assert is_on(linux, systemd)
    service, timer = (units(linux.units)[name] for name in (SERVICE, TIMER))
    start = r'ExecStart=":/bin/sh" "-c" "exec \"$0\" \"$@\""'
    assert f'{start} "{linux.bin}/shallow-backup" "--auto-backup"\n' in service
    assert 'Environment="GNUPGHOME=/my 50%% $keys"\n' in service
    assert f"StandardOutput=append:{linux.home}/.local/state/" in service
    assert "OnCalendar=*-*-* 9:0:00\nPersistent=true\n" in timer
    assert "already on" in linux.run("--auto-backup-on")
    assert auto_backup.describe_schedule() == "at 09:00 every day"

    scheduler.linger.write_text("yes\n")
    assert "enable-linger" not in linux.run("--auto-backup-on", interval="@hourly")
    assert is_on(linux, systemd)
    linux.run("--auto-backup-off", "--dry-run")
    assert is_on(linux, systemd)
    (systemd / "service-failed").touch()
    linux.run("--auto-backup-off")
    assert units(linux.units) == {}
    assert list((systemd / "loaded").iterdir()) == []
    for state in ("active", "stamp", "caught-up", "service-failed"):
        assert not (systemd / state).exists()
    assert "aren't scheduled" in linux.run("--auto-backup-off")


def test_command_with_awkward_characters(tmp_path):
    """The shell in ExecStart starts the program, and doesn't change the arguments."""
    program = tmp_path / """a 'b' "c" $HOME \\d"""
    program.write_text('#!/bin/sh\nprintf "%s|" "$@"\n')
    program.chmod(0o755)
    command = ["/bin/sh", "-c", 'exec "$0" "$@"', str(program), "$HOME", '"x" y']
    assert subprocess.check_output(command, text=True) == '$HOME|"x" y|'


def test_next_run_is_from_systemd(linux, scheduler, monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    try:
        output = linux.run("--auto-backup-on", interval="0 9 * * *")
    finally:
        monkeypatch.delenv("TZ")
        time.tzset()
    assert "Monday, 2027-01-04 04:00 EST" in output


@pytest.mark.parametrize("step", ["daemon-reload", "clean", "enable", "start"])
def test_failed_installation_puts_the_old_schedule_back(linux, scheduler, step):
    systemd = scheduler.systemd
    (systemd / f"fail-{step}").touch()
    output = linux.run("--auto-backup-on", interval="@daily", exit_code=1)
    assert f"{step} refused" in output
    assert units(linux.units) == {}
    assert not (systemd / "active").exists()

    linux.run("--auto-backup-on")
    before = units(linux.units)
    (systemd / f"fail-{step}").touch()
    output = linux.run("--auto-backup-on", interval="@hourly", exit_code=1)
    assert "automatic backups are off" not in output
    assert units(linux.units) == before
    assert is_on(linux, systemd)
    assert not (systemd / "caught-up").exists()


def test_full_disk(linux, scheduler, monkeypatch):
    def write_text(path, contents):
        if path.suffix == ".new":
            path.touch()
            raise OSError(28, "No space left on device")
        return real(path, contents)

    real = Path.write_text
    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_text", write_text)
        linux.config_path.write_text(
            json.dumps({**linux.read_config(), "auto-backups": {"schedule": "@daily"}})
        )
        assert "No space" in linux.run("--auto-backup-on", exit_code=1)
        assert units(linux.units) == {}
    linux.run("--auto-backup-on")
    before = units(linux.units)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_text", write_text)
        output = linux.run("--auto-backup-on", interval="@hourly", exit_code=1)
    assert "No space" in output
    assert units(linux.units) == before
    assert is_on(linux, scheduler.systemd)


def test_interrupted_twice(linux, monkeypatch):
    """The old files are still there, and the user is told that the schedule is off."""
    linux.run("--auto-backup-on", interval="@daily")
    before = units(linux.units)

    def interrupt(_):
        raise KeyboardInterrupt

    monkeypatch.setattr(SystemdScheduler, "start_timer", interrupt)
    output = linux.run("--auto-backup-on", interval="@hourly", exit_code=1)
    assert "automatic backups are off" in output
    assert units(linux.units) == before


def test_files_deleted_by_hand(linux, scheduler):
    systemd = scheduler.systemd
    for command in ("--auto-backup-on", "--auto-backup-off"):
        linux.run("--auto-backup-on", interval="@daily")
        for name in (SERVICE, TIMER):
            (linux.units / name).unlink()
        output = linux.run(command)
        assert "aren't scheduled" not in output
        # It would run as if a backup had been missed
        assert not (systemd / "caught-up").exists()
        assert (systemd / "active").exists() == (command == "--auto-backup-on")
    assert units(linux.units) == {}


def test_timer_that_failed(linux, scheduler):
    linux.run("--auto-backup-on", interval="@daily")
    (scheduler.systemd / "active").unlink()
    (scheduler.systemd / "timer-failed").touch()
    linux.run("--auto-backup-on")
    assert is_on(linux, scheduler.systemd)
    assert not (scheduler.systemd / "caught-up").exists()


def test_systemd_that_does_not_work(linux, scheduler):
    broken = scheduler.systemd / "broken"
    broken.touch()
    output = linux.run("--auto-backup-on", interval="@daily", exit_code=1)
    assert "doesn't work for your user" in output
    assert "Failed to connect to bus" in output
    assert units(linux.units) == {}

    broken.unlink()
    linux.run("--auto-backup-on")
    broken.touch()
    # It could still be running
    assert "unknown" in auto_backup.describe_schedule()
    assert "doesn't work" in linux.run("--auto-backup-off", exit_code=1)


def test_old_version(linux, scheduler):
    (scheduler.systemd / "version").write_text("239")
    output = linux.run("--auto-backup-on", interval="@daily", exit_code=1)
    assert "systemd 244 or newer" in output
    assert units(linux.units) == {}


def test_no_systemd(linux, monkeypatch):
    monkeypatch.setattr("shallow_backup.schedule.which", lambda _: None)
    output = linux.run("--auto-backup-on", interval="@daily", exit_code=1)
    assert "neither" in output


@pytest.mark.parametrize("name", ["config", "my $config"])
def test_directory_is_from_systemd(linux, scheduler, monkeypatch, tmp_path, name):
    """The shell can have another $XDG_CONFIG_HOME, or none."""
    directory = tmp_path / name / "systemd" / "user"
    (scheduler.systemd / "directory").write_text(str(directory))
    shown = str(directory).replace("$", r"\$")
    (scheduler.systemd / "unit-path").write_text(
        f'"{shown}.control" "{shown}" /etc/systemd/user\n'
    )
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "other"))
    linux.run("--auto-backup-on", interval="@daily")
    assert (directory / TIMER).exists()
    monkeypatch.delenv("XDG_CONFIG_HOME")
    linux.run("--auto-backup-off")
    assert units(directory) == {}


def test_directory_that_old_versions_cannot_show(linux, scheduler, monkeypatch):
    (scheduler.systemd / "unit-path").write_text("[unprintable] /etc/systemd/user\n")
    assert SystemdScheduler().directory == linux.units
    monkeypatch.setenv("XDG_CONFIG_HOME", "/my config")
    assert SystemdScheduler().directory == Path("/my config/systemd/user")


@pytest.mark.parametrize("name", ["XDG_STATE_HOME", "GIT_SSH_COMMAND"])
def test_line_break(linux, monkeypatch, name):
    monkeypatch.setenv(name, os.path.join(linux.home, "a\nb"))
    assert "line break" in linux.run("--auto-backup-on", interval="@daily", exit_code=1)
    assert units(linux.units) == {}
