import json
from importlib import import_module

import inquirer
import pytest
from click.testing import CliRunner
from git import Repo

from shallow_backup import auto_backup
from shallow_backup.auto_backup_menu import remotes
from shallow_backup.state import log_path

main = import_module("shallow_backup.__main__")

MENU = " Automatic backups"
CANCEL = " Cancel"
YES, NO = " Yes", " No"
TURN_ON = " Turn on, and save the schedule in the config"
USE_CONFIG = (
    " Turn on, on this computer only, with the schedule from the config: "
    "at 09:00 every day"
)
NEW_SCHEDULE = " Turn on, with a new schedule for all computers"
HOURLY = " Every hour"
DAILY = " Every day, at a time you choose"
CUSTOM = " Custom, in crontab syntax"
CHANGE = " Change the schedule, in the config and on this computer"
OFF_HERE = " Turn off on this computer. Doesn't change the config"
OFF_EVERYWHERE = " Turn off on all computers. Removes it from the config"
RUN = " Back up now, to test the schedule"
LOG = " Show the logs"
REMOTE = "git@example.com:me/dotfiles.git"


@pytest.fixture(params=["dotfiles only", "full"])
def menu(request, sandbox, answer, monkeypatch):
    """Open the menu with scripted answers, on a computer that has a backup."""
    monkeypatch.setattr("platform.system", lambda: "Darwin")
    for name in (*auto_backup.VARIABLES, *auto_backup.XDG_DEFAULTS):
        if name != "GIT_CONFIG_GLOBAL":
            monkeypatch.delenv(name, raising=False)
    sandbox.stub("shallow-backup")
    # In this order, because shallow-backup moves them to the top
    first = {"manage": "all"}
    if request.param == "dotfiles only":
        first = {"manage": "dotfiles_only", "dotfiles_path": str(sandbox.backup)}
    config = {**first, **sandbox.read_config()}
    sandbox.config_path.write_text(json.dumps(config))
    repo = Repo.init(sandbox.backup)
    repo.git.commit("--allow-empty", "-m", "init")
    repo.create_remote("origin", REMOTE)
    sandbox.repo = repo

    def run(*choices, inputs=(), args=(), exit_code=0):
        answer(MENU.strip(), *choices, inputs=inputs)
        result = CliRunner().invoke(main.cli, ["--no-splash", *args])
        assert result.exit_code == exit_code, (result.output, result.exception)
        return result.output

    run.sandbox = sandbox
    run.settings = lambda: sandbox.read_config().get("auto-backups")
    return run


def set_config(menu, value):
    config = {**menu.sandbox.read_config(), "auto-backups": value}
    menu.sandbox.config_path.write_text(json.dumps(config))


@pytest.fixture
def installed(menu, scheduler):
    menu(TURN_ON, DAILY, NO, YES, inputs=["9:00"])
    assert scheduler.loaded.exists()
    return menu


def state(menu, scheduler):
    loaded = scheduler.loaded.read_bytes() if scheduler.loaded.exists() else None
    return menu.sandbox.config_path.read_bytes(), loaded


@pytest.mark.parametrize(
    ("choices", "inputs", "interval"),
    [
        ([HOURLY], [], "0 * * * *"),
        ([DAILY], ["21:05"], "5 21 * * *"),
        ([DAILY], ["9", "24:00", "9:60", "x", " 7:30 "], "30 7 * * *"),
        ([DAILY], [""], "0 9 * * *"),
        ([CUSTOM], ["0  9 * * mon"], "0 9 * * mon"),
        ([CUSTOM], ["", "@reboot", "0-50 0-19 * * *", "@weekly"], "@weekly"),
    ],
)
@pytest.mark.parametrize("push", [True, False])
def test_turn_on(menu, scheduler, choices, inputs, interval, push):
    output = menu(TURN_ON, *choices, YES if push else NO, YES, inputs=inputs)
    assert menu.settings() == {"schedule": interval, "auto-push-to-remote": push}
    environment = scheduler.job()["EnvironmentVariables"]
    assert environment["SHALLOW_BACKUP_SCHEDULE"] == interval
    assert REMOTE in output
    assert "trufflehog doesn't find" in output
    assert "Next:" in output


def test_turn_on_without_a_remote(menu):
    menu.sandbox.repo.delete_remote("origin")
    assert "has no remote" in menu(TURN_ON, HOURLY, YES)
    assert menu.settings()["auto-push-to-remote"] is False


@pytest.mark.parametrize("cancel", [None, CANCEL])
@pytest.mark.parametrize("choices", [[], [TURN_ON]])
def test_cancel_turning_on(menu, scheduler, choices, cancel):
    before = state(menu, scheduler)
    output = menu(*choices, cancel, exit_code=1 if cancel is None else 0)
    assert ("Nothing was changed" in output) == (cancel is not None)
    assert state(menu, scheduler) == before
    assert scheduler.changes() == []


@pytest.mark.parametrize(
    ("choices", "exit_code"),
    [([TURN_ON, HOURLY, None], 1), ([TURN_ON, HOURLY, YES, None], 1)]
    + [([TURN_ON, HOURLY, YES, NO], 0)],
)
def test_cancel_before_confirming(menu, scheduler, choices, exit_code):
    before = state(menu, scheduler)
    menu(*choices, exit_code=exit_code)
    assert state(menu, scheduler) == before


def test_ctrl_c_while_typing(menu, scheduler, monkeypatch):
    before = state(menu, scheduler)

    class Interrupt(str):
        def strip(self):
            raise KeyboardInterrupt

    for choice in (DAILY, CUSTOM):
        menu(TURN_ON, choice, inputs=[Interrupt()], exit_code=1)
        assert state(menu, scheduler) == before


def test_use_the_schedule_in_the_config(menu, scheduler):
    set_config(menu, {"schedule": "0 9 * * *", "auto-push-to-remote": True})
    before = menu.sandbox.config_path.read_bytes()
    output = menu(USE_CONFIG, NO)
    assert REMOTE in output  # Also warns here, because this turns on pushes
    assert not scheduler.loaded.exists()
    assert "no changes" in menu(USE_CONFIG, YES)
    assert scheduler.loaded.exists()
    assert menu.sandbox.config_path.read_bytes() == before


def test_new_schedule_for_all_computers(menu, scheduler):
    set_config(menu, {"schedule": "0 9 * * *"})
    menu(NEW_SCHEDULE, HOURLY, NO, YES)
    expected = {"schedule": "0 * * * *", "auto-push-to-remote": False}
    assert menu.settings() == expected


def test_failed_installation_restores_the_config(menu, scheduler):
    scheduler.refuse.touch()
    before = state(menu, scheduler)
    output = menu(TURN_ON, HOURLY, NO, YES, exit_code=1)
    assert "Bootstrap failed" in output
    assert "put back" in output
    assert state(menu, scheduler) == before


def test_change(installed, scheduler):
    # Enter keeps the current time
    menu = installed
    menu(CHANGE, DAILY, YES, YES, inputs=["10:15"])
    menu(CHANGE, DAILY, YES, YES, inputs=[""])
    assert menu.settings() == {"schedule": "15 10 * * *", "auto-push-to-remote": True}
    menu(CHANGE, CUSTOM, NO, YES, inputs=["0 9 * * 1"])
    menu(CHANGE, CUSTOM, NO, YES, inputs=[""])
    assert menu.settings()["schedule"] == "0 9 * * 1"
    entry = {"Weekday": 1, "Hour": 9, "Minute": 0}
    assert scheduler.job()["StartCalendarInterval"] == [entry]


@pytest.mark.parametrize(
    ("interval", "push", "expected"),
    [
        ("0 * * * *", True, [None, HOURLY, " Yes"]),
        ("0 9 * * *", False, [None, DAILY, " No"]),
        ("0 9 * * 1", False, [None, CUSTOM, " No"]),
    ],
)
def test_change_starts_from_the_current_values(
    installed, monkeypatch, interval, push, expected
):
    menu = installed
    set_config(menu, {"schedule": interval, "auto-push-to-remote": push})
    chosen = iter([MENU.strip(), CHANGE, HOURLY, YES, NO])
    selected = []

    def prompt(questions):
        question = questions[0]
        # Yes or no questions select the first one
        first = question.choices[0] if YES in question.choices else None
        selected.append(question.default or first)
        return {"choice": next(chosen)}

    monkeypatch.setattr(inquirer, "prompt", prompt)
    CliRunner().invoke(main.cli, ["--no-splash"])
    assert selected[1:4] == expected


@pytest.mark.parametrize(
    ("choices", "exit_code"),
    [
        ([None], 1),
        ([CANCEL], 0),
        ([CHANGE, None], 1),
        ([CHANGE, CANCEL], 0),
        ([CHANGE, HOURLY, None], 1),
        ([CHANGE, HOURLY, NO, None], 1),
        ([CHANGE, HOURLY, NO, NO], 0),
        ([OFF_EVERYWHERE, None], 1),
        ([OFF_EVERYWHERE, NO], 0),
    ],
)
def test_cancel_when_installed(installed, scheduler, choices, exit_code):
    before = state(installed, scheduler)
    installed(*choices, exit_code=exit_code)
    assert state(installed, scheduler) == before


def test_turn_off_here(installed, scheduler):
    config = installed.sandbox.config_path.read_bytes()
    installed(OFF_HERE)
    assert not scheduler.loaded.exists()
    assert installed.sandbox.config_path.read_bytes() == config


def test_turn_off_everywhere(installed, scheduler):
    assert "--auto-backup-off" in installed(OFF_EVERYWHERE, YES)
    assert not scheduler.loaded.exists()
    assert installed.settings() is None


def test_back_up_now_and_show_logs(installed):
    assert "didn't start" in installed(RUN, exit_code=1)
    script = installed.sandbox.bin / "shallow-backup"
    script.write_text(
        "#!/bin/sh\necho Automatic backup started at noon\n"
        """echo '{"finished": 9999999999, "exit_code": 0}' > """
        f'"{log_path().parent}/last-auto-backup.json"\n'
    )
    assert "works" in installed(RUN)
    output = installed(LOG)
    assert "started at noon" in output
    assert str(log_path()) in output


@pytest.mark.parametrize(
    "choices", [[CHANGE, HOURLY, YES], [OFF_HERE], [OFF_EVERYWHERE], [RUN]]
)
def test_dry_run_when_installed(installed, scheduler, choices):
    before = state(installed, scheduler), scheduler.changes()
    installed(*choices, args=["--dry-run"])
    assert (state(installed, scheduler), scheduler.changes()) == before


def test_dry_run_when_off(menu, scheduler):
    before = state(menu, scheduler)
    output = menu(TURN_ON, HOURLY, YES, args=["--dry-run"])
    assert "start of every hour" in output
    assert "installs the schedule" in output
    assert state(menu, scheduler) == before


def test_needs_a_first_backup(menu, scheduler, monkeypatch):
    menu.sandbox.repo.git.update_ref("-d", "HEAD")
    before = state(menu, scheduler)
    assert "first backup" in menu(NO)
    assert "first backup" in menu(args=["--dry-run"])

    def back_up(*_, **__):
        if commits:
            menu.sandbox.repo.git.commit("--allow-empty", "-m", "first")

    monkeypatch.setattr("shallow_backup.dotfiles_only.back_up", back_up)
    monkeypatch.setattr(main, "make_first_backup", back_up)
    commits = False
    assert "still no backup" in menu(YES, exit_code=1)
    assert state(menu, scheduler) == before
    commits = True
    menu(YES, TURN_ON, HOURLY, NO, YES)
    assert scheduler.loaded.exists()


def test_unsupported_system(menu, monkeypatch):
    monkeypatch.setattr("platform.system", lambda: "FreeBSD")
    assert "yourself" in menu(exit_code=1)
    assert auto_backup.describe_schedule() == "not supported on this computer"


def test_states(installed, scheduler):
    describe = auto_backup.describe_schedule
    assert describe() == "at 09:00 every day"
    set_config(installed, {"schedule": "@hourly"})
    assert describe() == "at 09:00 every day, but different in the config"
    set_config(installed, None)
    assert describe() == "at 09:00 every day, but not in the config"
    installed(OFF_HERE)
    assert describe() == "off"
    set_config(installed, {"schedule": "@hourly"})
    assert describe() == "not installed on this computer"
    set_config(installed, {"schedule": "nonsense"})
    assert "error" in describe()


def test_shown_remotes_are_where_a_push_goes(tmp_path):
    repo = Repo.init(tmp_path)
    assert remotes([str(tmp_path)]) == []
    repo.create_remote("origin", "git@example.com:me/private.git")
    assert remotes([str(tmp_path)]) == ["git@example.com:me/private.git"]
    url = "https://me:secret@example.com/me/public.git"
    repo.git.remote("set-url", "--push", "origin", url)
    assert remotes([str(tmp_path)]) == ["https://***@example.com/me/public.git"]
