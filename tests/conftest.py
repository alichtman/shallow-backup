import json
import os
import plistlib
import sys
from types import SimpleNamespace

import inquirer
import pytest

from shallow_backup.config import get_config_path, get_default_config
from shallow_backup.schedule import SCHEDULE_VARIABLE
from shallow_backup.state import release_lock

FAKE_LAUNCHCTL = """#!/bin/sh
echo "launchctl $*" >> "{root}/launchctl.log"
case "$1" in
bootstrap)
	if [ -f "{root}/refuse" ]; then echo "Bootstrap failed: 5" >&2; exit 5; fi
	/bin/cp "$3" "{root}/loaded" ;;
bootout) /bin/rm "{root}/loaded" ;;
print) [ -f "{root}/loaded" ] || exit 113 ;;
kickstart) exec "{python}" "{root}/kickstart.py" ;;
esac
"""
# Runs the loaded job like launchd: with only its own variables, and output added to the log
FAKE_KICKSTART = """
import os, plistlib, subprocess
job = plistlib.load(open({loaded!r}, "rb"))
job_process = subprocess.Popen(
    job["ProgramArguments"],
    env={{"HOME": os.environ["HOME"], **job["EnvironmentVariables"]}},
    stdout=open(job["StandardOutPath"], "ab"),
    stderr=subprocess.STDOUT,
    start_new_session=True,
)
print("service spawned with pid:", job_process.pid)
"""

# Like the real one, it only knows the unit files that were there at the last daemon-reload, and
# keeps "active", "stamp" (the time of the last run) and "failed" separately. A timer that starts
# with a stamp could run a backup right away, so that makes "caught-up".
FAKE_SYSTEMCTL = """#!/bin/sh
cd "{root}/systemd" || exit 1
echo "systemctl $*" >> "{root}/systemctl.log"
if [ "$1" = --version ]; then echo "systemd $(/bin/cat version) (test)"; exit; fi
if [ -f broken ]; then echo "Failed to connect to bus" >&2; exit 1; fi
fail() {{ echo "$1" >&2; exit 1; }}
if [ -f "fail-$2" ]; then /bin/rm "fail-$2"; fail "$2 refused"; fi
units=$(/bin/cat directory 2>/dev/null || echo "$HOME/.config/systemd/user")
timer=shallow-backup.timer
wants=$units/timers.target.wants
for unit in "$@"; do :; done
case "$2" in
show)
	case "$*" in
	*UnitPath*)
		if [ -f unit-path ]; then /bin/cat unit-path
		else echo "$units.control /run/user/1/systemd/transient $units /etc/systemd/user"; fi ;;
	*NextElapse*) if [ -f active ]; then /bin/cat next; else echo; fi ;;
	*)
		if [ -f active ]; then echo ActiveState=active
		elif [ -f timer-failed ]; then echo ActiveState=failed
		else echo ActiveState=inactive; fi
		if [ -L "$wants/$timer" ]; then echo UnitFileState=enabled; else echo UnitFileState=; fi ;;
	esac ;;
daemon-reload) /bin/rm -rf loaded; /bin/mkdir loaded; /bin/cp "$units"/shallow-backup.* loaded 2>/dev/null; : ;;
enable)
	[ -f "$units/$timer" ] || fail "Unit $unit does not exist"
	/bin/mkdir -p "$wants"; /bin/ln -sf "$units/$timer" "$wants/$timer" ;;
start)
	[ -f "loaded/$unit" ] || fail "Unit $unit not found"
	if [ "$unit" = "$timer" ]; then
		[ -f loaded/shallow-backup.service ] || fail "unit to trigger not loaded"
		[ -f stamp ] && : > caught-up
		: > stamp; : > active
	fi ;;
stop) /bin/rm -f active ;;
clean)
	[ -f active ] || [ -f timer-failed ] && fail "Unit is not inactive"
	[ -f "loaded/$unit" ] || fail "Unit $unit not loaded"
	/bin/rm -f stamp ;;
reset-failed)
	if [ "$unit" = "$timer" ]; then /bin/rm -f timer-failed; else /bin/rm -f service-failed; fi ;;
*) fail "Unknown command $2" ;;
esac
"""


@pytest.fixture(autouse=True)
def scheduler(tmp_path_factory, monkeypatch):
    """
    Fake launchd, systemd and notifications, for every test, so that none of them can change
    the real ones.
    """
    root = tmp_path_factory.mktemp("scheduler")
    bin_dir = root / "bin"
    bin_dir.mkdir()
    (root / "kickstart.py").write_text(
        FAKE_KICKSTART.format(loaded=str(root / "loaded"))
    )
    systemd = root / "systemd"
    systemd.mkdir()
    (systemd / "version").write_text("259")
    (systemd / "next").write_text("Mon 2027-01-04 09:00:00 UTC\n")
    scripts = {
        "launchctl": FAKE_LAUNCHCTL.format(root=root, python=sys.executable),
        "systemctl": FAKE_SYSTEMCTL.format(root=root),
        "loginctl": f'#!/bin/sh\n/bin/cat "{root}/linger"\n',
        "osascript": f'#!/bin/sh\necho "$*" >> "{root}/notifications"\n',
        "notify-send": f'#!/bin/sh\necho "$*" >> "{root}/notifications"\n',
    }
    for name, script in scripts.items():
        (bin_dir / name).write_text(script)
        (bin_dir / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.delenv(SCHEDULE_VARIABLE, raising=False)

    def read(name):
        path = root / name
        return path.read_text().splitlines() if path.exists() else []

    yield SimpleNamespace(
        loaded=root / "loaded",
        refuse=root / "refuse",
        systemd=systemd,
        linger=root / "linger",
        bin=bin_dir,
        job=lambda: plistlib.loads((root / "loaded").read_bytes()),
        # What was changed, and not only looked at
        changes=lambda: [
            line.split()[1]
            for line in read("launchctl.log")
            if not line.startswith("launchctl print")
        ],
        notifications=lambda: read("notifications"),
    )
    release_lock()


@pytest.fixture
def sandbox(tmp_path, monkeypatch, scheduler):
    """
    Isolated $HOME, config file, working directory, git identity and $PATH.
    Tests using this never see the real home directory or package managers.
    """
    home = tmp_path / "home"
    backup = tmp_path / "backup"
    bin_dir = tmp_path / "bin"
    cwd = tmp_path / "cwd"
    for directory in (home, backup, bin_dir, cwd):
        directory.mkdir()
    config_path = tmp_path / "shallow-backup.json"
    calls_path = tmp_path / "calls.log"

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    monkeypatch.setenv("SHALLOW_BACKUP_TEST_CONFIG_PATH", str(config_path))
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "test@example.com")
    # Mishandled paths can become relative ones. Keep those out of the project.
    monkeypatch.chdir(cwd)
    get_config_path.cache_clear()

    def stub(name, stdout="", exit_code=0, stderr=""):
        """Put a fake executable on $PATH that logs its arguments."""
        output = tmp_path / f"{name}.stdout"
        output.write_text(stdout)
        errors = tmp_path / f"{name}.stderr"
        errors.write_text(stderr)
        script = bin_dir / name
        script.write_text(
            f'#!/bin/sh\necho "{name} $*" >> "{calls_path}"\n'
            f'/bin/cat "{output}"\n/bin/cat "{errors}" >&2\nexit {exit_code}\n'
        )
        script.chmod(0o755)

    def calls():
        return calls_path.read_text().splitlines() if calls_path.exists() else []

    def write_config(**overrides):
        config = {**get_default_config(), "backup_path": str(backup), **overrides}
        config_path.write_text(json.dumps(config))
        config_path.chmod(0o644)

    write_config(dotfiles={}, config_mapping={})
    yield SimpleNamespace(
        root=tmp_path,
        home=home,
        backup=backup,
        bin=bin_dir,
        config_path=config_path,
        read_config=lambda: json.loads(config_path.read_text()),
        write_config=write_config,
        stub=stub,
        calls=calls,
    )
    get_config_path.cache_clear()


@pytest.fixture
def answer(monkeypatch):
    """Script the answers to inquirer menus and input() prompts, in order."""

    def script(*choices, inputs=()):
        remaining_choices, remaining_inputs = list(choices), list(inputs)

        def fake_prompt(questions):
            assert remaining_choices, f"Unexpected menu: {questions[0].message}"
            choice = remaining_choices.pop(0)
            return None if choice is None else {"choice": choice}

        def fake_input(*_):
            assert remaining_inputs, "Unexpected input() prompt"
            return remaining_inputs.pop(0)

        monkeypatch.setattr(inquirer, "prompt", fake_prompt)
        monkeypatch.setattr("builtins.input", fake_input)

    return script
