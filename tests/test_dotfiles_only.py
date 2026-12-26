import json
import subprocess
import sys
from importlib import import_module
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from shallow_backup.config import get_config_path
from shallow_backup.prompts import menu_descriptions
from shallow_backup.sync import last_synced_config, record_matching_files

from .test_cli import snapshot

main = import_module("shallow_backup.__main__")
reinstall_module = import_module("shallow_backup.reinstall")


def run(*args, exit_code=0):
    result = CliRunner().invoke(main.cli, ["--no-splash", *args])
    assert result.exit_code == exit_code, (result.output, result.exception)
    return result.output


def raise_interrupt(*_):
    raise KeyboardInterrupt


def git(path, *args):
    return subprocess.run(
        ["git", "-C", str(path), *args], check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def dots(sandbox):
    """An existing dotfiles repo, and a home directory with a newer .zshrc."""
    sandbox.stub("trufflehog")
    sandbox.stub("pre-commit")
    repo = sandbox.home / "dotfiles"
    repo.mkdir()
    (repo / ".zshrc").write_text("old")
    (repo / ".linuxrc").write_text("only on linux")
    (repo / "LICENSE").write_text("license")
    (repo / ".gitignore").write_text("*.log\n")
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "init")
    (sandbox.home / ".zshrc").write_text("new")
    sandbox.write_config(dotfiles={".zshrc": {}, ".linuxrc": {}}, config_mapping={})
    return repo


def assert_no_parent(sandbox):
    assert list(sandbox.backup.iterdir()) == []


def test_set_path_only_saves_it(sandbox, dots):
    run("--dots-repo", str(dots))
    config = sandbox.read_config()
    assert config["dotfiles_path"] == "~/dotfiles"
    assert config["dotfiles-gitignore"][-1] == "*.log"
    assert git(dots, "status", "--porcelain") == ""
    assert_no_parent(sandbox)


def test_backup_only_replaces_configured_paths(sandbox, dots, answer):
    run("--dots-repo", str(dots))
    answer(" No")  # Don't commit
    run("--backup-dots")
    assert (dots / ".zshrc").read_text() == "new"
    assert (dots / "LICENSE").read_text() == "license"
    assert (dots / ".linuxrc").read_text() == "only on linux"
    assert "*.log" in (dots / ".gitignore").read_text().splitlines()
    assert not list(dots.glob(".shallow-backup-*"))
    assert_no_parent(sandbox)


def test_backup_removes_files_deleted_from_a_folder(sandbox, dots, answer):
    for root, name in ((sandbox.home, "kept"), (dots, "deleted")):
        (root / ".vim").mkdir()
        (root / ".vim" / name).write_text("")
    sandbox.write_config(dotfiles={".vim/kept": {}, ".vim": {}}, config_mapping={})
    answer(" No")
    run("--dots-repo", str(dots), "--backup-dots")
    assert [p.name for p in (dots / ".vim").iterdir()] == ["kept"]


def test_backup_of_symlinks_into_the_repo(sandbox, dots, answer):
    (sandbox.home / ".zshrc").unlink()
    (sandbox.home / ".zshrc").symlink_to(dots / ".zshrc")
    (dots / ".vim").mkdir()
    (dots / ".vim" / "vimrc").write_text("vim")
    (sandbox.home / ".vim").symlink_to(dots / ".vim")
    sandbox.write_config(dotfiles={".zshrc": {}, ".vim": {}}, config_mapping={})
    answer(" No")
    run("--dots-repo", str(dots), "--backup-dots")
    assert (dots / ".zshrc").read_text() == "old"
    assert (dots / ".vim" / "vimrc").read_text() == "vim"


def test_dry_run_changes_nothing(sandbox, dots):
    before = sandbox.config_path.read_text()
    run("--dots-repo", str(dots), "--backup-dots", "--dry-run")
    assert sandbox.config_path.read_text() == before
    assert git(dots, "status", "--porcelain") == ""
    assert (dots / ".zshrc").read_text() == "old"


def test_repo_inside_a_backed_up_folder(sandbox, dots):
    sandbox.write_config(dotfiles={"dotfiles/..": {}}, config_mapping={})
    output = run("--dots-repo", str(dots), "--backup-dots", exit_code=1)
    assert "contains the dotfiles repo" in output


def test_new_machine(sandbox, dots):
    """Clones the repo, uses its config, and keeps dotfiles_path when that gets installed."""
    in_repo = dots / f":{str(sandbox.config_path)[1:]}"
    in_repo.parent.mkdir(parents=True)
    in_repo.write_text(
        json.dumps(
            {
                **sandbox.read_config(),
                "dotfiles": {".zshrc": {}, str(sandbox.config_path): {}},
            }
        )
    )
    git(dots, "add", "-A")
    git(dots, "commit", "-qm", "config")
    sandbox.config_path.unlink()

    target = sandbox.home / "clone"
    run("--dots-repo", str(target), "--remote", str(dots), "--reinstall-dots")

    assert (sandbox.home / ".zshrc").read_text() == "old"
    config = sandbox.read_config()
    assert config["dotfiles_path"] == "~/clone"
    assert ".zshrc" in config["dotfiles"] and ".bashrc" not in config["dotfiles"]
    assert git(target, "status", "--porcelain") == ""


def test_failed_clone(sandbox):
    target = sandbox.home / "clone"
    missing = str(sandbox.root / "missing")
    run("--dots-repo", str(target), "--remote", missing, exit_code=1)
    assert "dotfiles_path" not in sandbox.read_config()


def test_missing_repo_is_not_created(sandbox):
    sandbox.write_config(dotfiles_path="~/nope")
    assert "doesn't exist" in run("--backup-dots", exit_code=1)
    assert not (sandbox.home / "nope").exists()


def test_new_directory_becomes_a_repo(sandbox, answer):
    sandbox.stub("trufflehog")
    sandbox.stub("pre-commit")
    (sandbox.home / ".zshrc").write_text("new")
    sandbox.write_config(dotfiles={".zshrc": {}}, config_mapping={})
    answer(" No", " No")  # Don't set a remote, and don't commit
    run("--dots-repo", str(sandbox.home / "dots"), "--backup-dots")
    assert (sandbox.home / "dots" / ".git").is_dir()
    assert (sandbox.home / "dots" / ".zshrc").read_text() == "new"


@pytest.mark.parametrize(
    "args",
    [["--backup-packages"], ["--reinstall-fonts"], ["--backup-dots", "--backup-fonts"]],
)
def test_other_backups_are_refused(sandbox, dots, args):
    run("--dots-repo", str(dots))
    assert "only manages the dotfiles" in run(*args, exit_code=1)


def test_destroy_backup_is_refused(sandbox, dots):
    run("--dots-repo", str(dots))
    run("--destroy-backup", exit_code=1)
    assert dots.is_dir() and sandbox.backup.is_dir()


def test_menu(sandbox, dots, answer):
    run("--dots-repo", str(dots))
    answer(" Reinstall dotfiles")  # No question about moving the backup path
    run()
    assert (sandbox.home / ".zshrc").read_text() == "old"


def test_sync(sandbox, dots):
    run("--dots-repo", str(dots))
    output = run("--sync-dots", "--dry-run", "--no-ai")
    assert ".zshrc" in output
    assert_no_parent(sandbox)


DEFAULT = ".local/share/shallow-backup/dotfiles"
ONLY_DOTFILES = " Just my dotfiles, in their own git repo"
EXISTING_REPO = " Set up this computer from a dotfiles repo I already have"
ALL = " All: dotfiles, packages, fonts and app configs"


@pytest.fixture
def first_run(sandbox, monkeypatch):
    """Nothing backed up yet, in a terminal."""
    sandbox.stub("trufflehog")
    sandbox.stub("pre-commit")
    sandbox.backup.rmdir()
    (sandbox.home / ".zshrc").write_text("new")
    sandbox.write_config(dotfiles={".zshrc": {}}, config_mapping={})
    terminal = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(main, "sys", SimpleNamespace(stdin=terminal, exit=sys.exit))


@pytest.mark.parametrize(("typed", "folder"), [("", DEFAULT), ("~/dots", "dots")])
def test_first_run_with_only_dotfiles(sandbox, first_run, answer, typed, folder):
    # Don't set a remote, and don't commit
    answer(ONLY_DOTFILES, " No", " No", inputs=[typed])
    run("--backup-dots")
    assert (sandbox.home / folder / ".zshrc").read_text() == "new"
    assert sandbox.read_config()["dotfiles_path"] == f"~/{folder}"
    assert not sandbox.backup.exists()

    answer()  # Only asked once
    run("--reinstall-dots")
    answer(" No")
    run("--backup-dots")


def test_first_run_with_everything(sandbox, first_run, answer):
    answer(ALL, " No", " No")
    run("--backup-dots")
    assert (sandbox.backup / "dotfiles" / ".zshrc").read_text() == "new"
    assert "dotfiles_path" not in sandbox.read_config()

    answer(" No")  # Only asked to commit
    run("--backup-dots")


def test_first_run_with_a_new_config(sandbox, first_run, answer):
    """backup_path is unused, so it's only kept if it isn't the default."""
    sandbox.config_path.unlink()
    answer(ONLY_DOTFILES, " No", " No", inputs=[""])
    run("--backup-dots")
    assert "backup_path" not in sandbox.read_config()

    # The backup folder exists now, but there's no full backup in it, so it asks again
    run("--delete-config")
    answer(None)
    run("--backup-dots", exit_code=1)
    run("--destroy-backup", exit_code=1)
    assert (sandbox.home / DEFAULT / ".zshrc").read_text() == "new"


def test_custom_backup_path_is_kept(sandbox, dots):
    run("--dots-repo", str(dots))
    assert sandbox.read_config()["backup_path"] == str(sandbox.backup)


@pytest.mark.parametrize("data_home", [None, "data"])
def test_full_backup_without_a_path_in_the_config(
    sandbox, first_run, answer, monkeypatch, data_home
):
    if data_home:
        monkeypatch.setenv("XDG_DATA_HOME", str(sandbox.home / data_home))
    config = sandbox.read_config()
    del config["backup_path"]
    sandbox.config_path.write_text(json.dumps(config))
    answer(ALL, " No", " No")
    run("--backup-dots")
    backup = sandbox.home / (data_home or ".local/share") / "shallow-backup"
    assert (backup / "dotfiles" / ".zshrc").read_text() == "new"


def test_first_run_opens_the_dotfiles_menu(sandbox, first_run, answer, monkeypatch):
    opened = []
    monkeypatch.setattr(
        "shallow_backup.dotfiles_only.edit_config", lambda: opened.append(True)
    )
    answer(ONLY_DOTFILES, " Edit config", inputs=[""])
    run()
    assert opened


def test_cancelled_first_run_asks_again(sandbox, first_run, answer):
    for _ in range(2):
        answer(None)
        run("--backup-dots", exit_code=1)
    assert not sandbox.backup.exists()


def test_first_dry_run_does_not_save_the_choice(sandbox, first_run, answer):
    for _ in range(2):
        answer(ONLY_DOTFILES, inputs=[""])
        assert "Would have created" in run("--backup-dots", "--dry-run")
    assert "dotfiles_path" not in sandbox.read_config()
    assert not (sandbox.home / DEFAULT).exists()
    assert not sandbox.backup.exists()


def test_version_does_not_ask(sandbox, first_run, answer):
    answer()
    run("--version")


def test_first_run_in_a_script_does_not_ask(sandbox, first_run, answer, monkeypatch):
    monkeypatch.setattr(main, "sys", sys)  # CliRunner's stdin isn't a terminal
    answer(" No", " No")
    run("--backup-dots")
    assert (sandbox.backup / "dotfiles" / ".zshrc").exists()


@pytest.fixture
def new_machine(sandbox, dots, monkeypatch):
    """A default config, and a repo with its own config. The new machine has no .zshrc."""
    in_repo = dots / f":{str(sandbox.config_path)[1:]}"
    in_repo.parent.mkdir(parents=True)
    dotfiles = {".zshrc": {}, str(sandbox.config_path): {}}
    in_repo.write_text(json.dumps({**sandbox.read_config(), "dotfiles": dotfiles}))
    git(dots, "add", "-A")
    git(dots, "commit", "-qm", "config")
    url = sandbox.root / "remote"
    dots.rename(url)
    sandbox.config_path.unlink()
    (sandbox.home / ".zshrc").unlink()
    terminal = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(
        "shallow_backup.dotfiles_only.sys",
        SimpleNamespace(stdin=terminal, exit=sys.exit),
    )
    return url.as_uri()


def test_restore(sandbox, new_machine, answer):
    answer()
    run("--restore-dots-from-repo", new_machine)
    assert (sandbox.home / ".zshrc").read_text() == "old"
    assert sandbox.read_config()["dotfiles_path"] == f"~/{DEFAULT}"
    assert_no_parent(sandbox)
    run("--restore-dots-from-repo", new_machine)  # Safe to repeat


@pytest.fixture
def repo_on_disk(sandbox, new_machine):
    (sandbox.root / "remote").rename(sandbox.home / "mydots")
    return sandbox.home / "mydots"


def test_restore_from_a_path(sandbox, repo_on_disk, answer, monkeypatch):
    answer()
    monkeypatch.chdir(sandbox.home)
    for path in ("mydots", "~/mydots/", str(repo_on_disk)):  # Safe to repeat
        run("--restore-dots-from-repo", path)
    assert (sandbox.home / ".zshrc").read_text() == "old"
    assert sandbox.read_config()["dotfiles_path"] == "~/mydots"
    assert git(repo_on_disk, "status", "--porcelain") == ""
    assert not (sandbox.home / DEFAULT).exists()


def test_restore_from_a_path_to_another_directory(sandbox, repo_on_disk, answer):
    answer()
    run("--restore-dots-from-repo", "~/mydots", "--dots-repo", "~/dots")
    assert sandbox.read_config()["dotfiles_path"] == "~/dots"
    assert git(sandbox.home / "dots", "remote", "get-url", "origin").strip() == str(
        repo_on_disk
    )


def test_restore_from_a_bare_repo(sandbox, repo_on_disk, answer):
    """It has no files to use where it is, so it's cloned."""
    git(sandbox.home, "clone", "-q", "--bare", str(repo_on_disk), "bare.git")
    answer()
    run("--restore-dots-from-repo", "~/bare.git")
    assert (sandbox.home / ".zshrc").read_text() == "old"
    assert sandbox.read_config()["dotfiles_path"] == f"~/{DEFAULT}"


def test_restore_refuses_a_folder_that_is_not_a_repo(sandbox, new_machine):
    (sandbox.home / "folder").mkdir()
    output = run("--restore-dots-from-repo", "~/folder", exit_code=1)
    assert "isn't a git repo" in output
    assert "dotfiles_path" not in sandbox.read_config()


def test_first_run_can_restore_from_a_path(sandbox, repo_on_disk, answer, monkeypatch):
    terminal = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(main, "sys", SimpleNamespace(stdin=terminal, exit=sys.exit))
    sandbox.backup.rmdir()
    answer(EXISTING_REPO, inputs=["~/mydots"])  # Doesn't ask where to clone it
    run()
    assert (sandbox.home / ".zshrc").read_text() == "old"
    assert sandbox.read_config()["dotfiles_path"] == "~/mydots"


def test_restore_to_another_directory(sandbox, new_machine, answer):
    answer()
    run(
        "--restore-dots-from-repo",
        new_machine,
        "--dots-repo",
        str(sandbox.home / "dots"),
    )
    assert (sandbox.home / "dots" / ".zshrc").is_file()
    assert sandbox.read_config()["dotfiles_path"] == "~/dots"


@pytest.mark.parametrize(
    ("choice", "exit_code", "expected"), [(" Yes", 0, "old"), (" No", 1, "mine")]
)
def test_restore_asks_before_replacing(
    sandbox, new_machine, answer, choice, exit_code, expected
):
    (sandbox.home / ".zshrc").write_text("mine")
    answer(choice)
    output = run("--restore-dots-from-repo", new_machine, exit_code=exit_code)
    assert ".zshrc" in output
    assert (sandbox.home / ".zshrc").read_text() == expected


def test_restore_in_a_script_never_replaces(sandbox, new_machine, answer, monkeypatch):
    monkeypatch.setattr("shallow_backup.dotfiles_only.sys", sys)
    (sandbox.home / ".zshrc").write_text("mine")
    answer()
    run("--restore-dots-from-repo", new_machine, exit_code=1)
    assert (sandbox.home / ".zshrc").read_text() == "mine"


def test_restore_dry_run(sandbox, new_machine, answer):
    answer()
    assert "Would have cloned" in run(
        "--restore-dots-from-repo", new_machine, "--dry-run"
    )
    assert not (sandbox.home / DEFAULT).exists()


KEEP = " Use the repo's config, and keep backing these up too"
ONLY_REPO = " Use only the repo's config"


@pytest.fixture
def machine_with_config(sandbox, new_machine):
    """A machine that backs up a dotfile that isn't in the repo's config."""
    (sandbox.home / ".mine").write_text("mine")
    sandbox.write_config(
        dotfiles={".zshrc": {}, ".mine": {}, ".gone": {}},
        **{"dotfiles-gitignore": [".mine-secret"]},
    )
    return new_machine


@pytest.mark.parametrize(("choice", "kept"), [(KEEP, True), (ONLY_REPO, False)])
def test_restore_with_an_existing_config(
    sandbox, machine_with_config, answer, choice, kept
):
    old_config = sandbox.config_path.read_text()
    later = [" No"] if kept else []  # Don't sync now
    answer(choice, *later)
    output = run("--restore-dots-from-repo", machine_with_config)
    assert "~/.mine" in output
    assert ("Run --sync-dots" in output) == kept
    assert ".gone" not in output  # It isn't on this machine
    config = sandbox.read_config()
    assert (".mine" in config["dotfiles"]) == kept
    assert ".mine-secret" in config["dotfiles-gitignore"]
    assert str(sandbox.config_path) in config["dotfiles"]
    assert config["dotfiles_path"] == f"~/{DEFAULT}"
    assert (sandbox.home / ".zshrc").read_text() == "old"
    assert (sandbox.home / ".mine").read_text() == "mine"
    assert sandbox.config_path.with_name("shallow-backup.json.bak").read_text() == (
        old_config
    )

    answer(*later)
    run("--restore-dots-from-repo", machine_with_config)  # Safe to repeat
    assert sandbox.read_config() == config


def test_restore_then_sync_shares_the_kept_dotfiles(
    sandbox, machine_with_config, answer
):
    answer(KEEP, " No")
    run("--restore-dots-from-repo", machine_with_config)
    output = run("--sync-dots", "--dry-run")
    from_machine = output.split("From this machine")[1]
    assert sandbox.config_path.name in from_machine
    assert ".mine" in from_machine
    assert "From the repo" not in output


@pytest.fixture
def repo_config(sandbox, new_machine):
    """Change the config in the repo that is restored from."""
    repo = sandbox.root / "remote"
    path = repo / f":{str(sandbox.config_path)[1:]}"

    def change(function, files=()):
        config = json.loads(path.read_text())
        function(config)
        path.write_text(json.dumps(config))
        for name, text in dict(files).items():
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_text(text)
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "change")

    return change


def test_reinstall_keeps_the_dotfiles_that_are_not_in_the_repo(
    sandbox, machine_with_config, answer
):
    (sandbox.home / ".zshrc").write_text("here")
    answer(KEEP, " No")  # Don't replace .zshrc
    run("--restore-dots-from-repo", machine_with_config, exit_code=1)
    config = sandbox.read_config()
    answer()
    run("--reinstall-dots")
    assert (sandbox.home / ".zshrc").read_text() == "old"
    assert ".mine" in sandbox.read_config()["dotfiles"]
    assert ".mine-secret" in sandbox.read_config()["dotfiles-gitignore"]
    assert sandbox.read_config() == config


def test_interrupted_restore_keeps_the_choice(
    sandbox, machine_with_config, repo_config, answer, monkeypatch
):
    # The config is the first file, so it's before the interruption
    repo_config(
        lambda config: config.update(
            dotfiles={str(sandbox.config_path): {}, ".zshrc": {}}
        )
    )
    copy = reinstall_module.copy

    def fail(source, dest):
        copy(source, dest)
        raise KeyboardInterrupt

    monkeypatch.setattr(reinstall_module, "copy", fail)
    answer(KEEP)
    run("--restore-dots-from-repo", machine_with_config, exit_code=1)
    assert ".mine" in sandbox.read_config()["dotfiles"]
    monkeypatch.setattr(reinstall_module, "copy", copy)
    answer(" No")
    run("--restore-dots-from-repo", machine_with_config)
    assert ".mine" in sandbox.read_config()["dotfiles"]
    assert sandbox.read_config()["dotfiles_path"] == f"~/{DEFAULT}"


def test_restore_continues_after_files_that_cannot_be_installed(
    sandbox, machine_with_config, repo_config, answer
):
    """One in a folder that can't be created, and one that is a symlink into the repo."""
    locked = sandbox.root / "locked"
    locked.mkdir()
    locked.chmod(0o555)
    file = f"{locked}/app/conf"
    repo_config(
        lambda config: config.update(
            dotfiles={
                str(sandbox.config_path): {},
                file: {},
                ".linked": {},
                ".zshrc": {},
            }
        ),
        {":" + file[1:]: "x", ".linked": "linked"},
    )
    repo = sandbox.root / "remote"
    (sandbox.home / ".linked").symlink_to(repo / ".linked")
    answer(KEEP, " No")
    output = run("--restore-dots-from-repo", str(repo))
    locked.chmod(0o755)
    assert "permission errors" in output
    assert (sandbox.home / ".zshrc").read_text() == "old"
    assert (repo / ".linked").read_text() == "linked"
    assert ".mine" in sandbox.read_config()["dotfiles"]


def test_reinstall_with_the_absolute_path_of_the_config(
    sandbox, dots, answer, monkeypatch
):
    config_path = sandbox.home / "shallow-backup.json"
    sandbox.config_path.rename(config_path)
    monkeypatch.setenv("SHALLOW_BACKUP_TEST_CONFIG_PATH", str(config_path))
    get_config_path.cache_clear()
    config = json.loads(config_path.read_text())
    config["dotfiles"][str(config_path)] = {}
    config["dotfiles_path"] = str(dots)
    config_path.write_text(json.dumps(config))
    in_repo = dots / f":{str(config_path)[1:]}"
    in_repo.parent.mkdir(parents=True)
    in_repo.write_text("{}")
    answer()
    run("--reinstall-dots")
    assert (sandbox.home / ".zshrc").read_text() == "old"
    assert json.loads(config_path.read_text()) == config


@pytest.mark.parametrize("missing", ["lowest_supported_version", "dotfiles"])
@pytest.mark.parametrize("dry_run", [[], ["--dry-run"]])
def test_restore_refuses_an_old_config_in_the_repo(
    sandbox, machine_with_config, repo_config, answer, missing, dry_run
):
    repo_config(lambda config: config.pop(missing))
    git(sandbox.home, "clone", "-q", machine_with_config, DEFAULT)
    old_config = sandbox.config_path.read_text()
    answer()
    output = run("--restore-dots-from-repo", machine_with_config, *dry_run, exit_code=1)
    assert "before v5.0" in output
    assert sandbox.config_path.read_text() == old_config
    assert not list(sandbox.root.glob("*.bak*"))
    assert not (sandbox.home / ".zshrc").exists()


@pytest.mark.parametrize("nested_repo", [False, True])
def test_restore_keeps_the_rules_of_a_full_backup(
    sandbox, new_machine, answer, nested_repo
):
    """The parent's .gitignore doesn't apply to dotfiles that have their own repo."""
    if nested_repo:
        (sandbox.backup / "dotfiles" / ".git").mkdir(parents=True)
    sandbox.write_config(
        dotfiles={".zshrc": {}},
        **{
            "root-gitignore": [
                "dotfiles/.app/token",
                "dotfiles/.netrc",
                "dotfiles/.ssh",
                "*.key",
                "packages/list",
            ],
            "dotfiles-gitignore": [".ssh"],
        },
    )
    before = json.loads(
        next((sandbox.root / "remote").glob(":*/**/shallow-backup.json")).read_text()
    )["dotfiles-gitignore"]
    answer()
    run("--restore-dots-from-repo", new_machine)
    added = [
        rule
        for rule in sandbox.read_config()["dotfiles-gitignore"]
        if rule not in before and rule != "*.log"  # From the repo's .gitignore
    ]
    assert added == ([] if nested_repo else [".app/token", "/.netrc", "*.key"])


@pytest.mark.parametrize("committed", [True, False])
@pytest.mark.parametrize("interrupted", [False, True])
def test_restore_keeps_what_was_in_the_repo_before(
    sandbox, new_machine, repo_config, answer, monkeypatch, committed, interrupted
):
    """The repo has a record from when it was part of a full backup on this machine."""
    repo = sandbox.root / "remote"

    def remove(config):
        config["dotfiles"].pop(".mine")
        config["dotfiles-gitignore"].remove(".app/token")

    (sandbox.home / ".mine").write_text("mine")
    repo_config(
        lambda config: (
            config["dotfiles"].update({".mine": {}}),
            config["dotfiles-gitignore"].append(".app/token"),
        )
    )
    in_repo = repo / f":{str(sandbox.config_path)[1:]}"
    sandbox.config_path.write_text(in_repo.read_text())
    record_matching_files(str(repo), str(sandbox.home))
    assert ".mine" in last_synced_config(str(repo))["dotfiles"]
    if committed:
        repo_config(remove)
    else:
        config = json.loads(in_repo.read_text())
        remove(config)
        in_repo.write_text(json.dumps(config))

    if interrupted:
        with monkeypatch.context() as patch:
            patch.setattr(reinstall_module, "copy", raise_interrupt)
            answer(KEEP)
            run("--restore-dots-from-repo", str(repo), exit_code=1)
        answer(" No")
    else:
        answer(KEEP, " No")
    run("--restore-dots-from-repo", str(repo))
    assert ".mine" in sandbox.read_config()["dotfiles"]
    assert ".app/token" in sandbox.read_config()["dotfiles-gitignore"]


def test_restore_does_not_copy_other_files_into_the_repo(sandbox, new_machine, answer):
    """The default config has .ssh in it."""
    (sandbox.home / ".ssh").mkdir()
    (sandbox.home / ".ssh" / "id").write_text("private key")
    answer()
    run("--restore-dots-from-repo", new_machine)
    repo = sandbox.home / DEFAULT
    oid = git(repo, "hash-object", str(sandbox.home / ".ssh" / "id")).strip()
    assert oid not in git(
        repo, "cat-file", "--batch-check", "--batch-all-objects", "--unordered"
    )


@pytest.mark.parametrize("command", ["--reinstall-dots", "--restore-dots-from-repo"])
def test_discarding_changes_in_the_repo_keeps_the_dotfiles_here(
    sandbox, new_machine, answer, command
):
    repo = sandbox.root / "remote"
    in_repo = repo / f":{str(sandbox.config_path)[1:]}"
    (sandbox.home / ".mine").write_text("mine")
    config = json.loads(in_repo.read_text())
    config["dotfiles"][".mine"] = {}
    config["dotfiles-gitignore"].append(".app/token")
    in_repo.write_text(json.dumps(config))  # Not committed
    sandbox.config_path.write_text(in_repo.read_text())
    answer()
    run("--restore-dots-from-repo", str(repo))
    git(repo, "stash")
    answer(" No")
    run(*([command, str(repo)] if "restore" in command else [command]))
    assert ".mine" in sandbox.read_config()["dotfiles"]
    assert ".app/token" in sandbox.read_config()["dotfiles-gitignore"]


def test_restore_again_removes_what_was_removed_from_the_repo(
    sandbox, machine_with_config, repo_config, answer
):
    repo_config(lambda config: config["dotfiles"].update({".x": {}}), {".x": "x"})
    answer(KEEP, " No")
    run("--restore-dots-from-repo", machine_with_config)
    assert ".x" in sandbox.read_config()["dotfiles"]
    repo_config(lambda config: config["dotfiles"].pop(".x"))
    git(sandbox.home / DEFAULT, "pull", "-q")
    answer(" No")
    run("--restore-dots-from-repo", machine_with_config)
    assert ".x" not in sandbox.read_config()["dotfiles"]
    assert ".mine" in sandbox.read_config()["dotfiles"]
    assert (sandbox.home / ".x").exists()


def test_restore_with_a_config_that_is_a_symlink_into_the_repo(
    sandbox, new_machine, answer
):
    repo = sandbox.root / "remote"
    sandbox.config_path.symlink_to(repo / f":{str(sandbox.config_path)[1:]}")
    answer()
    run("--restore-dots-from-repo", str(repo))
    assert sandbox.config_path.is_symlink()
    assert (sandbox.home / ".zshrc").read_text() == "old"


def test_restore_warns_about_an_outdated_clone(
    sandbox, new_machine, repo_config, answer
):
    git(sandbox.home, "clone", "-q", new_machine, DEFAULT)
    answer()
    assert "WARNING" not in run("--restore-dots-from-repo", new_machine)
    repo_config(lambda config: None, {".zshrc": "newest"})
    assert "behind its remote" in run("--restore-dots-from-repo", new_machine)


def test_restore_can_sync_the_kept_dotfiles(
    sandbox, machine_with_config, answer, monkeypatch
):
    synced = []

    def sync(path, **_):
        synced.append((path, ".mine" in sandbox.read_config()["dotfiles"]))
        return 0

    monkeypatch.setattr("shallow_backup.dotfiles_only.sync_dotfiles", sync)
    answer(KEEP, " Yes")
    run("--restore-dots-from-repo", machine_with_config)
    assert synced == [(str(sandbox.home / DEFAULT), True)]


@pytest.mark.parametrize("args", [[], ["--dry-run"]])
def test_restore_can_stop_before_changing_the_config(
    sandbox, machine_with_config, answer, args
):
    git(sandbox.home, "clone", "-q", machine_with_config, DEFAULT)
    old_config = sandbox.config_path.read_text()
    answer(*([] if args else [" Stop"]))
    output = run(
        "--restore-dots-from-repo", machine_with_config, *args, exit_code=not args
    )
    assert "~/.mine" in output
    assert sandbox.config_path.read_text() == old_config
    assert not (sandbox.home / ".zshrc").exists()


def test_restore_in_a_script_never_drops_dotfiles(
    sandbox, machine_with_config, answer, monkeypatch
):
    monkeypatch.setattr("shallow_backup.dotfiles_only.sys", sys)
    old_config = sandbox.config_path.read_text()
    answer()
    run("--restore-dots-from-repo", machine_with_config, exit_code=1)
    assert sandbox.config_path.read_text() == old_config


def test_restore_does_not_ask_if_the_repo_has_every_dotfile(
    sandbox, new_machine, answer, monkeypatch
):
    monkeypatch.setattr("shallow_backup.dotfiles_only.sys", sys)
    sandbox.write_config(dotfiles={".zshrc": {}})
    answer()
    run("--restore-dots-from-repo", new_machine)
    assert (sandbox.home / ".zshrc").read_text() == "old"


def test_restore_refuses_a_machine_with_another_dotfiles_repo(sandbox, new_machine):
    sandbox.write_config(dotfiles_path="~/other")
    assert "already uses" in run("--restore-dots-from-repo", new_machine, exit_code=1)
    assert not (sandbox.home / DEFAULT).exists()


def test_restore_refuses_another_directory(sandbox, new_machine):
    (sandbox.home / DEFAULT).mkdir(parents=True)
    (sandbox.home / DEFAULT / "file").write_text("")
    assert "isn't a clone" in run("--restore-dots-from-repo", new_machine, exit_code=1)
    assert "dotfiles_path" not in sandbox.read_config()


def test_default_path_uses_xdg_data_home(sandbox, new_machine, answer, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(sandbox.home / "data"))
    answer()
    run("--restore-dots-from-repo", new_machine)
    assert sandbox.read_config()["dotfiles_path"] == "~/data/shallow-backup/dotfiles"


@pytest.mark.parametrize("args", [[], ["--backup-dots"]])
def test_first_run_can_restore(sandbox, new_machine, answer, monkeypatch, args):
    """Even with --backup-dots, it installs the repo instead of overwriting it."""
    terminal = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(main, "sys", SimpleNamespace(stdin=terminal, exit=sys.exit))
    sandbox.backup.rmdir()
    answer(EXISTING_REPO, inputs=["", new_machine, "~/dots"])  # Asks again for the URL
    run(*args)
    assert (sandbox.home / ".zshrc").read_text() == "old"
    assert sandbox.read_config()["dotfiles_path"] == "~/dots"
    assert git(sandbox.home / "dots", "status", "--porcelain") == ""
    assert not (sandbox.home / "shallow-backup").exists()


@pytest.mark.parametrize(
    ("args", "choice"),
    [
        (["--backup-dots"], None),
        (["--backup-all", "--remote", "url"], None),
        (["--reinstall-dots"], None),
        (["--dots-repo", "elsewhere"], None),
        (["--destroy-backup"], None),
        ([], " Back up dotfiles"),
        ([], " Reinstall dotfiles"),
        ([], " Add path to config"),
        ([], " Remove path from config"),
        ([], " Edit config"),
    ],
)
def test_dry_run_changes_no_files(sandbox, dots, answer, args, choice):
    """Nothing mocked but the menu. Any other prompt fails the test."""
    run("--dots-repo", str(dots))
    answer(*[choice] if choice else [])
    before = snapshot(sandbox.root)
    run("--dry-run", *args, exit_code=int("--destroy-backup" in args))
    assert snapshot(sandbox.root) == before
    assert sandbox.calls() == []


def test_dry_run_does_not_use_the_config_in_the_repo(sandbox, new_machine):
    clone = sandbox.home / "clone"
    git(sandbox.root, "clone", "-q", new_machine, str(clone))
    run("--version")  # Creates the default config
    before = snapshot(sandbox.root)
    output = run("--dots-repo", str(clone), "--reinstall-dots", "--dry-run")
    assert "Would have used the config" in output
    assert snapshot(sandbox.root) == before


def test_backup_ends_with_a_summary_of_copy_errors(sandbox, dots, answer):
    run("--dots-repo", str(dots))
    (sandbox.home / ".linuxrc").symlink_to(sandbox.home / "gone")
    answer(" No")  # Don't commit
    output = run("--backup-dots", exit_code=1)
    summary = output.partition("This backup is incomplete")[2]
    assert " - ~/.linuxrc (kept the copy from an earlier backup)" in summary
    assert (dots / ".zshrc").read_text() == "new"
    assert (dots / ".linuxrc").read_text() == "only on linux"


def test_ignored_backup_path_is_explained(sandbox, dots, answer):
    answer()
    # The backup_path of the sandbox isn't the default, so it's kept
    run("--dots-repo", str(dots))
    config = sandbox.read_config()
    assert list(config)[:3] == ["manage", "dotfiles_path", "backup_path"]
    assert "is ignored" not in run("--backup-dots", "--dry-run")

    del config["manage"]
    sandbox.config_path.write_text(json.dumps(config))
    output = run("--backup-dots", "--dry-run")
    assert f"backup_path ({sandbox.backup}) is ignored" in output

    del config["backup_path"]
    sandbox.config_path.write_text(json.dumps(config))
    assert "is ignored" not in run("--backup-dots", "--dry-run")


def test_backup_path_is_not_ignored_without_dotfiles_path(sandbox, answer):
    answer()
    assert "is ignored" not in run("--backup-dots", "--dry-run")


def test_paths_are_moved_to_the_top_of_an_existing_config(sandbox, dots, answer):
    answer(" No", " No")  # Don't commit
    run("--dots-repo", str(dots))
    config = sandbox.read_config()
    del config["manage"]
    paths = {key: config.pop(key) for key in ("backup_path", "dotfiles_path")}
    before = json.dumps({**config, **paths}, indent=2)
    sandbox.config_path.write_text(before)

    run("--backup-dots", "--dry-run")
    assert sandbox.config_path.read_text() == before

    assert "Moved dotfiles_path" in run("--backup-dots")
    after = sandbox.config_path.read_text()
    assert list(json.loads(after))[:2] == ["dotfiles_path", "backup_path"]
    assert json.loads(after) == json.loads(before)

    assert "Moved dotfiles_path" not in run("--backup-dots")
    assert sandbox.config_path.read_text() == after


MENU = "Change what to manage"


@pytest.fixture
def both(sandbox, dots, monkeypatch):
    """A config with both paths and no choice, in a terminal."""
    run("--dots-repo", str(dots))
    config = sandbox.read_config()
    del config["manage"]
    sandbox.config_path.write_text(json.dumps(config))
    terminal = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(main, "sys", SimpleNamespace(stdin=terminal, exit=sys.exit))
    return SimpleNamespace(
        dotfiles=" Just my dotfiles, in ~/dotfiles",
        all=" All: dotfiles, packages, fonts and app configs, in "
        + str(sandbox.backup),
    )


def set_manage(sandbox, value):
    config = {"manage": None, **sandbox.read_config()}
    config["manage"] = value
    sandbox.config_path.write_text(json.dumps(config))


def test_choice_between_both_paths_is_saved(sandbox, both, answer):
    answer(both.dotfiles, " Reinstall dotfiles")
    assert "is ignored" not in run()
    config = sandbox.read_config()
    assert list(config)[:3] == ["manage", "dotfiles_path", "backup_path"]
    assert config["manage"] == "dotfiles_only"

    answer(" Reinstall dotfiles")  # Only asked once
    run()


def test_choice_can_be_postponed(sandbox, both, answer):
    for _ in range(2):
        answer(" Decide later", " Reinstall dotfiles")
        assert "is ignored" in run()
    assert "manage" not in sandbox.read_config()
    answer(None)
    run(exit_code=1)
    assert "manage" not in sandbox.read_config()


@pytest.mark.parametrize(
    "args", [("--backup-dots", "--dry-run"), ("--reinstall-dots",)]
)
def test_flags_do_not_ask(both, answer, args):
    answer()
    assert "is ignored" in run(*args)


def test_scripts_do_not_ask(both, answer, monkeypatch):
    script = SimpleNamespace(isatty=lambda: False)
    monkeypatch.setattr(main, "sys", SimpleNamespace(stdin=script, exit=sys.exit))
    answer(" Reinstall dotfiles")
    assert "is ignored" in run()


def test_everything_uses_the_full_backup(sandbox, dots, both, answer):
    before = git(dots, "rev-parse", "HEAD")
    set_manage(sandbox, "all")
    answer(" No", " No")  # Don't set a remote, and don't commit
    run("--backup-dots")
    assert (sandbox.backup / "dotfiles").is_dir()
    assert git(dots, "rev-parse", "HEAD") == before
    assert not git(dots, "status", "--porcelain")


def test_switching_to_another_clone_stops_to_sync(sandbox, dots, both, answer):
    clone = sandbox.backup / "dotfiles"
    git(sandbox.root, "clone", "-q", str(dots), str(clone))
    answer(both.all)  # No other menu
    assert "--sync-dots before the next backup" in run()
    assert sandbox.read_config()["manage"] == "all"
    assert not git(clone, "status", "--porcelain")
    assert not (sandbox.backup / ".git").exists()


def test_menus_can_change_what_to_manage(sandbox, dots, both, answer):
    set_manage(sandbox, "dotfiles_only")
    before = sandbox.config_path.read_text()
    answer(f" {MENU}")
    run("--dry-run")
    answer(f" {MENU}", " Cancel")
    run()
    assert sandbox.config_path.read_text() == before

    answer(f" {MENU}", both.all)
    run()
    assert sandbox.read_config()["manage"] == "all"

    answer(f" {MENU}", both.dotfiles)
    assert "--sync-dots before the next backup" in run()
    config = sandbox.read_config()
    assert config["manage"] == "dotfiles_only"
    assert config["backup_path"] == str(sandbox.backup)


def test_full_backup_can_change_to_a_new_dotfiles_repo(sandbox, first_run, answer):
    answer(ALL, f" {MENU}", ONLY_DOTFILES, inputs=["~/dots"])
    run()
    config = sandbox.read_config()
    assert (config["manage"], config["dotfiles_path"]) == ("dotfiles_only", "~/dots")


def test_dots_repo_goes_back_to_dotfiles(sandbox, dots, both):
    set_manage(sandbox, "all")
    run("--dots-repo", str(dots))
    assert sandbox.read_config()["manage"] == "dotfiles_only"


@pytest.mark.parametrize("value", ["everything", "", ["all"]])
def test_invalid_manage_is_refused(sandbox, both, answer, value):
    answer()
    set_manage(sandbox, value)
    assert "manage is" in run("--backup-all", exit_code=1)
    assert not (sandbox.backup / ".git").exists()


def test_manage_dotfiles_needs_a_path(sandbox, answer):
    answer()
    sandbox.write_config(manage="dotfiles_only")
    assert "dotfiles_path is missing" in run("--backup-all", exit_code=1)


def test_destroy_backup_keeps_a_dotfiles_repo_inside_it(sandbox, dots, both, answer):
    inside = sandbox.backup / "dotfiles"
    dots.rename(inside)
    config = {**sandbox.read_config(), "dotfiles_path": str(inside)}
    sandbox.config_path.write_text(json.dumps(config))
    set_manage(sandbox, "all")
    git(sandbox.backup, "init", "-q")
    assert "Not deleting" in run("--destroy-backup", exit_code=1)
    answer(" Destroy backup")
    assert "Not deleting" in run(exit_code=1)
    assert (inside / ".git").is_dir()


def test_manage_flag(sandbox, dots, both, answer):
    answer()
    before = sandbox.config_path.read_text()
    run("--manage", "all", "--dry-run")
    assert sandbox.config_path.read_text() == before

    run("--manage", "all")
    assert sandbox.read_config()["manage"] == "all"
    assert "--sync-dots before the next backup" in run("--manage", "dotfiles_only")
    assert sandbox.read_config()["manage"] == "dotfiles_only"


def test_manage_flag_does_not_back_up_to_a_clone_that_needs_a_sync(
    sandbox, dots, both, answer
):
    clone = sandbox.backup / "dotfiles"
    git(sandbox.root, "clone", "-q", str(dots), str(clone))
    answer()
    run("--manage", "all", "--backup-all", exit_code=1)
    assert not git(clone, "status", "--porcelain")


def test_manage_flag_dry_run_previews_the_other_location(sandbox, dots, both, answer):
    answer()
    output = run("--manage", "all", "--backup-dots", "--dry-run")
    assert str(sandbox.backup) in output
    assert "is ignored" not in output


def test_manage_flag_needs_a_dotfiles_path(sandbox, answer):
    answer()
    before = sandbox.config_path.read_text()
    assert "dotfiles_path is missing" in run("--manage", "dotfiles_only", exit_code=1)
    assert sandbox.config_path.read_text() == before


def test_backup_path_switches_to_a_full_backup(sandbox, dots, both, answer):
    answer(" No")  # Don't set a remote
    run("--backup-path", str(sandbox.root / "full"))
    config = sandbox.read_config()
    assert config["manage"] == "all"
    assert config["backup_path"] == str(sandbox.root / "full")
    assert config["dotfiles_path"] == "~/dotfiles"


def test_every_run_says_what_is_managed(sandbox, dots, both, answer):
    just_dotfiles = "Managing just your dotfiles, in: \x1b[22m~/dotfiles"
    full_backup = f"Managing a full backup, in: \x1b[22m{sandbox.backup}"
    set_manage(sandbox, "dotfiles_only")
    answer(" Edit config", " Edit config")
    for args in (["--dry-run"], ["--backup-all", "--dry-run"]):
        assert just_dotfiles in run(*args)
    set_manage(sandbox, "all")
    for args in (["--dry-run"], ["--backup-all", "--dry-run"]):
        assert full_backup in run(*args)


def test_backup_all_commits_a_separate_dotfiles_repo(sandbox, dots, both, answer):
    set_manage(sandbox, "all")
    clone = sandbox.backup / "dotfiles"
    git(sandbox.root, "clone", "-q", str(dots), str(clone))
    answer(" No", " No", " No")  # Remote, commit the nested repo, commit the backup
    assert "Checking for separate git repo" in run("--backup-all")


def test_full_menu_can_sync(sandbox, dots, both, answer, monkeypatch):
    set_manage(sandbox, "all")
    clone = sandbox.backup / "dotfiles"
    git(sandbox.root, "clone", "-q", str(dots), str(clone))
    synced = []

    def sync(path, **options):
        # Sync needs a clean repo, so nothing can be set up before it
        assert not git(clone, "status", "--porcelain")
        synced.append((path, options))
        return 0

    monkeypatch.setattr(main, "sync_dotfiles", sync)
    answer(" Sync dotfiles")
    run("--no-ai")
    assert synced == [(str(clone), {"dry_run": False, "ai_tool": False})]
    assert not (sandbox.backup / ".git").exists()


def test_full_menu_only_sets_up_a_repo_if_it_is_needed(sandbox, both, answer):
    set_manage(sandbox, "all")
    answer(f" {MENU}", " Cancel")  # No question about a remote
    run()
    assert not (sandbox.backup / ".git").exists()


@pytest.mark.parametrize("manage", ["everything", "dotfiles"])
def test_menu_can_change_the_ai_tool(sandbox, both, answer, monkeypatch, manage):
    set_manage(sandbox, manage)
    for tool in ("codex", False):
        answer(" Change AI tool", tool)
        run()
        assert sandbox.read_config()["ai_tool"] == tool

    before = sandbox.config_path.read_text()
    answer(" Change AI tool", None)
    run(exit_code=1)
    answer(" Change AI tool")
    run("--dry-run")
    assert sandbox.config_path.read_text() == before


@pytest.mark.parametrize(
    ("config", "shown"),
    [
        ({}, "not chosen"),
        ({"ai_tool": "claude"}, "Claude"),
        ({"ai_tool": False}, "none"),
        ({"ai_tool": "other"}, "other"),
    ],
)
def test_menu_shows_the_ai_tool(sandbox, config, shown):
    sandbox.write_config(**config)
    assert menu_descriptions()[" Change AI tool"] == f"now: {shown}"
