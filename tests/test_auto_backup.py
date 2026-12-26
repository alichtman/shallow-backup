import json
import os
import subprocess
from importlib import import_module

import pytest
from click.testing import CliRunner
from git import Repo

from shallow_backup import commit_message
from shallow_backup.auto_backup import (
    MAX_CRON_COMMAND_LENGTH,
    MAX_LOG_SIZE,
    VARIABLES,
    XDG_DEFAULTS,
    cron_path,
    log_path,
)

main = import_module("shallow_backup.__main__")

OTHER_JOBS = "# mine\nMAILTO=\nA = b\n\n0  1 * * 7\tfoo%bar # note\n#0 2 * * * off\nX=1"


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
def crontab(sandbox, monkeypatch):
    """A fake crontab command, so that these tests can't change the real one."""
    for name in (*VARIABLES, *XDG_DEFAULTS):
        if name != "GIT_CONFIG_GLOBAL":  # Set by the sandbox
            monkeypatch.delenv(name, raising=False)
    file = sandbox.root / "crontab.txt"
    script = sandbox.bin / "crontab"
    script.write_text(
        "#!/bin/sh\n"
        f'if [ "$1" = - ]; then exec /bin/cat > "{file}"; fi\n'
        f'if [ -f "{file}" ]; then exec /bin/cat "{file}"; fi\n'
        'echo "crontab: no crontab for me" >&2; exit 1\n'
    )
    script.chmod(0o755)
    sandbox.stub("shallow-backup")
    return file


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


def test_cron_path_includes_ai_tools(sandbox, tmp_path, monkeypatch):
    directory = tmp_path / "ai-bin"
    directory.mkdir()
    (directory / "claude").write_text("#!/bin/sh\n")
    (directory / "claude").chmod(0o755)
    monkeypatch.setenv("PATH", f"{sandbox.bin}:{directory}:/usr/bin")
    # Even if it isn't used yet
    assert str(directory) in cron_path()


# Schedule


def test_schedule_keeps_the_rest_of_the_crontab(sandbox, crontab):
    crontab.write_text(OTHER_JOBS)
    configure(sandbox, **{"auto-backups": {"interval": "0  9 * * mon-fri"}})
    run("--update-schedule")
    before, line = crontab.read_text().rstrip("\n").rsplit("\n", 1)
    assert before == OTHER_JOBS
    assert line.startswith("0 9 * * mon-fri D=")
    assert f" {sandbox.bin}/shallow-backup --auto-backup >> " in line
    assert line.endswith(" # shallow-backup")

    assert "already matches" in run("--update-schedule")

    configure(sandbox, **{"auto-backups": {"interval": "@daily"}})
    run("--update-schedule")
    assert crontab.read_text().startswith(OTHER_JOBS + "\n@daily D=")
    assert crontab.read_text().count("--auto-backup") == 1

    configure(sandbox, **{"auto-backups": {}})
    run("--update-schedule")
    assert crontab.read_text() == OTHER_JOBS + "\n"


def test_schedule_without_a_crontab(sandbox, crontab):
    assert "aren't scheduled" in run("--update-schedule")
    configure(sandbox, **{"auto-backups": {"interval": "@daily"}})
    assert "Would have added" in run("--update-schedule", "--dry-run")
    assert not crontab.exists()
    run("--update-schedule")
    assert crontab.read_text().count("\n") == 1


def run_scheduled_command(crontab):
    """With the few variables that cron sets. Returns what cron would mail."""
    command = crontab.read_text().removeprefix("@daily ").replace(r"\%", "%")
    return subprocess.run(
        ["/bin/sh", "-c", command],
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    ).stdout


def test_the_scheduled_command_runs(sandbox, crontab, monkeypatch):
    """With a space and a % in the paths."""
    monkeypatch.setenv("XDG_DATA_HOME", "/a 100%/b")
    monkeypatch.setenv("XDG_STATE_HOME", str(sandbox.root / "50% state"))
    script = sandbox.bin / "shallow-backup"
    script.write_text(
        '#!/bin/sh\necho "$XDG_DATA_HOME|$1|$(command -v trufflehog)"\necho error >&2\n'
    )
    sandbox.stub("trufflehog")
    configure(sandbox, **{"auto-backups": {"interval": "@daily"}})
    run("--update-schedule")
    log = sandbox.root / "50% state" / "shallow-backup" / "auto-backup.log"
    entry = f"/a 100%/b|--auto-backup|{sandbox.bin}/trufflehog\nerror\n"
    for runs in (1, 2):
        assert run_scheduled_command(crontab) == ""
        assert log.read_text() == entry * runs

    script.unlink()
    assert str(log) in run_scheduled_command(crontab)
    assert "shallow-backup" in log.read_text().removeprefix(entry * 2)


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


def test_schedule_includes_variables_that_programs_need(sandbox, crontab, monkeypatch):
    monkeypatch.setenv("GNUPGHOME", "/keys")
    monkeypatch.delenv("CARGO_HOME", raising=False)
    monkeypatch.setenv("SECRET_TOKEN", "secret")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(sandbox.home / ".config"))
    monkeypatch.setenv("XDG_CACHE_HOME", "/cache")
    configure(sandbox, **{"auto-backups": {"interval": "@daily"}})
    run("--update-schedule")
    line = crontab.read_text()
    assert " GNUPGHOME=/keys " in line
    assert "CARGO_HOME" not in line
    assert "SECRET_TOKEN" not in line
    assert " XDG_CACHE_HOME=/cache " in line
    assert "XDG_CONFIG_HOME" not in line  # It's the default


def test_cron_path_leaves_out_unneeded_directories(sandbox, monkeypatch):
    unneeded = [f"/unneeded/{number}" * 5 for number in range(50)]
    path = [*unneeded, str(sandbox.bin), "/usr/bin", "/bin"]
    monkeypatch.setenv("PATH", os.pathsep.join(path))
    sandbox.stub("git")
    assert cron_path() == f"{sandbox.bin}:/usr/bin:/bin:/usr/sbin:/sbin"


def test_command_that_is_too_long(sandbox, crontab, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", "/" + "x" * MAX_CRON_COMMAND_LENGTH)
    configure(sandbox, **{"auto-backups": {"interval": "@daily"}})
    assert "too long" in run("--update-schedule", exit_code=1)
    assert not crontab.exists()


@pytest.mark.parametrize(
    "settings",
    [
        "@daily",
        {"interval": "daily"},
        {"interval": "0 9 * *"},
        {"interval": "0 25 * * *"},
        {"interval": "0 9 * * * rm"},
        {"interval": "0 9 * * *\n0 9 * * * rm"},
        {"interval": 5},
        {"interval": "@daily", "auto-push-to-remote": "yes"},
    ],
)
def test_invalid_settings(sandbox, crontab, settings):
    crontab.write_text(OTHER_JOBS)
    configure(sandbox, **{"auto-backups": settings})
    assert "ERROR" in run("--update-schedule", exit_code=1)
    assert crontab.read_text() == OTHER_JOBS


def test_unreadable_crontab_is_not_replaced(sandbox, crontab):
    sandbox.stub("crontab", stderr="crontab: permission denied", exit_code=1)
    configure(sandbox, **{"auto-backups": {"interval": "@daily"}})
    assert "permission denied" in run("--update-schedule", exit_code=1)
    assert sandbox.calls() == ["crontab -l"]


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
    assert "--update-schedule" in run("--auto-backup", exit_code=1)
    assert (backup.dotfiles / ".zshrc").read_text() == "1"


def test_first_backup_has_to_be_made_by_the_user(sandbox, answer):
    answer()
    configure(sandbox, **{"auto-backups": {}})
    assert "first one yourself" in run("--auto-backup", exit_code=1)
    assert list(sandbox.backup.iterdir()) == []
