import json
import os
import subprocess
import sys
import time
from importlib import import_module

import pytest
from click.testing import CliRunner
from git import Repo

from shallow_backup import auto_backup, commit_message
from shallow_backup.auto_backup import (
    MAX_LOG_SIZE,
    VARIABLES,
    XDG_DEFAULTS,
    failure_reason,
    job_path,
    run_scheduled_backup,
    show_logs,
)
from shallow_backup.schedule import SCHEDULE_VARIABLE
from shallow_backup.state import log_path, read_last_run

main = import_module("shallow_backup.__main__")


def run(*args, exit_code=0):
    result = CliRunner().invoke(main.cli, args)
    assert result.exit_code == exit_code, (result.output, result.exception)
    return result.output


def git(path, *args):
    return subprocess.run(
        ["git", "-C", str(path), *args], check=True, capture_output=True, text=True
    ).stdout


def configure(sandbox, **config):
    """Change keys in the config, and keep the others."""
    sandbox.config_path.write_text(json.dumps({**sandbox.read_config(), **config}))


@pytest.fixture(autouse=True)
def macos(sandbox, monkeypatch):
    for name in (*VARIABLES, *XDG_DEFAULTS):
        if name != "GIT_CONFIG_GLOBAL":  # Set by the sandbox
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("platform.system", lambda: "Darwin")
    sandbox.stub("shallow-backup")


# Titles by an AI tool

DEFAULT_TITLE = "shallow-backup: automated backup"


@pytest.fixture
def ai(backup):
    """A fake claude that saves its prompt, and a trufflehog that finds nothing."""
    configure(backup, ai_tool="claude")
    backup.stub("trufflehog")
    prompt = backup.root / "prompt"

    def answer(script):
        file = backup.bin / "claude"
        file.write_text(f'#!/bin/sh\n/bin/cat > "{prompt}"\n{script}\n')
        file.chmod(0o755)

    answer("echo 'zsh: use version 2'")
    backup.prompt, backup.answer = prompt, answer
    return backup


def change_and_back_up(backup, contents="2"):
    (backup.home / ".zshrc").write_text(contents)
    output = run("--auto-backup")
    assert pushed(backup) == contents
    assert_clean(backup)
    return output


def last_title(backup):
    remote = backup.root / f"{backup.dotfiles_repo.name}.git"
    return git(remote, "log", "-1", "--format=%s", "main").strip()


def test_ai_tool_writes_the_title(ai):
    before = int(git(ai.dotfiles_repo, "rev-list", "--count", "HEAD"))
    change_and_back_up(ai)
    assert last_title(ai) == "zsh: use version 2"
    body = git(ai.dotfiles_repo, "log", "-1", "--format=%b").strip()
    assert body == DEFAULT_TITLE
    assert int(git(ai.dotfiles_repo, "rev-list", "--count", "HEAD")) == before + 1
    if ai.dotfiles_repo == ai.dotfiles:
        return  # The last prompt can be about the parent repo
    assert "+2" in ai.prompt.read_text()


@pytest.mark.parametrize(
    "script",
    [
        "exit 1",
        "echo title; exit 1",
        ":",
        "printf 'Here is the title:\\n\\nzsh: change'",
        "printf '%0100d' 1",
    ],
)
def test_default_title_if_the_ai_tool_does_not_work(ai, script):
    ai.answer(script)
    assert "Claude didn't write a title" in change_and_back_up(ai)
    assert last_title(ai) == DEFAULT_TITLE


def test_default_title_if_the_ai_tool_hangs(ai, monkeypatch):
    monkeypatch.setattr(commit_message, "TIMEOUT_SECONDS", 0.5)
    ai.answer("exec /bin/sleep 20")
    assert "timed out" in change_and_back_up(ai)
    assert last_title(ai) == DEFAULT_TITLE


@pytest.mark.parametrize("ai_tool", [None, False, "unknown"])
def test_no_ai_tool(ai, ai_tool):
    configure(ai, ai_tool=ai_tool)
    change_and_back_up(ai)
    assert last_title(ai) == DEFAULT_TITLE
    assert not ai.prompt.exists()


@pytest.mark.parametrize("exit_code", [0, 1])
def test_changes_with_a_possible_secret_are_not_sent(ai, exit_code):
    """Or if the scan fails."""
    finding = {"SourceMetadata": {"Data": {"Filesystem": {"file": "/x/changes"}}}}
    ai.stub("trufflehog", json.dumps(finding), exit_code=exit_code)
    assert "may be a secret" in change_and_back_up(ai)
    assert last_title(ai) == DEFAULT_TITLE
    assert not ai.prompt.exists()


@pytest.mark.parametrize("side", ["before", "after"])
def test_multiline_secrets_can_be_found(tmp_path, side):
    """A real scan misses a private key if every line starts with a - or +."""
    sign = "-" if side == "before" else "+"
    key = ["BEGIN", "abc", "END"]
    diff = "\n".join(["@@ -1,3 +0,0 @@", " same", *(sign + line for line in key)])
    commit_message.write_for_scan(diff, tmp_path)
    assert "same\nBEGIN\nabc\nEND" in (tmp_path / side).read_text()


def test_private_files_are_not_sent(ai):
    config = ai.read_config()
    configure(ai, dotfiles={**config["dotfiles"], ".my_token": {}, ".a b*": {}})
    (ai.home / ".my_token").write_text("hunter2")
    (ai.home / ".a b*").write_text("a public file")
    run("--auto-backup")
    changes = commit_message.read_changes(Repo(ai.dotfiles_repo))
    assert "a public file" in changes
    assert "hunter2" not in changes and "my_token" not in changes


@pytest.mark.parametrize(
    ("output", "title"),
    [
        ("zsh: change\n", "zsh: change"),
        ("`zsh: change`", "zsh: change"),
        ("zsh:\x1b[31m\tchange", "zsh: [31m change"),
        ("", None),
        ("two\nlines", None),
        ("x" * 73, None),
    ],
)
def test_clean_title(output, title):
    assert commit_message.clean_title(output) == title


# Schedule


def schedule(sandbox, interval="0 9 * * *", *args, exit_code=0):
    configure(sandbox, **{"auto-backups": {"schedule": interval}})
    return run("--update-schedule", *args, exit_code=exit_code)


def plist_path(sandbox):
    name = "com.github.alichtman.shallow-backup.plist"
    return sandbox.home / "Library" / "LaunchAgents" / name


def test_update_schedule(sandbox, scheduler):
    assert "aren't scheduled" in run("--update-schedule")
    assert "every day at 9:00" in schedule(sandbox, "0 9 * * *", "--dry-run")
    assert scheduler.changes() == []
    assert not plist_path(sandbox).exists()

    output = schedule(sandbox, "0  9 * * *")
    assert "every day at 9:00" in output
    assert "Next backup:" in output
    assert " 09:00" in output
    job = scheduler.job()
    assert job["StartCalendarInterval"] == [{"Hour": 9, "Minute": 0}]
    assert job["ProgramArguments"] == [
        f"{sandbox.bin}/shallow-backup",
        "--auto-backup",
    ]
    assert job["StandardOutPath"] == str(log_path())
    assert log_path().parent.is_dir()
    assert plist_path(sandbox).read_bytes() == scheduler.loaded.read_bytes()

    before = scheduler.changes()
    assert "already matches" in run("--update-schedule")
    assert scheduler.changes() == before

    schedule(sandbox, "@hourly")
    assert scheduler.job()["StartCalendarInterval"] == [{"Minute": 0}]

    configure(sandbox, **{"auto-backups": {}})
    assert "Would have removed" in run("--update-schedule", "--dry-run")
    assert scheduler.loaded.exists()
    run("--update-schedule")
    assert not scheduler.loaded.exists()
    assert not plist_path(sandbox).exists()


def test_update_schedule_after_the_environment_changed(sandbox, scheduler, monkeypatch):
    schedule(sandbox)
    monkeypatch.setenv("GNUPGHOME", "/keys")
    assert "are scheduled" in run("--update-schedule")
    assert scheduler.job()["EnvironmentVariables"]["GNUPGHOME"] == "/keys"


def test_schedule_that_is_not_loaded_is_installed_again(sandbox, scheduler):
    schedule(sandbox)
    scheduler.loaded.unlink()
    assert "are scheduled" in run("--update-schedule")
    assert scheduler.loaded.exists()


def test_remove_schedule(sandbox, scheduler):
    assert "aren't scheduled" in run("--remove-schedule")
    schedule(sandbox)
    config = sandbox.config_path.read_bytes()
    run("--remove-schedule", "--dry-run")
    assert scheduler.loaded.exists()
    run("--remove-schedule")
    assert not scheduler.loaded.exists()
    assert not plist_path(sandbox).exists()
    assert sandbox.config_path.read_bytes() == config


def test_remove_a_schedule_that_is_not_loaded(sandbox, scheduler):
    schedule(sandbox)
    scheduler.loaded.unlink()
    run("--remove-schedule")
    assert not plist_path(sandbox).exists()


def test_failed_installation_puts_the_old_schedule_back(sandbox, scheduler):
    scheduler.refuse.touch()
    assert "Bootstrap failed" in schedule(sandbox, exit_code=1)
    assert not plist_path(sandbox).exists()

    scheduler.refuse.unlink()
    schedule(sandbox)
    old = plist_path(sandbox).read_bytes()
    # Fails once, for the new schedule
    launchctl = sandbox.bin / "launchctl"
    launchctl.write_text(
        '#!/bin/sh\nif [ "$1" = bootstrap ]; then /bin/rm "$0"; echo no >&2; exit 5; fi\n'
        f'exec "{scheduler.loaded.parent}/bin/launchctl" "$@"\n'
    )
    launchctl.chmod(0o755)
    assert "no" in schedule(sandbox, "@hourly", exit_code=1)
    assert plist_path(sandbox).read_bytes() == old
    assert scheduler.loaded.read_bytes() == old


def test_old_schedule_that_cannot_be_put_back(sandbox, scheduler):
    schedule(sandbox)
    scheduler.refuse.touch()
    assert "automatic backups are off" in schedule(sandbox, "@hourly", exit_code=1)
    assert not scheduler.loaded.exists()
    # It works again later
    scheduler.refuse.unlink()
    schedule(sandbox, "@hourly")
    assert scheduler.loaded.exists()


def test_unsupported_system(sandbox, scheduler, monkeypatch):
    monkeypatch.setattr("platform.system", lambda: "FreeBSD")
    assert "yourself" in schedule(sandbox, exit_code=1)
    assert scheduler.changes() == []


JOB = """#!/bin/sh
echo "Automatic backup started at $XDG_DATA_HOME|$*|$(command -v trufflehog)"
echo error >&2
echo '{{"finished": {finished}, "exit_code": {exit_code}}}' > "{state}/last-auto-backup.json"
"""


def write_job(sandbox, exit_code=0, finished=9999999999):
    script = sandbox.bin / "shallow-backup"
    script.write_text(
        JOB.format(exit_code=exit_code, finished=finished, state=log_path().parent)
    )
    script.chmod(0o755)
    return script


def test_the_scheduled_command_runs(sandbox, scheduler, monkeypatch, capsys):
    """With spaces and special characters in the paths."""

    def run_now(exit_code=0, dry_run=False):
        assert run_scheduled_backup(dry_run) == exit_code
        return capsys.readouterr().out

    data_home = """/a 100%/$b "c" 'd' <e>&"""
    monkeypatch.setenv("XDG_DATA_HOME", data_home)
    monkeypatch.setenv("XDG_STATE_HOME", str(sandbox.root / "50% state"))
    script = write_job(sandbox)
    sandbox.stub("trufflehog")
    assert "aren't installed" in run_now(exit_code=1)
    schedule(sandbox)
    run_now(dry_run=True)
    assert not log_path().exists()

    entry = f"{data_home}|--auto-backup|{sandbox.bin}/trufflehog\nerror\n"
    for runs in (1, 2):
        output = run_now()
        assert "works" in output
        assert output.count(entry) == 1
        assert log_path().read_text().count(entry) == runs

    write_job(sandbox, exit_code=1)
    assert "failed" in run_now(exit_code=1)
    write_job(sandbox, finished=1)
    assert "didn't start" in run_now(exit_code=1)
    script.write_text("#!/bin/sh\nexit 1\n")
    assert "didn't start" in run_now(exit_code=1)


def test_log_does_not_grow_forever(sandbox, monkeypatch):
    log = log_path()
    assert log.is_relative_to(sandbox.home)
    log.parent.mkdir(parents=True)
    line = "x" * 99 + "\n"
    log.write_text(line * (MAX_LOG_SIZE // 100))
    run("--auto-backup", exit_code=1)
    assert log.stat().st_size == MAX_LOG_SIZE
    with log.open("a") as file:
        file.write("last\n")
    run("--auto-backup", exit_code=1)
    assert log.stat().st_size <= MAX_LOG_SIZE // 2
    assert set(log.read_text().splitlines()) == {"x" * 99, "last"}

    # Even if every backup fails right away
    log.write_text(line * (MAX_LOG_SIZE // 50))
    sandbox.config_path.write_text("{")
    run("--auto-backup", exit_code=1)
    assert log.stat().st_size <= MAX_LOG_SIZE // 2


def test_show_logs(sandbox):
    assert "no log yet" in run("--show-logs", exit_code=1)
    run("--auto-backup", exit_code=1)
    log_path().write_text("\x1b[34mfirst\x1b[0m\nlast\n")
    output = run("--show-logs")
    assert output.startswith("first\nlast\n")  # No colors, because it's not a terminal
    assert "last automatic backup failed" in output
    assert str(log_path()) in output


@pytest.mark.parametrize(
    ("less", "expected"), [(None, "-FRX +G"), ("", "-FRX +G"), ("-iR", "-iR +G")]
)
def test_logs_open_at_the_end(sandbox, monkeypatch, less, expected):
    # So that it's restored after the test
    monkeypatch.setenv("LESS", less or "")
    if less is None:
        monkeypatch.delenv("LESS")
    log_path().parent.mkdir(parents=True)
    log_path().write_text("\x1b[34mlog\x1b[0m\n")
    shown = []

    def pager(text, color):
        shown.append((text, color, os.environ["LESS"]))

    monkeypatch.setattr("click.echo_via_pager", pager)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    assert show_logs() == 0
    ((text, color, options),) = shown
    assert text.startswith("\x1b[34mlog")
    assert color
    assert options == expected


def test_schedule_includes_variables_that_programs_need(
    sandbox, scheduler, monkeypatch
):
    monkeypatch.setenv("GNUPGHOME", "/keys")
    monkeypatch.setenv("SECRET_TOKEN", "secret")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(sandbox.home / ".config"))
    monkeypatch.setenv("XDG_CACHE_HOME", "/cache")
    schedule(sandbox)
    assert scheduler.job()["EnvironmentVariables"] == {
        "PATH": job_path(),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GNUPGHOME": "/keys",
        "XDG_CACHE_HOME": "/cache",  # XDG_CONFIG_HOME is the default
        SCHEDULE_VARIABLE: "0 9 * * *",
    }


def test_job_path(monkeypatch):
    # A condition in the config can need any of them
    path = ["/tools", "relative", "", "/brew/bin/", "/usr/bin", "/tools"]
    monkeypatch.setenv("PATH", os.pathsep.join(path))
    assert job_path() == "/tools:/brew/bin/:/usr/bin:/bin:/usr/sbin:/sbin"


@pytest.mark.parametrize(
    "settings",
    [
        "@daily",
        {"schedule": "daily"},
        {"schedule": 5},
        {"schedule": "@daily", "auto-push-to-remote": "yes"},
        {"schedule": "*/5 0-22 * * mon-sat"},  # Too many launchd entries
    ],
)
def test_invalid_settings(sandbox, scheduler, settings):
    configure(sandbox, **{"auto-backups": settings})
    assert "ERROR" in run("--update-schedule", exit_code=1)
    assert scheduler.changes() == []


def test_unknown_setting_keeps_the_schedule(sandbox, scheduler):
    schedule(sandbox)
    before = scheduler.changes()
    configure(sandbox, **{"auto-backups": {"interval": "@daily"}})
    for flag in ("--update-schedule", "--auto-backup"):
        assert "unknown settings: interval" in run(flag, exit_code=1)
    assert scheduler.changes() == before


def test_failures_are_shown(sandbox, scheduler, monkeypatch):
    run("--auto-backup", exit_code=1)
    assert scheduler.notifications() == []  # Only if nobody is looking
    monkeypatch.setenv(SCHEDULE_VARIABLE, "@daily")
    run("--auto-backup", exit_code=1)
    reason, details = scheduler.notifications()
    # The cause, because clicking the notification can't open the log
    assert "auto-backups" in reason
    assert "ERROR" not in reason
    assert details.startswith("Details: shallow-backup --show-logs")
    assert read_last_run().exit_code == 1
    # Even if it's a crash
    monkeypatch.setattr(main, "safe_create_config", lambda: 1 / 0)
    run("--auto-backup", exit_code=1)
    assert "ZeroDivisionError: division by zero" in scheduler.notifications()[2]


def test_failure_reason(monkeypatch):
    monkeypatch.setattr(auto_backup, "printed_errors", [])
    assert failure_reason(None) == "Unknown error"
    auto_backup.printed_errors += ["ERROR: First\nMore", "Second"]
    assert failure_reason(None) == "First"
    auto_backup.printed_errors.insert(0, "WARNING: Not the reason")
    assert failure_reason(None) == "First"
    assert failure_reason("OSError: disk full") == "OSError: disk full"
    assert len(failure_reason("long" * 100)) == 120


# Backup


@pytest.fixture(params=["dotfiles only", "full", "nested"])
def backup(request, sandbox, answer, monkeypatch):
    """A backup with a remote, in each of the supported layouts. Any prompt fails the test."""
    for tool in ("trufflehog", "pre-commit"):
        sandbox.stub(tool)
    for function in ("backup_packages", "backup_fonts", "backup_configs"):
        monkeypatch.setattr(f"shallow_backup.backup.{function}", lambda *_, **__: None)
    monkeypatch.setattr(
        main, "backup_all", import_module("shallow_backup.backup").backup_all
    )
    monkeypatch.setenv("GIT_EDITOR", "false")
    answer()

    dotfiles = sandbox.backup
    config = {"dotfiles_path": str(dotfiles)}
    if request.param != "dotfiles only":
        dotfiles, config = sandbox.backup / "dotfiles", {}
        dotfiles.mkdir()
    (sandbox.home / ".zshrc").write_text("1")
    (dotfiles / ".zshrc").write_text("1")
    configure(
        sandbox,
        dotfiles={".zshrc": {}},
        **config,
        **{"auto-backups": {"auto-push-to-remote": True}},
    )
    for repo in (
        [dotfiles, sandbox.backup] if request.param == "nested" else [sandbox.backup]
    ):
        remote = sandbox.root / f"{repo.name}.git"
        git(sandbox.root, "init", "-q", "--bare", "-b", "main", str(remote))
        git(repo, "init", "-q", "-b", "main")
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "init")
        git(repo, "remote", "add", "origin", str(remote))
        git(repo, "push", "-qu", "origin", "main")
    sandbox.dotfiles = dotfiles
    sandbox.dotfiles_repo = sandbox.backup if request.param == "full" else dotfiles
    run("--auto-backup")
    return sandbox


def pushed(backup):
    """The .zshrc on the remote."""
    path = (backup.dotfiles / ".zshrc").relative_to(backup.dotfiles_repo)
    remote = backup.root / f"{backup.dotfiles_repo.name}.git"
    return git(remote, "show", f"main:{path}")


def assert_clean(backup):
    for repo in {backup.backup, backup.dotfiles_repo}:
        assert git(repo, "status", "--porcelain") == ""


def test_backs_up_without_asking(backup):
    for version in ("2", "3"):
        (backup.home / ".zshrc").write_text(version)
        run("--auto-backup")
        assert pushed(backup) == version
        assert_clean(backup)
    assert git(backup.dotfiles_repo, "log", "-1", "--format=%s") == (
        "shallow-backup: automated backup\n"
    )
    commits = git(backup.dotfiles_repo, "rev-list", "--count", "HEAD")
    run("--auto-backup")
    assert git(backup.dotfiles_repo, "rev-list", "--count", "HEAD") == commits


def test_nothing_to_back_up_is_a_success(backup, scheduler, monkeypatch):
    monkeypatch.setenv(SCHEDULE_VARIABLE, "@daily")
    assert "No changes to commit" in run("--auto-backup")
    assert read_last_run().exit_code == 0
    assert scheduler.notifications() == []


def test_only_pushes_if_configured(backup):
    configure(backup, **{"auto-backups": {}})
    (backup.home / ".zshrc").write_text("2")
    run("--auto-backup")
    assert_clean(backup)
    assert pushed(backup) == "1"


def test_failed_push_is_retried(backup):
    remote = backup.root / f"{backup.dotfiles_repo.name}.git"
    offline = remote.rename(backup.root / "offline")
    (backup.home / ".zshrc").write_text("2")
    assert "push failed" in run("--auto-backup", exit_code=1)
    # The next change has to be backed up too
    (backup.home / ".zshrc").write_text("3")
    run("--auto-backup", exit_code=1)
    offline.rename(remote)
    run("--auto-backup")
    assert pushed(backup) == "3"


def test_scheduled_backup_waits_until_the_computer_is_online(
    backup, scheduler, monkeypatch
):
    monkeypatch.setenv(SCHEDULE_VARIABLE, "@daily")
    remote = backup.root / f"{backup.dotfiles_repo.name}.git"
    offline = remote.rename(backup.root / "offline")
    (backup.home / ".zshrc").write_text("2")
    waits = []

    def sleep(seconds):
        waits.append(seconds)
        if len(waits) == 2:
            offline.rename(remote)

    monkeypatch.setattr("shallow_backup.git_wrapper.time.sleep", sleep)
    run("--auto-backup")
    assert len(waits) == 2
    assert pushed(backup) == "2"
    assert scheduler.notifications() == []
    assert read_last_run().exit_code == 0


def test_failed_commit(backup):
    hook = backup.dotfiles_repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    (backup.home / ".zshrc").write_text("secret")
    assert "Couldn't commit" in run("--auto-backup", exit_code=1)
    assert pushed(backup) == "1"
    hook.unlink()
    (backup.home / ".zshrc").write_text("2")
    run("--auto-backup")
    assert pushed(backup) == "2"


def state(backup):
    repo = backup.dotfiles_repo
    return (
        git(repo, "rev-parse", "HEAD"),
        git(repo, "status", "--porcelain"),
        (backup.dotfiles / ".zshrc").read_text(),
    )


def change_on_another_computer(backup):
    clone = backup.root / "clone"
    git(backup.root, "clone", "-q", f"{backup.dotfiles_repo.name}.git", str(clone))
    path = (backup.dotfiles / ".zshrc").relative_to(backup.dotfiles_repo)
    (clone / path).write_text("newer")
    git(clone, "commit", "-qam", "newer")
    git(clone, "push", "-q")


def test_does_not_undo_changes_that_were_pulled(backup):
    change_on_another_computer(backup)
    git(backup.dotfiles_repo, "pull", "-q")
    (backup.home / ".zshrc").write_text("2")
    before = state(backup)
    assert "--sync-dots" in run("--auto-backup", exit_code=1)
    assert state(backup) == before


def test_backs_up_even_if_the_remote_is_ahead(backup):
    change_on_another_computer(backup)
    for version in ("2", "3"):
        (backup.home / ".zshrc").write_text(version)
        assert "push failed" in run("--auto-backup", exit_code=1)
        assert (backup.dotfiles / ".zshrc").read_text() == version
        assert_clean(backup)
    assert pushed(backup) == "newer"


def test_dry_run(backup):
    (backup.home / ".zshrc").write_text("2")
    run("--auto-backup", "--dry-run")
    assert_clean(backup)
    assert (backup.dotfiles / ".zshrc").read_text() == "1"


def test_keeps_an_outdated_pre_commit_config(backup):
    config = backup.dotfiles_repo / ".pre-commit-config.yaml"
    config.write_text("repos: []\n")
    run("--auto-backup")
    assert config.read_text() == "repos: []\n"


def test_missing_hook_tool_is_an_error(backup, monkeypatch):
    monkeypatch.setattr("shallow_backup.git_wrapper.which", lambda _: None)
    assert "not installed" in run("--auto-backup", exit_code=1)


def test_not_configured(backup):
    config = backup.read_config()
    del config["auto-backups"]
    backup.config_path.write_text(json.dumps(config))
    (backup.home / ".zshrc").write_text("2")
    assert "--remove-schedule" in run("--auto-backup", exit_code=1)
    assert (backup.dotfiles / ".zshrc").read_text() == "1"


def test_first_backup_has_to_be_made_by_the_user(sandbox, answer):
    answer()
    configure(sandbox, **{"auto-backups": {}})
    assert "first one yourself" in run("--auto-backup", exit_code=1)
    assert list(sandbox.backup.iterdir()) == []


def test_hung_push_is_stopped(backup, scheduler, monkeypatch):
    monkeypatch.setenv(SCHEDULE_VARIABLE, "@daily")
    monkeypatch.setenv("GIT_SSH_COMMAND", "/bin/sleep 20;")
    monkeypatch.setattr("shallow_backup.git_wrapper.REMOTE_TIMEOUT_SECONDS", 0)
    monkeypatch.setattr(auto_backup, "RUN_LIMIT_SECONDS", 4)
    for repo in {backup.dotfiles_repo, backup.backup}:
        if (repo / ".git").exists():
            git(repo, "remote", "set-url", "origin", "ssh://git@example.invalid/x")
    (backup.home / ".zshrc").write_text("2")
    started = time.monotonic()
    assert "Pushing" in run("--auto-backup", exit_code=1)
    assert time.monotonic() - started < 15
    assert "took over 15 minutes" in scheduler.notifications()[0]
    assert read_last_run().exit_code == 1


def test_run_that_ends_early_is_a_failure(backup, scheduler, monkeypatch):
    monkeypatch.setenv(SCHEDULE_VARIABLE, "@daily")
    monkeypatch.setattr(main, "check_insecure_config_permissions", sys.exit)
    run("--auto-backup", exit_code=1)
    assert read_last_run().exit_code == 1
    assert scheduler.notifications()


def test_old_config_is_a_failure(backup):
    config = backup.read_config()
    del config["lowest_supported_version"]
    backup.config_path.write_text(json.dumps(config))
    run("--auto-backup", exit_code=1)
    assert read_last_run().exit_code == 1


def test_dry_run_does_not_trim_the_log(backup):
    log_path().parent.mkdir(parents=True, exist_ok=True)
    log_path().write_text("x\n" * MAX_LOG_SIZE)
    run("--auto-backup", "--dry-run")
    assert log_path().stat().st_size == 2 * MAX_LOG_SIZE


@pytest.mark.parametrize("name", ["dotfiles", "packages", "fonts", "configs"])
def test_backup_with_the_name_of_a_section(sandbox, answer, name):
    """Other backups ask to erase it."""
    for tool in ("trufflehog", "pre-commit"):
        sandbox.stub(tool)
    path = sandbox.root / name
    (path / "dotfiles").mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "commit", "-q", "--allow-empty", "-m", "first")
    (path / "mine").write_text("mine")
    configure(sandbox, backup_path=str(path), **{"auto-backups": {}})
    answer()
    run("--auto-backup")
    assert (path / "mine").read_text() == "mine"
