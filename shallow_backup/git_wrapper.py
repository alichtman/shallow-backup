import itertools
import os
import re
import readline  # noqa: F401 - imported to support arrow key navigation during input
import shlex
import subprocess
import sys
import tempfile
import time
import traceback
from difflib import unified_diff
from hashlib import sha256
from pathlib import Path
from shutil import which
from typing import NamedTuple

import git
from colorama import Fore
from git import GitCommandError

from .commit_message import improve_last_commit_message
from .config import ConfigKeys, get_config
from .messages import Messages
from .printing import (
    print_error_report_github_issue_and_exit,
    print_green_bold,
    print_path_yellow,
    print_red_bold,
    print_yellow,
    print_yellow_bold,
    prompt_yes_no,
)
from .schedule import SCHEDULE_VARIABLE
from .utils import safe_mkdir

# How long a scheduled backup waits for the remote before it pushes
REMOTE_TIMEOUT_SECONDS = 120

# Refs that --sync-dots keeps in the dotfiles repo
SYNCED_REF = "refs/shallow-backup/synced"
PRE_SYNC_REF = "refs/shallow-backup/pre-sync"
FAILED_MERGE_REF = "refs/shallow-backup/failed-merge"

# Also blocks secrets that trufflehog can't verify, like private keys, or any if it's offline.
# If this changes, add the checksum of the old version to OLD_HOOK_CONFIGS.
HOOK_CONFIG = """repos:
  - repo: local
    hooks:
      - id: trufflehog
        name: TruffleHog
        description: Detect secrets in your data.
        entry: bash -c 'trufflehog git file://. --since-commit HEAD --fail --fail-on-scan-errors --no-update'
        language: system
        stages: ["pre-commit", "pre-push"]
"""
# SHA-256 of the earlier versions, without whitespace around them. Users haven't changed these
# files, so they can be updated without asking.
OLD_HOOK_CONFIGS = {
    "e8e3e1e2d92c33da064f0e12f093e68710a0511e61da155eec9d6e7b52c9254d",
    "12e84eaacb2af5bfaa8a21d5d288c9709b7681ff7874ada77b9f3083c33e1e3d",
    "5f8b494bea21536f6bf5d7cbba244834a17bb2bdd8721d148901ce9b96526adc",
    "7c41ae9c34bbf8eadd42776a4ba4e6b6afd88a203bef7e4ac42c755c402ba18b",
}


###########
# FUNCTIONS
###########


def color_diff(diff):
    """Colorizes the diff output. https://chezsoi.org/lucas/blog/colored-diff-output-with-python.html"""
    for line in diff:
        if line.startswith("+"):
            yield Fore.GREEN + line + Fore.RESET
        elif line.startswith("-"):
            yield Fore.RED + line + Fore.RESET
        elif line.startswith("^"):
            yield Fore.BLUE + line + Fore.RESET
        else:
            yield line


def git_set_remote(repo, remote_url):
    """
    Sets git repo upstream URL and fast-forwards history.
    """
    print_path_yellow(Messages.SETTING_REMOTE, f"{remote_url}...")

    try:
        origin = repo.create_remote("origin", remote_url)
        origin.fetch()
    except git.CommandError:
        print_yellow_bold(Messages.UPDATING_REMOTE)
        repo.delete_remote(repo.remotes.origin)
        origin = repo.create_remote("origin", remote_url)
        origin.fetch()


def create_gitignore(dir_path, key: str):
    """
    Creates a .gitignore file that ignores all files listed in config.
    Handles backwards compatibility for the default-gitignore -> root-gitignore
    change and the introduction of the dotfiles-gitignore key in v4.0.
    """
    safe_mkdir(dir_path)
    gitignore_path = os.path.join(dir_path, ".gitignore")
    print_yellow_bold(Messages.UPDATING_GITIGNORE.format(path=gitignore_path, key=key))
    try:
        files_to_ignore = get_config()[key]
    except KeyError:
        if key == ConfigKeys.ROOT_GITIGNORE:
            files_to_ignore = get_config()[ConfigKeys.DEFAULT_GITIGNORE]
        elif key == ConfigKeys.DOTFILES_GITIGNORE:
            files_to_ignore = []
        else:
            print_error_report_github_issue_and_exit()
            # This next line will never be hit, but it is here to silence the lint about files_to_ignore possibly being unset.
            sys.exit(1)
    with open(os.path.join(dir_path, ".gitignore"), "w+") as f:
        f.writelines(f"{ignore}\n" for ignore in files_to_ignore)


def safe_git_init(dir_path) -> tuple[git.Repo, bool]:
    """
    If there is no git repo inside the dir_path, initialize one.
    Returns tuple of (git.Repo, bool new_git_repo_created)
    """
    # .git is a file in worktrees and submodules
    if not os.path.exists(os.path.join(dir_path, ".git")):
        print_yellow_bold(Messages.INITIALIZING_GIT_REPO)
        try:
            repo = git.Repo.init(dir_path)
            return repo, True
        except GitCommandError:
            print_red_bold(Messages.GIT_INIT_FAILED)
            sys.exit(1)
    else:
        print_yellow_bold(Messages.DETECTED_GIT_REPO)
        repo = git.Repo(dir_path)
        return repo, False


def handle_separate_git_dir_in_dotfiles(dotfiles_path: Path, dry_run: bool = False):
    print_yellow_bold(Messages.CHECKING_FOR_NESTED_REPO)
    # In a dry run, the dotfiles directory might not exist
    if os.path.exists(os.path.join(dotfiles_path, ".git")):
        dotfiles_repo = git.Repo(dotfiles_path)
        if dotfiles_repo.git.status("--porcelain"):
            print_green_bold(Messages.NESTED_REPO_DIRTY)
            if dry_run:
                git_add_all_commit_push(dotfiles_repo, dry_run=True)
                return
            print_green_bold(Messages.COMMIT_NESTED_REPO_FIRST)
            if prompt_yes_no(
                Messages.CONFIRM_COMMIT_NESTED_REPO,
                Fore.YELLOW,
            ):
                print_green_bold(Messages.ENTERING_NESTED_REPO)
                git_add_all_commit_push(dotfiles_repo)
                print_green_bold(Messages.LEAVING_NESTED_REPO)
        else:
            print_green_bold(Messages.NESTED_REPO_CLEAN)
    else:
        print_yellow_bold(Messages.NO_NESTED_REPO)


def git_add_all_and_print_status(repo: git.Repo):
    print_yellow(Messages.STAGING_FILES)
    repo.git.add(all=True)
    print_yellow_bold(Messages.GIT_STATUS.format(repo=repo.working_dir))
    print(repo.git.status())


def install_trufflehog_git_hook(repo: git.Repo, ask: bool = True):
    """
    Make sure trufflehog and pre-commit are installed and on the PATH. Then register a pre-commit hook for the repo.
    An older version of the hook is updated.
    :param ask: If the user changed the pre-commit config, offer to replace it. Otherwise, keep it.
    """

    def update_precommit_file():
        with open(precommit_file, "w+") as f:
            f.write(HOOK_CONFIG)

    if not which("trufflehog"):
        print_red_bold(Messages.TRUFFLEHOG_NOT_INSTALLED)
        sys.exit(0 if ask else 1)
    if not which("pre-commit"):
        print_red_bold(Messages.PRE_COMMIT_NOT_INSTALLED)
        sys.exit(0 if ask else 1)

    precommit_file = Path(repo.working_dir) / ".pre-commit-config.yaml"
    if not precommit_file.exists():
        print_yellow_bold(Messages.ADDING_PRE_COMMIT_CONFIG)
        update_precommit_file()
    else:
        # TODO: Add an update check opt out config option
        current_precommit_file_contents = precommit_file.read_text()
        checksum = sha256(current_precommit_file_contents.strip().encode()).hexdigest()
        if checksum in OLD_HOOK_CONFIGS:
            print_yellow_bold(Messages.UPDATING_PRE_COMMIT_CONFIG)
            update_precommit_file()
        elif current_precommit_file_contents != HOOK_CONFIG:
            diff = unified_diff(
                current_precommit_file_contents.splitlines(),
                HOOK_CONFIG.splitlines(),
                lineterm="",
            )

            colored_diff = "\n".join(color_diff(diff))
            if colored_diff.strip() == "":
                print_yellow_bold(Messages.PRE_COMMIT_CONFIG_WHITESPACE_CHANGE)
                update_precommit_file()
            else:
                print_yellow_bold(Messages.PRE_COMMIT_CONFIG_OUTDATED)
                print(colored_diff)

                if not ask:
                    print_yellow_bold(Messages.KEEPING_PRE_COMMIT_CONFIG)
                elif prompt_yes_no(Messages.CONFIRM_PRE_COMMIT_UPDATE, Fore.YELLOW):
                    print_yellow_bold(Messages.UPDATING_PRE_COMMIT_CONFIG)
                    update_precommit_file()

    # Safe to run every time
    subprocess.call("pre-commit install", cwd=repo.working_dir, shell=True)


def git_add_all_commit_push(repo: git.Repo | None, dry_run: bool = False):
    """
    Stages all changed files in dir_path and its children folders for commit,
    commits them and pushes to a remote if it's configured.

    :param git.repo repo: The repo. None if a dry run would have created it.
    :param dry_run: Don't change anything, including the index and the git hooks.
    """
    if dry_run:
        print_yellow_bold(Messages.DRY_RUN_COMMIT)
        return
    install_trufflehog_git_hook(repo)
    if repo.is_dirty(untracked_files=True):
        git_add_all_and_print_status(repo)
        if not prompt_yes_no(
            Messages.CONFIRM_COMMIT,
            Fore.YELLOW,
        ):
            return
        print_yellow_bold(Messages.COMMITTING)
        process = subprocess.run(
            ["git", "commit", "--verbose"], cwd=repo.working_dir, check=False
        )
        if process.returncode != 0:
            print_red_bold(Messages.COMMIT_FAILED)
            sys.exit(1)
        else:
            print_yellow_bold(Messages.COMMIT_SUCCEEDED)

        if prompt_yes_no(
            Messages.CONFIRM_PUSH_BACKUP,
            Fore.YELLOW,
        ) and "origin" in [remote.name for remote in repo.remotes]:
            print_path_yellow(
                Messages.PUSHING,
                f"{repo.remotes.origin.url}[origin/{repo.active_branch.name}]...",
            )
            repo.git.fetch()
            try:
                repo.git.push("--set-upstream", "origin", "HEAD")
            except GitCommandError as e:
                if "non-fast-forward" in str(e):
                    print_red_bold(Messages.PUSH_FAILED_REMOTE_AHEAD)
                else:
                    print_red_bold(Messages.PUSH_FAILED)
                print_red_bold(Messages.EXCEPTION + traceback.format_exc())
    else:
        print_yellow_bold(Messages.NOTHING_TO_COMMIT)


def push_urls(repo: git.Repo) -> list[str]:
    """Where a push to origin goes, without passwords. Can be different from its URL."""
    if "origin" not in [remote.name for remote in repo.remotes]:
        return []
    urls = repo.git.remote("get-url", "--push", "--all", "origin").splitlines()
    return [re.sub(r"^(https?://)[^/@]+@", r"\1***@", url) for url in urls]


def wait_for_remote(repo: git.Repo) -> None:
    """A backup that was missed starts when the computer wakes up, often before it's online."""
    deadline = time.monotonic() + REMOTE_TIMEOUT_SECONDS
    waiting = False
    while time.monotonic() < deadline:
        try:
            result = subprocess.run(
                ["git", "ls-remote", "--quiet", "origin", "HEAD"],
                cwd=repo.working_dir,
                env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=30,
                check=False,
            )
            if result.returncode == 0:
                return
        except subprocess.TimeoutExpired:
            pass
        if not waiting:
            print_yellow_bold(Messages.WAITING_FOR_REMOTE)
            waiting = True
        time.sleep(5)


def commit_and_push_without_asking(repo: git.Repo, push: bool) -> bool:
    """
    Commit all changes, and push if asked to. Used when nobody is there to answer questions.
    :return: False if something failed
    """
    install_trufflehog_git_hook(repo, ask=False)
    if repo.is_dirty(untracked_files=True):
        git_add_all_and_print_status(repo)
        print_yellow_bold(Messages.COMMITTING)
        commit = ["git", "commit", "-m", Messages.AUTO_COMMIT_MESSAGE]
        if subprocess.run(commit, cwd=repo.working_dir, check=False).returncode != 0:
            print_red_bold(Messages.AUTO_COMMIT_FAILED)
            return False
        print_yellow_bold(Messages.COMMIT_SUCCEEDED)
        improve_last_commit_message(repo)
    else:
        print_yellow_bold(Messages.NOTHING_TO_COMMIT)

    if not push:
        return True
    urls = push_urls(repo)
    if not urls:
        print_red_bold(Messages.AUTO_PUSH_NO_REMOTE)
        return False
    if os.environ.get(SCHEDULE_VARIABLE):
        wait_for_remote(repo)
    # Even if there's no new commit, because an earlier push could have failed
    print_path_yellow(Messages.PUSHING, ", ".join(urls))
    result = subprocess.run(
        ["git", "push", "--quiet", "--set-upstream", "origin", "HEAD"],
        cwd=repo.working_dir,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        stdin=subprocess.DEVNULL,
        check=False,
    )
    if result.returncode != 0:
        print_red_bold(Messages.PUSH_FAILED)
        return False
    return True


class SyncError(Exception):
    """The sync can't continue. Nothing has been changed when this is raised."""


class File(NamedTuple):
    """A version of a file, as git stores it."""

    mode: str
    oid: str


Tree = dict[str, File]


class DotfilesRepo:
    """The git repo that tracks the dotfiles directory. It's either the dotfiles directory
    itself or, without a separate dotfiles repo, the whole backup directory."""

    def __init__(self, dotfiles_path: str):
        dotfiles = Path(dotfiles_path)
        if (dotfiles / ".git").exists():
            self.root, self.prefix = dotfiles, ""
        elif (dotfiles.parent / ".git").exists():
            self.root, self.prefix = dotfiles.parent, dotfiles.name + "/"
        else:
            raise SyncError(Messages.SYNC_NOT_A_GIT_REPO.format(path=dotfiles_path))
        if self.run("rev-parse", "--verify", "-q", "HEAD", ok=(0, 1)) == b"":
            raise SyncError(Messages.SYNC_NO_COMMITS.format(repo=self.root))

    def process(self, *args: str, stdin: bytes = b"", index: str | None = None):
        env = dict(os.environ)
        if index:
            env["GIT_INDEX_FILE"] = index
        return subprocess.run(
            ["git", *args],
            cwd=self.root,
            input=stdin,
            capture_output=True,
            env=env,
            check=False,
        )

    def run(self, *args: str, ok: tuple[int, ...] = (0,), **kwargs) -> bytes:
        result = self.process(*args, **kwargs)
        if result.returncode not in ok:
            error = result.stderr.decode(errors="replace").strip()
            raise SyncError(
                Messages.SYNC_GIT_FAILED.format(
                    command=shlex.join(args[:3]), error=error
                )
            )
        return result.stdout

    def text(self, *args: str, **kwargs) -> str:
        return self.run(*args, **kwargs).decode().strip()

    # Reading

    def full_tree(self, treeish: str) -> Tree:
        tree = {}
        for line in self.run("ls-tree", "-r", "-z", treeish).split(b"\0"):
            if line:
                info, path = line.split(b"\t", 1)
                mode, _, oid = info.decode().split()
                tree[os.fsdecode(path)] = File(mode, oid)
        return tree

    def dotfiles_tree(self, treeish: str) -> Tree:
        return {
            path[len(self.prefix) :]: file
            for path, file in self.full_tree(treeish).items()
            if path.startswith(self.prefix)
        }

    def synced_tree(self) -> Tree:
        if not self.text("rev-parse", "--verify", "-q", SYNCED_REF, ok=(0, 1)):
            return {}
        return self.full_tree(SYNCED_REF)

    def read(self, file: File) -> bytes:
        return self.run("cat-file", "blob", file.oid)

    def history(self, commits: list[str]) -> dict[str, list[File]]:
        """Every version of every dotfile in the history of the commits, newest first."""
        versions: dict[str, list[File]] = {}
        log = self.run(
            "-c",
            "log.showRoot=true",
            "log",
            "-m",
            "--raw",
            "--no-abbrev",
            "--no-renames",
            "-z",
            "--format=",
            *commits,
        )
        fields = log.split(b"\0")
        for info, path in itertools.pairwise(fields):
            info = info.strip()
            if not info.startswith(b":") or len(info.split()) != 5:
                continue
            name = os.fsdecode(path)
            _, mode, _, oid, _ = info.decode().split()
            if not name.startswith(self.prefix) or mode not in ("100644", "100755"):
                continue
            seen = versions.setdefault(name[len(self.prefix) :], [])
            if File(mode, oid) not in seen:
                seen.append(File(mode, oid))
        return versions

    def ignored(self, paths: list[str], extra_patterns: list[str]) -> set[str]:
        """Which paths are ignored by the repo's .gitignore, or by extra_patterns, which
        are relative to the dotfiles directory."""
        # Without the ./, git reads the `:` in `:etc/zshenv` as pathspec magic.
        prefix = "./" + self.prefix
        stdin = b"\0".join(os.fsencode(prefix + path) for path in paths)
        if not stdin:
            return set()
        patterns = []
        for pattern in extra_patterns:
            negate = "!" if pattern.startswith("!") else ""
            body = pattern[len(negate) :]
            # Patterns with a slash are anchored to the directory of the ignore file.
            if "/" in body.rstrip("/"):
                body = "/" + self.prefix + body.lstrip("/")
            patterns.append(negate + body + "\n")
        check = ["check-ignore", "--no-index", "-z", "--stdin"]
        with tempfile.NamedTemporaryFile("w", suffix=".gitignore") as excludes:
            excludes.writelines(patterns)
            excludes.flush()
            matches = self.run(*check, stdin=stdin, ok=(0, 1)) + self.run(
                "-c",
                f"core.excludesFile={excludes.name}",
                *check,
                stdin=stdin,
                ok=(0, 1),
            )
        return {
            os.fsdecode(path)[len(prefix) :] for path in matches.split(b"\0") if path
        }

    # Writing. None of these touch the working tree, the index or any branch.

    def store(self, contents: bytes) -> str:
        return self.text("hash-object", "-w", "--stdin", stdin=contents)

    def hash_files(self, paths: list[str], store: bool) -> list[str]:
        """The object IDs of files. Their contents are only saved in the repo if store is
        True."""
        stdin = b"\n".join(os.fsencode(path) for path in paths)
        if not stdin:
            return []
        write = ["-w"] if store else []
        return self.text(
            "hash-object", *write, "--no-filters", "--stdin-paths", stdin=stdin
        ).split("\n")

    def write_tree(self, tree: Tree) -> str:
        lines = [
            f"{file.mode} {file.oid}\t".encode() + os.fsencode(path) + b"\0"
            for path, file in sorted(tree.items())
        ]
        with tempfile.TemporaryDirectory() as tmp:
            index = os.path.join(tmp, "index")
            self.run(
                "update-index", "-z", "--index-info", stdin=b"".join(lines), index=index
            )
            return self.text("write-tree", index=index)

    def save_ref(self, ref: str, tree_oid: str, message: str) -> None:
        identity = ["-c", "user.name=shallow-backup", "-c", "user.email=<>"]
        commit = self.text(*identity, "commit-tree", tree_oid, "-m", message)
        self.run("update-ref", ref, commit)

    def tree_with_dotfiles(
        self, managed: set[str], merged: Tree, treeish: str = "HEAD"
    ) -> str:
        """The tree with the managed dotfiles replaced by the merged ones."""
        tree = {
            path: file
            for path, file in self.full_tree(treeish).items()
            if not (
                path.startswith(self.prefix) and path[len(self.prefix) :] in managed
            )
        }
        tree.update({self.prefix + path: file for path, file in merged.items()})
        return self.write_checked_tree(tree)

    def write_checked_tree(self, tree: Tree) -> str:
        """Write a merged tree, unless a path is a file on one side and a directory on the
        other."""
        for path in tree:
            for parent in Path(path).parents:
                if str(parent) in tree:
                    raise SyncError(
                        Messages.SYNC_FILE_AND_DIRECTORY.format(path=parent)
                    )
        return self.write_tree(tree)
