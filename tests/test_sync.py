import json
import os
import subprocess

import pytest

from shallow_backup.git_wrapper import (
    FAILED_MERGE_REF,
    PRE_SYNC_REF,
    SYNCED_REF,
    DotfilesRepo,
)
from shallow_backup.printing import printable
from shallow_backup.sync import (
    ai_review,
    apply,
    command,
    prompts,
    record,
    record_matching_files,
    sync_dotfiles,
)
from shallow_backup.sync.merge import (
    CONFLICT,
    FROM_MACHINE,
    FROM_REPO,
    MERGED,
    NEW,
    SAME,
)
from shallow_backup.sync.plan import make_plan

CONFIG = ".config/shallow-backup.json"
LINES = "".join(f"line {i}\n" for i in range(20))


def write(directory, files):
    for path, contents in files.items():
        file = directory / path
        if contents is None:
            file.unlink()
        else:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(contents)


def config_text(entries, ignore=()):
    if not isinstance(entries, dict):
        entries = {entry: {} for entry in entries}
    return json.dumps(
        {
            "dotfiles": {**entries, CONFIG: {}},
            "dotfiles-gitignore": list(ignore),
            "ai_tool": False,
        },
        indent=2,
    )


class Env:
    """A dotfiles repo and a fake home directory."""

    def __init__(self, tmp_path):
        self.home = tmp_path / "home"
        self.dots = tmp_path / "backup" / "dotfiles"
        self.root = self.dots
        self.home.mkdir()
        self.dots.mkdir(parents=True)

    def git(self, *args):
        return subprocess.run(
            ["git", *args], cwd=self.root, check=True, capture_output=True, text=True
        ).stdout.strip()

    def init(self):
        self.git("init", "-q", "-b", "main")

    def commit(self, files, message="change"):
        write(self.dots, files)
        self.git("add", "-A", "-f")
        self.git("commit", "-q", "-m", message)

    def install(self, files):
        write(self.home, files)

    def config(self):
        file = self.home / CONFIG
        return json.loads(file.read_text()) if file.exists() else {"dotfiles": {}}

    def plan(self):
        return make_plan(
            DotfilesRepo(str(self.dots)), str(self.home), self.config(), CONFIG
        )

    def kinds(self):
        return {i.path: i.kind for i in self.plan().items if i.kind != SAME}

    def record(self):
        record_matching_files(str(self.dots), str(self.home))

    def sync(self, **kwargs):
        return sync_dotfiles(str(self.dots), str(self.home), **kwargs)

    def installed(self, path):
        file = self.home / path
        return file.read_text() if file.exists() else None

    def committed(self, path):
        result = subprocess.run(
            ["git", "show", f"HEAD:{path}"],
            cwd=self.root,
            capture_output=True,
            text=True,
            check=False,
        )
        return result.stdout if result.returncode == 0 else None


@pytest.fixture
def env(tmp_path, monkeypatch):
    git_config = tmp_path / "gitconfig"
    git_config.write_text("[user]\nname = Test\nemail = test@example.com\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(git_config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_EDITOR", "true")
    env = Env(tmp_path)
    env.init()
    for module in (command, record):
        monkeypatch.setattr(module, "get_config", env.config)
        monkeypatch.setattr(module, "config_repo_path", lambda: CONFIG)
    monkeypatch.setattr(apply, "install_trufflehog_git_hook", lambda repo: None)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    return env


@pytest.fixture
def answers(monkeypatch):
    """Answers to prompts. Any prompt that a test doesn't expect fails the test."""
    given = {"choose": [], "yes_no": [], "new": None}

    def choose(message, choices, default=None):
        answer = given["choose"].pop(0)
        assert answer in [value for _, value in choices], message
        return answer

    def choose_new_files(plan):
        new = plan.of_kind(NEW)
        if new:
            assert given["new"] is not None, [item.path for item in new]
        for item in new:
            if item.path not in given["new"]:
                item.merged = None

    def prompt_yes_no(*args, **kwargs):
        return given["yes_no"].pop(0)

    for module in (prompts, ai_review):
        monkeypatch.setattr(module, "choose", choose)
    monkeypatch.setattr(command, "choose_new_files", choose_new_files)
    for module in (prompts, ai_review, apply, command):
        monkeypatch.setattr(module, "prompt_yes_no", prompt_yes_no)
    return given


def outdated_machine(env):
    """
    A real sync that went wrong with --backup-dots: the laptop was last synced months ago,
    and had a few changes of its own.
    """
    old_config = config_text([".zshrc", ".rofi", ".nvim", ".jrnl", ".fastfetch"])
    old = {
        CONFIG: old_config,
        ".zshrc": LINES,
        ".rofi/config": "rofi\n",
        ".nvim/illuminate.lua": "illuminate\n",
        ".nvim/lock.json": "old\n",
        ".jrnl": "encrypt: true\n",
    }
    env.commit(old)
    env.install(old)
    new_config = config_text([".zshrc", ".nvim", ".jrnl", ".fastfetch", ".brewfile"])
    env.commit(
        {
            CONFIG: new_config,
            ".zshrc": LINES.replace("line 15\n", "faster nvm\n"),
            ".rofi/config": None,
            ".nvim/illuminate.lua": None,
            ".nvim/highlight.lua": "highlight\n",
            ".nvim/lock.json": "repo\n",
            ".fastfetch": "fastfetch\n",
            ".brewfile": "brew\n",
        }
    )
    env.install(
        {
            ".zshrc": "homebrew path\n" + LINES,
            ".jrnl": "encrypt: false\n",
            ".nvim/lock.json": "laptop\n",
            ".nvim/session": "shell history\n",
        }
    )


EXPECTED = {
    CONFIG: FROM_REPO,
    ".zshrc": MERGED,
    ".rofi/config": FROM_REPO,
    ".nvim/illuminate.lua": FROM_REPO,
    ".nvim/highlight.lua": FROM_REPO,
    ".nvim/lock.json": CONFLICT,
    ".nvim/session": NEW,
    ".jrnl": FROM_MACHINE,
    ".fastfetch": FROM_REPO,
    ".brewfile": FROM_REPO,
}


def test_outdated_machine_without_a_record(env):
    outdated_machine(env)
    assert env.kinds() == EXPECTED
    assert env.plan().guessed


def test_sync_outdated_machine(env, answers):
    outdated_machine(env)
    answers["choose"] = ["repo", "repo", "machine", "apply"]
    answers["new"] = []
    answers["yes_no"] = [True]
    assert env.sync() == 0

    assert env.installed(".zshrc") == env.committed(".zshrc")
    assert env.installed(".zshrc").startswith("homebrew path\n")
    assert "faster nvm\n" in env.installed(".zshrc")
    assert env.committed(".jrnl") == "encrypt: false\n"
    assert env.installed(".nvim/lock.json") == "repo\n"
    assert env.installed(".nvim/highlight.lua") == "highlight\n"
    assert env.installed(".fastfetch") == "fastfetch\n"
    assert env.installed(".brewfile") == "brew\n"
    assert env.installed(".rofi/config") is None
    assert env.installed(".nvim/illuminate.lua") is None
    # A declined file stays on the machine and out of the repo, also in the next sync.
    assert env.committed(".nvim/session") is None
    assert env.kinds() == {".nvim/session": NEW}
    assert env.installed(".nvim/session") == "shell history\n"
    # The versions from before the sync can be recovered.
    assert env.git("show", f"{PRE_SYNC_REF}:.nvim/lock.json") == "laptop"
    assert env.git("status", "--porcelain") == ""


def test_dry_run_changes_nothing(env, answers):
    outdated_machine(env)
    before = env.git("rev-parse", "HEAD")
    assert env.sync(dry_run=True) == 0
    assert env.git("rev-parse", "HEAD") == before
    assert env.git("for-each-ref", "refs/shallow-backup") == ""
    assert env.git("status", "--porcelain") == ""
    assert env.installed(".rofi/config") == "rofi\n"


def test_quit_changes_nothing(env, answers):
    outdated_machine(env)
    before = env.git("rev-parse", "HEAD")
    answers.update(choose=["machine", "quit"], new=[".nvim/session"])
    assert env.sync() == 1
    assert env.git("rev-parse", "HEAD") == before
    assert env.git("status", "--porcelain") == ""
    assert env.installed(".zshrc") == "homebrew path\n" + LINES


def simple(env, files, **config):
    files = {CONFIG: config_text([".a", ".dir"], **config), **files}
    env.commit(files)
    env.install(files)
    env.record()


def test_failed_commit_restores_the_repo(env, answers):
    simple(env, {".a": "1\n"})
    env.install({".a": "2\n"})
    hook = env.dots / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    before = env.git("rev-parse", "HEAD")
    answers["choose"] = ["apply"]
    assert env.sync() == 1
    assert env.git("rev-parse", "HEAD") == before
    assert env.git("status", "--porcelain") == ""
    assert env.git("show", f"{FAILED_MERGE_REF}:.a") == "2"
    # The change is still seen as this machine's.
    assert env.kinds() == {".a": FROM_MACHINE}


def test_record_tells_a_revert_from_an_outdated_file(env):
    simple(env, {".a": "1\n"})
    env.commit({".a": "2\n"})
    assert env.kinds() == {".a": FROM_REPO}
    env.install({".a": "2\n"})
    env.record()
    env.install({".a": "1\n"})
    # Without the record, this would look like an outdated file.
    assert env.kinds() == {".a": FROM_MACHINE}


def test_file_deleted_on_machine(env, answers):
    simple(env, {".a": "1\n", ".dir/b": "b\n"})
    env.install({".dir/b": None})
    assert env.kinds() == {".dir/b": FROM_MACHINE}
    answers["choose"] = ["apply"]
    assert env.sync() == 0
    assert env.committed(".dir/b") is None


def test_declined_deletion_is_asked_again(env, answers):
    simple(env, {".a": "1\n", ".dir/b": "b\n"})
    env.commit({".dir/b": None})
    answers.update(choose=["apply"], yes_no=[False])
    assert env.sync() == 0
    assert env.installed(".dir/b") == "b\n"
    assert env.committed(".dir/b") is None
    assert env.kinds() == {".dir/b": FROM_REPO}


def test_edited_on_machine_but_deleted_in_repo(env, answers):
    simple(env, {".a": "1\n"})
    env.commit({".a": None})
    env.install({".a": "2\n"})
    assert env.kinds() == {".a": CONFLICT}
    answers["choose"] = ["machine", "apply"]
    assert env.sync() == 0
    assert env.committed(".a") == "2\n"
    assert env.kinds() == {}


def test_edit_conflict(env, answers, monkeypatch, tmp_path):
    simple(env, {".a": "1\n"})
    env.commit({".a": "repo\n"})
    env.install({".a": "machine\n"})
    editor = tmp_path / "editor"
    # Leaves the markers in the first time.
    editor.write_text(
        f'#!/bin/sh\n[ -e {tmp_path}/ran ] && echo resolved > "$1"\ntouch {tmp_path}/ran\n'
    )
    editor.chmod(0o755)
    monkeypatch.setenv("EDITOR", str(editor))
    answers["choose"] = ["edit", "edit", "apply"]
    assert env.sync() == 0
    assert env.committed(".a") == env.installed(".a") == "resolved\n"


def test_binary_conflict_cannot_be_edited(env):
    simple(env, {".a": "1\0\n"})
    env.commit({".a": "2\0\n"})
    env.install({".a": "3\0\n"})
    (item,) = env.plan().of_kind(CONFLICT)
    assert item.conflict_text is None


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write to read-only files")
def test_failed_install_is_retried(env, answers):
    simple(env, {".a": "1\n"})
    env.commit({".a": "2\n"})
    (env.home / ".a").chmod(0o444)
    answers["choose"] = ["apply"]
    assert env.sync() == 1
    assert env.installed(".a") == "1\n"
    assert env.kinds() == {".a": FROM_REPO}


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read everything")
def test_unreadable_files_are_not_deleted(env):
    simple(env, {".a": "1\n", ".dir/b": "b\n"})
    env.install({".a": "2\n"})
    (env.home / ".dir").chmod(0)
    try:
        assert env.kinds() == {".a": FROM_MACHINE}
        assert any(".dir" in warning for warning in env.plan().warnings)
    finally:
        (env.home / ".dir").chmod(0o755)


@pytest.mark.parametrize("gitignore", ["", ".ssh\n"])
def test_record_does_not_store_files_that_are_not_in_the_repo(env, gitignore):
    config = config_text([".ssh", ".zshrc", ".vimrc"], ignore=[".ssh"])
    in_repo = {CONFIG: config, ".zshrc": "same\n", ".vimrc": "old\n"}
    env.commit({**in_repo, ".gitignore": gitignore})
    env.install({**in_repo, ".vimrc": "new\n", ".ssh/id": "private key\n"})
    before = env.git("cat-file", "--batch-all-objects", "--batch-check")

    env.record()
    synced = env.git("ls-tree", "-r", "--name-only", SYNCED_REF).splitlines()
    assert synced == [CONFIG, ".zshrc"]
    after = env.git("cat-file", "--batch-all-objects", "--batch-check")
    added = set(after.splitlines()) - set(before.splitlines())
    assert not [line for line in added if " blob " in line]


def test_ignored_files_and_nested_repos_are_skipped(env):
    simple(env, {".dir/b": "b\n", ".gitignore": "secret\n"}, ignore=[".dir/history"])
    env.install({f".dir/{name}": "x\n" for name in ("secret", "history", "new")})
    env.install({".dir/plugin/.git/HEAD": "x\n", ".dir/plugin/file": "x\n"})
    assert env.kinds() == {".dir/new": NEW}


def test_warns_about_gitignore_rules_missing_from_config(env):
    simple(env, {".gitignore": "kept\nlost\n"}, ignore=["kept"])
    (warning,) = [w for w in env.plan().warnings if "gitignore" in w]
    assert "lost" in warning and "kept" not in warning


def test_conditions(env):
    entries = {
        ".no_backup": {"backup_condition": "false"},
        ".no_reinstall": {"reinstall_condition": "false"},
    }
    files = {CONFIG: config_text(entries), ".no_backup": "1\n", ".no_reinstall": "1\n"}
    env.commit(files)
    env.install(files)
    env.record()
    env.install({".no_backup": "machine\n"})
    env.commit({".no_reinstall": "repo\n"})
    plan = env.plan()
    assert plan.merged_tree() == DotfilesRepo(str(env.dots)).dotfiles_tree("HEAD")
    assert ".no_reinstall" not in [item.path for item in plan.to_install()]


def test_install_keeps_symlinks_and_executable_bit(env, answers):
    simple(env, {".a": "1\n"})
    (env.home / "real").write_text("1\n")
    (env.home / ".a").unlink()
    (env.home / ".a").symlink_to(env.home / "real")
    (env.dots / ".a").chmod(0o755)
    env.commit({".a": "2\n"})
    answers["choose"] = ["apply"]
    assert env.sync() == 0
    assert (env.home / ".a").is_symlink()
    assert (env.home / "real").read_text() == "2\n"
    assert os.access(env.home / "real", os.X_OK)


def test_dirty_repo_is_refused(env, answers):
    simple(env, {".a": "1\n"})
    write(env.dots, {".a": "uncommitted\n"})
    assert env.sync() == 1
    assert (env.dots / ".a").read_text() == "uncommitted\n"


def test_needs_a_terminal(env, answers, monkeypatch):
    simple(env, {".a": "1\n"})
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    assert env.sync() == 1


def test_dotfiles_inside_the_backup_repo(env, answers):
    """Without a separate dotfiles repo, the rest of the backup must not change."""
    subprocess.run(["rm", "-rf", str(env.dots / ".git")], check=True)
    env.root = env.dots.parent
    env.init()
    write(env.root, {"packages/brew.txt": "brew\n"})
    simple(env, {".a": "1\n", ".dir/b": "b\n"}, ignore=[".dir/history"])
    env.install({".a": "2\n", ".dir/history": "x\n"})
    assert env.kinds() == {".a": FROM_MACHINE}
    answers["choose"] = ["apply"]
    assert env.sync() == 0
    assert env.committed("dotfiles/.a") == "2\n"
    assert env.committed("dotfiles/.dir/b") == "b\n"
    assert env.committed("packages/brew.txt") == "brew\n"


def test_absolute_paths(env, tmp_path, answers):
    outside = tmp_path / "etc" / "zshenv"
    write(tmp_path, {"etc/zshenv": "1\n"})
    repo_path = f":{str(outside)[1:]}"
    files = {CONFIG: config_text([str(outside)])}
    env.install(files)
    env.commit({**files, repo_path: "1\n"})
    env.record()
    env.commit({repo_path: "2\n"})
    assert env.kinds() == {repo_path: FROM_REPO}
    answers["choose"] = ["apply"]
    assert env.sync() == 0
    assert outside.read_text() == "2\n"


def test_pulls_and_pushes(env, answers, tmp_path):
    simple(env, {".a": LINES})
    remote = tmp_path / "remote.git"
    env.git("clone", "-q", "--bare", ".", str(remote))
    env.git("remote", "add", "origin", str(remote))
    env.git("push", "-q", "-u", "origin", "main")
    env.commit({".a": LINES + "from the other computer\n"})
    env.git("push", "-q")
    env.git("reset", "-q", "--hard", "HEAD~1")
    env.install({".a": "from this one\n" + LINES})
    answers.update(yes_no=[True, True], choose=["apply"])
    assert env.sync() == 0
    merged = "from this one\n" + LINES + "from the other computer\n"
    assert env.installed(".a") == merged
    assert env.git("rev-parse", "origin/main") == env.git("rev-parse", "HEAD")


def new_condition(env, command, key="backup_condition"):
    """The repo gets a new condition for .a, and both sides change the file."""
    files = {CONFIG: config_text([".a", ".b"]), ".a": "1\n", ".b": "1\n"}
    env.commit(files)
    env.install(files)
    env.record()
    env.commit(
        {
            CONFIG: config_text({".a": {key: command}, ".b": {}}),
            ".a": "repo\n",
            ".b": "2\n",
        }
    )
    env.install({".a": "machine\n"})


@pytest.mark.parametrize("key", ["backup_condition", "reinstall_condition"])
def test_dry_run_does_not_run_new_conditions(env, answers, tmp_path, capsys, key):
    new_condition(env, f"touch {tmp_path}/ran", key)
    assert env.sync(dry_run=True) == 0
    assert not (tmp_path / "ran").exists()
    assert "Not checked, so left alone: .a" in capsys.readouterr().out


def test_declined_condition_leaves_the_file_alone(env, answers, tmp_path):
    new_condition(env, f"touch {tmp_path}/ran")
    answers.update(yes_no=[False], choose=["apply"])
    assert env.sync() == 0
    assert not (tmp_path / "ran").exists()
    assert env.installed(".a") == "machine\n"
    assert env.committed(".a") == "repo\n"
    assert env.installed(".b") == "2\n"
    # The changes on this machine aren't merged yet, so they must not be lost next time.
    assert env.kinds() == {".a": CONFLICT}


def test_approved_condition_runs(env, answers, tmp_path):
    new_condition(env, f"touch {tmp_path}/ran")
    answers.update(yes_no=[True], choose=["machine", "apply"])
    assert env.sync() == 0
    assert (tmp_path / "ran").exists()
    assert env.committed(".a") == "machine\n"


def test_conditions_of_this_machine_run_without_asking(env, answers, tmp_path, capsys):
    config = config_text({".a": {"backup_condition": f"touch {tmp_path}/ran"}})
    files = {CONFIG: config, ".a": "1\n"}
    env.commit(files)
    env.install(files)
    assert env.sync(dry_run=True) == 0
    assert (tmp_path / "ran").exists()
    assert "Not checked" not in capsys.readouterr().out


def test_control_characters_cannot_hide_a_command():
    assert printable("evil\r\x1b[2Ktrue") == "evil\\r\\x1b[2Ktrue"


# Both the remote and this computer have new commits


@pytest.fixture
def diverge(env, tmp_path, answers):
    """Commit different files to the remote and to this computer's repo."""

    def diverge(before, remote, local, installed=None):
        simple(env, before)
        url = tmp_path / "remote.git"
        env.git("clone", "-q", "--bare", ".", str(url))
        env.git("remote", "add", "origin", str(url))
        env.git("push", "-q", "-u", "origin", "main")
        env.commit(remote, "remote")
        env.git("push", "-q")
        env.git("reset", "-q", "--hard", "HEAD~1")
        # Like a backup
        env.install(local if installed is None else installed)
        env.commit(local, "local")
        env.record()
        answers.update(yes_no=[True, True])

    return diverge


def assert_merged(env, remote):
    """The repo has a pushed merge commit, and nothing is left over."""
    assert env.git("log", "-1", "--format=%p").count(" ") == 1
    assert env.git("log", "-1", "--format=%s", "HEAD^2") == remote
    assert env.git("rev-parse", "origin/main") == env.git("rev-parse", "HEAD")
    assert env.git("status", "--porcelain") == ""
    assert not (env.root / ".git" / "MERGE_HEAD").exists()


def test_diverged_commits_are_merged(env, answers, diverge):
    diverge(
        before={
            CONFIG: config_text([".a", ".b", ".c"]),
            ".a": LINES,
            ".b": "1\n",
            ".c": "1\n",
        },
        remote={".a": LINES + "remote\n", ".b": "remote\n", "README.md": "hi\n"},
        local={".a": "local\n" + LINES, ".c": "local\n"},
    )
    answers["choose"] = ["apply"]
    assert env.sync() == 0
    assert_merged(env, "remote")
    expected = {".a": "local\n" + LINES + "remote\n", ".b": "remote\n", ".c": "local\n"}
    for path, contents in expected.items():
        assert env.installed(path) == env.committed(path) == contents
    assert env.committed("README.md") == "hi\n"
    assert env.kinds() == {}


@pytest.mark.parametrize(
    ("choice", "result"), [("repo", "remote\n"), ("machine", "local\n")]
)
def test_diverged_conflict(env, answers, diverge, choice, result):
    diverge({".a": "1\n"}, remote={".a": "remote\n"}, local={".a": "local\n"})
    answers["choose"] = [choice, "apply"]
    assert env.sync() == 0
    assert_merged(env, "remote")
    assert env.installed(".a") == env.committed(".a") == result


def test_diverged_new_file_on_both_sides(env, answers, diverge):
    config = config_text([".a", ".new"])
    both = {CONFIG: config}
    diverge(
        {".a": "1\n"},
        remote={**both, ".new": "remote\n"},
        local={**both, ".new": "local\n"},
    )
    answers["choose"] = ["machine", "apply"]
    assert env.sync() == 0
    assert env.installed(".new") == env.committed(".new") == "local\n"


def test_diverged_with_changes_that_are_not_backed_up(env, answers, diverge):
    diverge(
        {".a": LINES},
        remote={".a": LINES + "remote\n"},
        local={".a": "local\n" + LINES},
    )
    env.install({".a": "newer\nlocal\n" + LINES})
    answers["choose"] = ["apply"]
    assert env.sync() == 0
    merged = "newer\nlocal\n" + LINES + "remote\n"
    assert env.installed(".a") == env.committed(".a") == merged


def test_diverged_commit_that_was_never_installed(env, answers, diverge):
    """Edited in the repo by hand, so the installed file doesn't have the change."""
    diverge(
        {".a": LINES},
        remote={".a": LINES + "remote\n"},
        local={".a": "by hand\n" + LINES},
        installed={},
    )
    answers["choose"] = ["apply"]
    assert env.sync() == 0
    merged = "by hand\n" + LINES + "remote\n"
    assert env.installed(".a") == env.committed(".a") == merged


def test_diverged_file_that_is_not_synced(env, answers, diverge):
    """Like a file that was removed from the config. No side may be dropped silently."""
    diverge(
        {".a": "1\n", "notes": "1\n", "clean": LINES},
        remote={"notes": "remote\n", "clean": LINES + "remote\n"},
        local={"notes": "local\n", "clean": "local\n" + LINES},
        installed={},
    )
    config = config_text([".a"])
    env.install({CONFIG: config})
    env.commit({CONFIG: config})
    answers["choose"] = ["machine", "apply"]
    assert env.sync() == 0
    assert env.committed("notes") == "local\n"
    assert env.committed("clean") == "local\n" + LINES + "remote\n"


def test_diverged_file_with_a_backup_condition(env, answers, diverge):
    entries = {".a": {"backup_condition": "false"}}
    files = {CONFIG: config_text(entries)}
    diverge({".a": "1\n", **files}, remote={".a": "remote\n"}, local={".a": "local\n"})
    answers["choose"] = ["machine", "apply"]
    assert env.sync() == 0
    assert env.committed(".a") == "local\n"


def test_diverged_deletion(env, answers, diverge):
    diverge({".a": "1\n"}, remote={".a": None}, local={".a": "local\n"})
    answers["choose"] = ["machine", "apply"]
    assert env.sync() == 0
    assert_merged(env, "remote")
    assert env.installed(".a") == env.committed(".a") == "local\n"


@pytest.mark.parametrize("stop", ["decline", "quit", "commit fails"])
def test_diverged_can_be_stopped(env, answers, diverge, monkeypatch, stop):
    diverge({".a": "1\n"}, remote={".a": "remote\n"}, local={".a": "local\n"})
    if stop == "decline":
        answers["yes_no"] = [False]
    answers["choose"] = ["repo", "quit" if stop == "quit" else "apply"]
    if stop == "commit fails":
        monkeypatch.setenv("GIT_EDITOR", "false")
    before = env.git("rev-parse", "HEAD")
    assert env.sync() == 1
    assert env.git("rev-parse", "HEAD") == before
    assert env.git("status", "--porcelain") == ""
    assert not (env.root / ".git" / "MERGE_HEAD").exists()
    assert env.installed(".a") == env.committed(".a") == "local\n"


def test_diverged_backup_repo(env, answers, diverge):
    """Without a separate dotfiles repo, the rest of the backup is merged too."""
    subprocess.run(["rm", "-rf", str(env.dots / ".git")], check=True)
    env.root = env.dots.parent
    env.init()
    write(env.root, {"packages/brew.txt": "1\n"})
    diverge(
        {".a": LINES},
        remote={".a": LINES + "remote\n", "../packages/brew.txt": "remote\n"},
        local={".a": "local\n" + LINES, "../packages/brew.txt": "local\n"},
        installed={".a": "local\n" + LINES},
    )
    answers["choose"] = ["machine", "apply"]
    assert env.sync() == 0
    assert_merged(env, "remote")
    assert env.committed("dotfiles/.a") == "local\n" + LINES + "remote\n"
    assert env.committed("packages/brew.txt") == "local\n"


def assert_dry_run_changes_nothing(env):
    def state():
        head = env.git("rev-parse", "HEAD"), env.git("status", "--porcelain")
        return head, env.git("rev-parse", SYNCED_REF), env.installed(".a")

    before = state()
    assert env.sync(dry_run=True) == 0
    assert state() == before


def test_dry_run_shows_new_commits_from_the_remote(env, answers, diverge, capsys):
    diverge({".a": "1\n"}, remote={".a": "remote\n"}, local={".dir/b": "local\n"})
    env.git("reset", "-q", "--hard", "HEAD~1")
    # Only known after fetching
    env.git("update-ref", "refs/remotes/origin/main", "HEAD")
    assert_dry_run_changes_nothing(env)
    output = capsys.readouterr().out
    assert ".a" in output.split("only fetching")[1]


def test_dry_run_shows_diverged_commits(env, answers, diverge, capsys):
    diverge(
        {".a": "1\n", "notes": "1\n"},
        remote={".a": "remote\n", "notes": "remote\n"},
        local={".a": "local\n", "notes": "local\n"},
        installed={".a": "local\n"},
    )
    env.git("update-ref", "refs/remotes/origin/main", "HEAD~1")
    assert_dry_run_changes_nothing(env)
    output = capsys.readouterr().out
    assert "You'd be asked about: notes" in output
    assert ".a" in output.split("Conflicts:")[1]


@pytest.mark.parametrize("committed", [False, True])
@pytest.mark.parametrize(
    ("choice", "first_line", "remote_change", "local_change"),
    [
        ("repo lines", "remote\n", True, True),
        ("machine lines", "local\n", True, True),
        ("repo", "remote\n", True, False),
        ("machine", "local\n", False, True),
    ],
)
def test_conflict_choices(
    env, answers, diverge, committed, choice, first_line, remote_change, local_change
):
    """Both sides change the first line, and each also has a change that doesn't conflict."""
    middle = LINES + "middle\n" + LINES
    local = "local\n" + LINES + "middle\nlocal too\n" + LINES
    diverge(
        {".a": "first\n" + middle},
        remote={".a": "remote\n" + middle + "remote too\n"},
        local={".a": local} if committed else {".dir/b": "b\n"},
    )
    env.install({".a": local})
    answers["choose"] = [choice, "apply"]
    assert env.sync() == 0
    merged = env.committed(".a")
    assert env.installed(".a") == merged
    assert merged.startswith(first_line)
    assert ("remote too\n" in merged) is remote_change
    assert ("local too\n" in merged) is local_change
    assert "<<<<<<<" not in merged


def test_conflicting_lines_cannot_be_chosen_for_a_deletion(env, monkeypatch):
    simple(env, {".a": "1\n"})
    env.commit({".a": None})
    env.install({".a": "2\n"})
    offered = []

    def choose(message, choices, default=None):
        offered.extend(value for _, value in choices)
        return "repo"

    monkeypatch.setattr(prompts, "choose", choose)
    prompts.resolve_conflicts(DotfilesRepo(str(env.dots)), env.plan())
    assert offered == ["repo", "machine"]
