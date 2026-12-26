"""
Three-way sync between the dotfiles installed on this machine and the dotfiles repo.

`--backup-dots` copies this machine's files over the repo, so on a machine that is
behind, every newer change in the repo looks like it was deliberately reverted. To tell
"I changed this" apart from "I never got that change", we need the version of each file
that this machine and the repo last had in common.

That record is a commit at SYNCED_REF in the dotfiles repo. Its tree holds the last
synced version of every file. It is per file, not per commit, because an install can
partly fail (/etc/zshenv needs sudo, for example). Refs outside refs/heads and refs/tags
aren't pushed by default, so the record stays local to the machine.

Paths are "repo paths" throughout: relative to the dotfiles directory, with absolute
paths stored as `:etc/zshenv`, the same as in the backup.
"""

from __future__ import annotations

import itertools
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

import git
import inquirer
from colorama import Fore, Style

from . import ai
from .config import (
    ConfigKeys,
    add_config_value,
    get_config,
    get_config_path,
    write_config,
)
from .git_wrapper import install_trufflehog_git_hook
from .messages import Messages
from .printing import (
    print_blue_bold,
    print_green_bold,
    print_red_bold,
    print_section_header,
    print_yellow_bold,
    prompt_yes_no,
)
from .utils import evaluate_condition, strip_home

SYNCED_REF = "refs/shallow-backup/synced"
PRE_SYNC_REF = "refs/shallow-backup/pre-sync"
FAILED_MERGE_REF = "refs/shallow-backup/failed-merge"

# Same directories that copy_dir_if_valid() refuses to back up.
NEVER_SYNCED_DIRS = {".Trash", ".npm", ".cache", ".rvm"}
# How many old versions of a file to compare when guessing where a machine left off.
MAX_VERSIONS_TO_COMPARE = 200
MAX_PATHS_SHOWN = 4

# What happened to a file since the last sync.
SAME = "same"
FROM_REPO = "from repo"
FROM_MACHINE = "from machine"
NEW = "new on machine"
MERGED = "merged"
CONFLICT = "conflict"


class SyncError(Exception):
    """The sync can't continue. Nothing has been changed when this is raised."""


class File(NamedTuple):
    """A version of a file, as git stores it."""

    mode: str
    oid: str


Tree = dict[str, File]


@dataclass
class Item:
    """One file, and the result of merging it."""

    path: str
    base: File | None
    repo: File | None
    machine: File | None
    merged: File | None
    kind: str
    # For conflicts in text files: the contents with conflict markers.
    conflict_text: bytes | None = None
    # Set by the AI review: replaces the result above until the user discards it.
    ai_merged: File | None = None
    before_ai: File | None = None
    ai_reason: str = ""

    @property
    def resolved_by_ai(self) -> bool:
        return self.kind == CONFLICT and self.ai_merged is not None


@dataclass
class Plan:
    items: list[Item]
    # The files on this machine right now. Unlike Item.machine, this isn't affected by
    # backup conditions.
    installed: Tree
    no_install: set[str] = field(default_factory=set)
    # Files that this sync doesn't look at, so their changes aren't merged.
    left_alone: set[str] = field(default_factory=set)
    # The merged shallow-backup config.
    config: dict = field(default_factory=dict)
    guessed: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def of_kind(self, *kinds: str) -> list[Item]:
        return [item for item in self.items if item.kind in kinds]

    def merged_tree(self) -> Tree:
        return {item.path: item.merged for item in self.items if item.merged}

    def use_ai_changes(self) -> None:
        for item in self.items:
            if item.ai_merged:
                item.merged, item.before_ai = item.ai_merged, item.merged

    def discard_ai_changes(self) -> None:
        for item in self.items:
            if item.ai_merged:
                item.merged, item.ai_merged = item.before_ai, None

    def to_install(self) -> list[Item]:
        return [
            item
            for item in self.items
            if item.merged
            and item.path not in self.no_install
            and self.installed.get(item.path) != item.merged
        ]

    def to_delete(self) -> list[Item]:
        """Files on this machine that the repo deleted."""
        return [
            item
            for item in self.items
            if item.kind != NEW
            and item.merged is None
            and item.path not in self.no_install
            and item.path in self.installed
        ]


def is_under(path: str, parent: str) -> bool:
    return path == parent or path.startswith(parent + "/")


def to_repo_path(config_path: str) -> str:
    """`/etc/zshenv` -> `:etc/zshenv`. Paths relative to $HOME stay as they are."""
    config_path = config_path.rstrip("/")
    return ":" + config_path[1:] if config_path.startswith("/") else config_path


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

    def history(self) -> dict[str, list[File]]:
        """Every version of every dotfile in the history of HEAD, newest first."""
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
            "HEAD",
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

    def tree_with_dotfiles(self, managed: set[str], merged: Tree) -> str:
        """HEAD's tree with the managed dotfiles replaced by the merged ones."""
        tree = {
            path: file
            for path, file in self.full_tree("HEAD").items()
            if not (
                path.startswith(self.prefix) and path[len(self.prefix) :] in managed
            )
        }
        tree.update({self.prefix + path: file for path, file in merged.items()})
        for path in tree:
            for parent in Path(path).parents:
                if str(parent) in tree:
                    raise SyncError(
                        Messages.SYNC_FILE_AND_DIRECTORY.format(path=parent)
                    )
        return self.write_tree(tree)


@dataclass
class Machine:
    """What's installed on this machine for a set of config entries."""

    files: Tree
    # Paths that exist but can't be read, or that we don't know how to sync, with the
    # reason. They must never be mistaken for deleted files.
    blocked: dict[str, str]


def installed_path(repo_path: str, home: str) -> str:
    if repo_path.startswith(":"):
        return "/" + repo_path[1:]
    return os.path.join(home, repo_path)


def read_machine(
    repo: DotfilesRepo,
    entries: list[str],
    home: str,
    tracked: set[str],
    ignore_patterns: list[str],
    only_tracked: bool = False,
) -> Machine:
    """
    Read the installed dotfiles and store their contents in the repo's object database.
    :param only_tracked: Leave out files that aren't tracked, and don't store anything.
    """
    found: dict[str, str] = {}
    blocked: dict[str, str] = {}
    seen_dirs: set[str] = set()

    def visit(path: str):
        full_path = installed_path(path, home)
        try:
            info = os.stat(full_path)
            if stat.S_ISREG(info.st_mode):
                if "\n" in path:
                    blocked[path] = Messages.SYNC_SKIPPED_NEWLINE
                elif not os.access(full_path, os.R_OK):
                    blocked[path] = Messages.SYNC_SKIPPED_NO_PERMISSION
                else:
                    executable = info.st_mode & stat.S_IXUSR
                    found[path] = "100755" if executable else "100644"
            elif stat.S_ISDIR(info.st_mode):
                # Follows symlinks like --backup-dots does, so watch out for loops.
                real_path = os.path.realpath(full_path)
                if real_path in seen_dirs:
                    return
                seen_dirs.add(real_path)
                names = sorted(os.listdir(full_path))
                if ".git" in names:
                    if not any(is_under(file, path) for file in tracked):
                        blocked[path] = Messages.SYNC_SKIPPED_GIT_REPO
                        return
                    names.remove(".git")
                for name in names:
                    visit(f"{path}/{name}")
        except FileNotFoundError:
            if os.path.islink(full_path):
                blocked[path] = Messages.SYNC_SKIPPED_BROKEN_SYMLINK
        except NotADirectoryError:
            pass
        except OSError as err:
            blocked[path] = err.strerror or str(err)

    for entry in entries:
        visit(entry)

    # Files that are already tracked stay tracked even if they match an ignore pattern.
    untracked = [path for path in [*found, *blocked] if path not in tracked]
    for path in repo.ignored(untracked, ignore_patterns):
        found.pop(path, None)
        blocked.pop(path, None)

    paths = [path for path in found if path in tracked or not only_tracked]
    oids = repo.hash_files(
        [installed_path(path, home) for path in paths], store=not only_tracked
    )
    files = {path: File(found[path], oid) for path, oid in zip(paths, oids)}
    return Machine(files, blocked)


def guess_base(repo: DotfilesRepo, machine: File, versions: list[File]) -> File | None:
    """Without a record of the last sync, the version in the repo's history that is the
    closest to the installed file is most likely the one it was installed from."""
    for version in versions:
        if version.oid == machine.oid:
            return version

    def lines(file: File) -> Counter:
        return Counter(repo.read(file).splitlines())

    installed = lines(machine)
    closest, fewest_changes = None, None
    for version in versions[:MAX_VERSIONS_TO_COMPARE]:
        old = lines(version)
        changes = sum(((installed - old) + (old - installed)).values())
        # On a tie, take the oldest. If the guess is too new, this machine's version would
        # silently replace the repo's. If it's too old, it's only a conflict to resolve.
        if fewest_changes is None or changes <= fewest_changes:
            closest, fewest_changes = version, changes
    return closest


def merge_text(
    repo: DotfilesRepo, base: File | None, ours: File, theirs: File
) -> tuple[bytes | None, bool]:
    """Returns (merged contents, whether it merged cleanly). Contents are None for binaries."""
    contents = [repo.read(ours), repo.read(base) if base else b"", repo.read(theirs)]
    if any(b"\0" in content for content in contents):
        return None, False
    with tempfile.TemporaryDirectory() as tmp:
        names = []
        for name, content in zip(("ours", "base", "theirs"), contents):
            names.append(os.path.join(tmp, name))
            Path(names[-1]).write_bytes(content)
        labels = ["-L", "repo", "-L", "last sync", "-L", "this machine"]
        result = repo.process("merge-file", "-p", *labels, *names)
    if result.returncode > 127:
        return None, False
    return result.stdout, result.returncode == 0


def merge_file(
    repo: DotfilesRepo,
    path: str,
    base: File | None,
    ours: File | None,
    theirs: File | None,
) -> Item:
    """Merge one file. `ours` is the repo's version, `theirs` is this machine's."""

    def item(merged, kind, conflict_text=None):
        return Item(path, base, ours, theirs, merged, kind, conflict_text)

    if ours == theirs:
        return item(ours, SAME)
    if theirs == base:
        return item(ours, FROM_REPO)
    if ours == base:
        return item(theirs, FROM_MACHINE if base else NEW)
    if ours is None or theirs is None:
        return item(ours, CONFLICT)

    mode = theirs.mode if base and ours.mode == base.mode else ours.mode
    if base and theirs.oid in (base.oid, ours.oid):
        return item(File(mode, ours.oid), MERGED)
    if base and ours.oid == base.oid:
        return item(File(mode, theirs.oid), MERGED)
    contents, clean = merge_text(repo, base, ours, theirs)
    if clean:
        return item(File(mode, repo.store(contents)), MERGED)
    return item(ours, CONFLICT, contents)


def printable(text: str) -> str:
    """Show control characters, so that they can't hide a part of the text."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in text)


def parse_config(contents: bytes) -> dict:
    try:
        config = json.loads(contents)
    except ValueError:
        return {}
    return config if isinstance(config, dict) else {}


def make_plan(
    repo: DotfilesRepo,
    home: str,
    config: dict,
    config_path: str,
    may_run: Callable[[str, str], bool] = lambda entry, command: False,
) -> Plan:
    """
    Work out what a sync would do, without changing the repo's files or this machine's.
    :param config: This machine's shallow-backup config.
    :param config_path: Repo path of the shallow-backup config.
    :param may_run: Whether to run the command of a condition that isn't in this machine's
                    config yet. Called with the config entry and the command.
    """
    head = repo.dotfiles_tree("HEAD")
    synced = repo.synced_tree()
    history: dict[str, list[File]] = {}

    def find_base(path: str, machine: File | None) -> tuple[File | None, bool]:
        """Returns (last synced version, whether it's a guess)"""
        if path in synced:
            return synced[path], False
        # A file that isn't here and has no record was never installed.
        if machine is None or machine == head.get(path):
            return head.get(path) if machine else None, False
        if not history:
            history.update(repo.history())
        base = guess_base(repo, machine, history.get(path, []))
        return base, base is not None

    # The config decides which files to sync, and it's a synced file itself. An outdated
    # config on this machine must not hide files that were added to the repo's config, so
    # use the entries of both, and the options of the merged config.
    repo_config, merged_config = {}, config
    if config_path in head:
        repo_config = parse_config(repo.read(head[config_path]))
        here = read_machine(repo, [config_path], home, set(head), []).files
        if config_path in here:
            base, _ = find_base(config_path, here[config_path])
            result = merge_file(
                repo, config_path, base, head[config_path], here[config_path]
            )
            if result.kind != CONFLICT and result.merged:
                merged_config = parse_config(repo.read(result.merged)) or config
        else:
            merged_config = repo_config

    configs = [merged_config, config, repo_config]
    options: dict[str, dict] = {}
    for cfg in configs:
        for entry, entry_options in cfg.get(ConfigKeys.DOTFILES, {}).items():
            options.setdefault(entry, entry_options or {})
    ignore_patterns = [
        p for cfg in configs for p in cfg.get(ConfigKeys.DOTFILES_GITIGNORE, [])
    ]

    # Conditions are shell commands. The ones in this machine's config run anyway, but the
    # repo's config may have new ones from someone else, that the user hasn't seen.
    allowed = {
        entry_options.get(key): True
        for entry_options in config.get(ConfigKeys.DOTFILES, {}).values()
        for key in (ConfigKeys.BACKUP_CONDITION, ConfigKeys.REINSTALL_CONDITION)
        if entry_options
    }

    no_backup, no_install, unchecked = [], [], {}
    entries = []
    for entry, entry_options in options.items():
        path = to_repo_path(entry)
        if os.path.basename(path) in NEVER_SYNCED_DIRS:
            continue
        entries.append(path)
        for key, action, skipped in (
            (ConfigKeys.BACKUP_CONDITION, "backup", no_backup),
            (ConfigKeys.REINSTALL_CONDITION, "reinstall", no_install),
        ):
            command = entry_options.get(key, "")
            if command and command not in allowed:
                allowed[command] = may_run(entry, command)
            if command and not allowed[command]:
                unchecked[path] = command
                break
            if not evaluate_condition(command, action, entry):
                skipped.append(path)

    def matches(path: str, parents) -> bool:
        return any(is_under(path, parent) for parent in parents)

    tracked = set(head) | set(synced)
    machine = read_machine(repo, entries, home, tracked, ignore_patterns)
    plan = Plan(items=[], installed=machine.files, config=merged_config)
    for path, reason in sorted(machine.blocked.items()):
        plan.warnings.append(Messages.SYNC_SKIPPED.format(path=path, reason=reason))

    for path, command in unchecked.items():
        plan.warnings.append(
            Messages.SYNC_NOT_CHECKED.format(path=path, command=printable(command))
        )

    for path in sorted(tracked | set(machine.files)):
        if not matches(path, entries):
            continue
        ours, here = head.get(path), machine.files.get(path)
        special = [f for f in (ours, synced.get(path)) if f and f.mode[:3] != "100"]
        if special or matches(path, machine.blocked) or matches(path, unchecked):
            # Symlinks, submodules, unreadable files, and files with a condition that we
            # didn't run: leave both sides alone.
            plan.no_install.add(path)
            plan.left_alone.add(path)
            if ours:
                plan.items.append(Item(path, None, ours, None, ours, SAME))
            continue
        if matches(path, no_install):
            plan.no_install.add(path)
        base, guessed = find_base(path, here)
        if guessed:
            plan.guessed.append(path)
        # Never take changes from this machine if it shouldn't be backed up.
        theirs = base if matches(path, no_backup) else here
        item = merge_file(repo, path, base, ours, theirs)
        if item.repo or item.machine or path in plan.installed and base:
            plan.items.append(item)

    # Other commands regenerate .gitignore from the config.
    if ".gitignore" in head:
        in_config = set(merged_config.get(ConfigKeys.DOTFILES_GITIGNORE, []))
        lines = repo.read(head[".gitignore"]).decode(errors="replace").splitlines()
        lost = [
            line
            for line in lines
            if line.strip() and not line.startswith("#") and line not in in_config
        ]
        if lost:
            plan.warnings.append(Messages.SYNC_GITIGNORE_RULES_LOST + ", ".join(lost))
    return plan


def record_sync(repo: DotfilesRepo, tree: Tree) -> None:
    repo.save_ref(SYNCED_REF, repo.write_tree(tree), "Last synced dotfiles")


def config_repo_path() -> str:
    return to_repo_path(strip_home(get_config_path()))


def last_synced_config(dotfiles_path: str) -> dict:
    """The config in the repo when this machine last used it, or {} if there's no record."""
    try:
        repo = DotfilesRepo(dotfiles_path)
        file = repo.synced_tree().get(config_repo_path())
        return json.loads(repo.read(file)) if file else {}
    except (SyncError, OSError, json.JSONDecodeError):
        return {}


def record_repo_config(dotfiles_path: str) -> None:
    """
    Remember the repo's config as the last synced one. Call this after merging it into this
    machine's, which is still different. If it has changes that aren't committed, there's no
    version to remember. An older one would be wrong, so remove it.
    """
    path = config_repo_path()
    try:
        repo = DotfilesRepo(dotfiles_path)
        synced = repo.synced_tree()
        synced.pop(path, None)
        committed = repo.dotfiles_tree("HEAD").get(path)
        [oid] = repo.hash_files([os.path.join(dotfiles_path, path)], store=False)
        if committed and committed.oid == oid:
            synced[path] = committed
        record_sync(repo, synced)
    except (SyncError, OSError) as err:
        print_yellow_bold(Messages.SYNC_NOT_RECORDED.format(error=err))


def record_matching_files(
    dotfiles_path: str, home: str = os.path.expanduser("~")
) -> None:
    """
    Remember every installed file that is identical to the repo's. Call this after a backup
    or reinstall, so that the next --sync-dots knows where this machine left off. Files that
    differ keep their previous record.
    """
    try:
        repo = DotfilesRepo(dotfiles_path)
        head = repo.dotfiles_tree("HEAD")
        entries = [to_repo_path(entry) for entry in get_config()[ConfigKeys.DOTFILES]]
        # Files that differ from the repo's aren't recorded, and may be private, like .ssh.
        # So don't save their contents in the repo.
        here = read_machine(repo, entries, home, set(head), [], only_tracked=True).files
        synced = repo.synced_tree()
        synced.update({p: f for p, f in here.items() if head.get(p) == f})
        record_sync(repo, synced)
    except (SyncError, OSError) as err:
        print_yellow_bold(Messages.SYNC_NOT_RECORDED.format(error=err))


# User interface


def describe(item: Item, before: File | None, after: File | None) -> str:
    verb = "delete" if after is None else "add" if before is None else "update"
    return f"{verb:<7}{item.path}"


def print_plan(plan: Plan) -> None:
    def section(title: str, color: str, lines: list[str]):
        if lines:
            print(f"\n{color}{Style.BRIGHT}{title}{Style.RESET_ALL}")
            for line in lines:
                print(f"  {line}")

    section(
        Messages.SYNC_FROM_REPO,
        Fore.BLUE,
        [
            describe(i, plan.installed.get(i.path), i.merged)
            for i in plan.to_install() + plan.to_delete()
            if i.kind in (SAME, FROM_REPO)
        ],
    )
    section(
        Messages.SYNC_FROM_MACHINE,
        Fore.GREEN,
        [describe(i, i.repo, i.merged) for i in plan.of_kind(FROM_MACHINE)],
    )
    section(
        Messages.SYNC_MERGED,
        Fore.GREEN,
        [i.path for i in plan.of_kind(MERGED)],
    )
    section(
        Messages.SYNC_NEW,
        Fore.YELLOW,
        [i.path for i in plan.of_kind(NEW)],
    )
    section(Messages.SYNC_CONFLICTS, Fore.RED, [i.path for i in plan.of_kind(CONFLICT)])
    section(Messages.SYNC_WARNINGS, Fore.YELLOW, plan.warnings)
    if plan.guessed:
        print_yellow_bold(
            Messages.SYNC_GUESSED_LAST_SYNC.format(count=len(plan.guessed))
        )


def ask_to_run(entry: str, command: str) -> bool:
    print_yellow_bold(Messages.SYNC_NEW_COMMAND.format(entry=entry))
    print(f"  {printable(command)}")
    print(Messages.SYNC_NEW_COMMAND_DETAILS)
    return prompt_yes_no(Messages.SYNC_CONFIRM_RUN_COMMAND, Fore.YELLOW, invert=True)


def choose(message: str, choices: list[tuple[str, str]]) -> str:
    question = inquirer.List("choice", message=message, choices=choices)
    answers = inquirer.prompt([question])
    if not answers:
        raise SyncError(Messages.SYNC_CANCELLED)
    return answers["choice"]


def choose_new_files(plan: Plan) -> None:
    new = plan.of_kind(NEW)
    if not new:
        return
    question = inquirer.Checkbox(
        "files",
        message=Messages.SYNC_CHOOSE_NEW_FILES,
        choices=[item.path for item in new],
    )
    answers = inquirer.prompt([question])
    if not answers:
        raise SyncError(Messages.SYNC_CANCELLED)
    for item in new:
        if item.path not in answers["files"]:
            item.merged = None


def has_conflict_markers(contents: bytes) -> bool:
    return any(
        line.startswith((b"<<<<<<< ", b">>>>>>> ")) for line in contents.splitlines()
    )


def edit_conflict(repo: DotfilesRepo, item: Item) -> File | None:
    """Resolve a conflict in $EDITOR. Returns None if there are still conflict markers."""
    editor = shlex.split(os.environ.get("EDITOR", "vim"))
    with tempfile.TemporaryDirectory(prefix="shallow-backup-") as tmp:
        # Keep the file name, so that the editor recognizes the file type.
        file = Path(tmp) / os.path.basename(item.path)
        file.write_bytes(item.conflict_text)
        if subprocess.run([*editor, str(file)], check=False).returncode != 0:
            return None
        contents = file.read_bytes()
    if has_conflict_markers(contents):
        return None
    return File(item.repo.mode, repo.store(contents))


def resolve_conflicts(repo: DotfilesRepo, plan: Plan) -> None:
    for item in plan.of_kind(CONFLICT):
        if item.resolved_by_ai:
            continue
        choices = [
            (
                Messages.SYNC_USE_REPO_VERSION.format(
                    note="" if item.repo else " (delete it)"
                ),
                "repo",
            ),
            (
                Messages.SYNC_USE_MACHINE_VERSION.format(
                    note="" if item.machine else " (delete it)"
                ),
                "machine",
            ),
        ]
        if item.conflict_text is not None:
            choices.append((Messages.SYNC_EDIT_CONFLICTS, "edit"))
        while True:
            choice = choose(Messages.SYNC_CONFLICT_IN.format(path=item.path), choices)
            if choice != "edit":
                item.merged = item.repo if choice == "repo" else item.machine
                break
            resolved = edit_conflict(repo, item)
            if resolved:
                item.merged = resolved
                break
            print_red_bold(Messages.SYNC_STILL_HAS_CONFLICTS.format(path=item.path))


def choose_ai_tool() -> str | bool:
    """Ask which AI tool to use for this sync and all later ones. False means none."""
    print(Messages.AI_INTRODUCTION.format(config_key=ConfigKeys.AI_TOOL))
    choices: list[tuple[str, str | bool]] = [
        (
            tool.name
            if shutil.which(tool.command[0])
            else Messages.AI_TOOL_NOT_INSTALLED.format(tool=tool.name),
            key,
        )
        for key, tool in ai.TOOLS.items()
    ]
    choices.append((Messages.AI_NO_TOOL, False))
    return choose(Messages.AI_CHOOSE_TOOL, choices)


def save_ai_tool(repo: DotfilesRepo, plan: Plan, config_path: str, value) -> bool:
    """Add the choice to the merged config, so that it's committed and installed with the
    rest. Returns False if the config isn't one of the synced files."""
    for item in plan.items:
        if item.path == config_path and item.merged:
            text = repo.read(item.merged).decode()
            if parse_config(text.encode()).get(ConfigKeys.AI_TOOL) is None:
                text = add_config_value(text, ConfigKeys.AI_TOOL, value)
                item.merged = File(item.merged.mode, repo.store(text.encode()))
            return True
    return False


def files_for_ai(
    repo: DotfilesRepo, plan: Plan
) -> tuple[list[ai.ReviewFile], list[tuple[str, str]]]:
    """Returns the files that need judgment, and the ones that do but can't be reviewed,
    with the reason. Files that only changed on one side don't need a review."""
    files, left_out = [], []
    for item in plan.items:
        if item.kind == CONFLICT:
            why = Messages.AI_WHY_CONFLICT
        elif item.kind == MERGED:
            why = Messages.AI_WHY_MERGED
        elif item.kind == FROM_MACHINE and item.merged and item.path in plan.guessed:
            why = Messages.AI_WHY_GUESSED
        else:
            continue
        if ai.is_private(item.path):
            left_out.append((item.path, Messages.AI_LEFT_OUT_PRIVATE))
            continue
        if item.kind == CONFLICT and item.conflict_text is None:
            deleted = item.repo is None or item.machine is None
            reason = (
                Messages.AI_LEFT_OUT_DELETED if deleted else Messages.AI_LEFT_OUT_BINARY
            )
            left_out.append((item.path, reason))
            continue
        versions = {
            name: repo.read(file)
            for name, file in (
                ("last-sync", item.base),
                ("repo", item.repo),
                ("this-machine", item.machine),
            )
            if file
        }
        contents = item.conflict_text
        if contents is None:
            contents = repo.read(item.merged)
        if any(b"\0" in version for version in [contents, *versions.values()]):
            left_out.append((item.path, Messages.AI_LEFT_OUT_BINARY))
            continue
        # The ./ stops git from reading `:etc/zshenv` as pathspec magic.
        path = f"./{repo.prefix}{item.path}"
        log = ("log", "-8", "--date=short", "--format=%h %ad %s", "--", path)
        history = repo.text(*log).splitlines()
        files.append(ai.ReviewFile(item.path, why, contents, versions, history))
    return files, left_out


def review_with_ai(repo: DotfilesRepo, plan: Plan, key: str) -> None:
    """Let the AI tool improve the merge. If anything goes wrong, the sync goes on without
    it, so this doesn't raise errors."""
    tool = ai.TOOLS[key]
    files, left_out = files_for_ai(repo, plan)
    if not files:
        return
    if not shutil.which(tool.command[0]):
        print_yellow_bold(Messages.AI_CONTINUING_NOT_INSTALLED.format(tool=tool.name))
        return
    directory = ai.review_dir()
    try:
        ai.write_review(directory, files)
        secrets = ai.find_secrets(directory, files)
        if secrets is None:
            print_yellow_bold(Messages.AI_SCAN_FAILED)
            return
        if secrets:
            if ai.BRIEF_NAME in secrets:
                secrets.remove(ai.BRIEF_NAME)
                print_yellow_bold(
                    Messages.AI_COMMIT_MESSAGES_NOT_SENT.format(tool=tool.name)
                )
                for file in files:
                    file.history = []
            left_out += [
                (path, Messages.AI_LEFT_OUT_BY_SCAN) for path in sorted(secrets)
            ]
            files = [file for file in files if file.path not in secrets]
            ai.write_review(directory, files)
        changes = sum(item.kind != SAME for item in plan.items)
        if files:
            print_blue_bold(
                Messages.AI_CAN_REVIEW.format(
                    tool=tool.name, count=len(files), total=changes
                )
            )
            for file in files:
                print(f"  {file.path}\n    {file.why}")
        if left_out:
            print_yellow_bold(Messages.AI_NOT_SENT)
            for path, reason in left_out:
                print(f"  {path}\n    {reason}")
        if not files:
            return
        print_unreviewed(plan, {file.path for file in files} | dict(left_out).keys())
        print_request(tool.name, plan, files)
        if not prompt_yes_no(
            Messages.AI_CONFIRM_START.format(tool=tool.name), Fore.GREEN
        ):
            return
        print_section_header(
            Messages.AI_REVIEW_HEADER.format(tool=tool.name.upper()), Fore.BLUE
        )
        worked = ai.launch(tool, directory)
        decisions = ai.read_decisions(directory, files)
    except OSError as err:
        print_yellow_bold(Messages.AI_REVIEW_FAILED.format(error=err))
        return
    finally:
        shutil.rmtree(directory, ignore_errors=True)
    if not decisions:
        problem = Messages.AI_MADE_NO_CHANGES if worked else Messages.AI_DID_NOT_WORK
        print_yellow_bold(
            Messages.AI_CONTINUING_WITHOUT.format(tool=tool.name, problem=problem)
        )
        return
    apply_decisions(repo, plan, files, decisions)
    print_decisions(plan, tool.name)


def print_request(tool_name: str, plan: Plan, files: list[ai.ReviewFile]) -> None:
    """Say what the AI tool is going to be asked to do."""

    def name(paths: list[str], many: str) -> str:
        return paths[0] if len(paths) == 1 else f"{len(paths)} {many}"

    conflicts = {item.path for item in plan.of_kind(CONFLICT)}
    to_resolve = [file.path for file in files if file.path in conflicts]
    to_check = [file.path for file in files if file.path not in conflicts]
    steps = []
    if to_resolve:
        steps.append(Messages.AI_STEP_RESOLVE.format(files=name(to_resolve, "files")))
    if to_check:
        merged = name(to_check, Messages.AI_MERGED_FILES)
        steps.append(Messages.AI_STEP_CHECK.format(files=merged))
    steps.append(Messages.AI_STEP_EXPLAIN)
    print_blue_bold(Messages.AI_STEPS.format(tool=tool_name))
    for number, step in enumerate(steps, 1):
        print(f"  {number}. {step}")
    print(Messages.AI_WORKS_ON_COPIES.format(tool=tool_name))


def print_unreviewed(plan: Plan, needs_review: set[str]) -> None:
    """Explain what happens to the changes that the AI tool doesn't look at."""
    others = [
        item
        for item in plan.items
        if item.kind != SAME and item.path not in needs_review
    ]
    if not others:
        return
    reasons = {
        FROM_REPO: Messages.AI_UNREVIEWED_FROM_REPO,
        FROM_MACHINE: Messages.AI_UNREVIEWED_FROM_MACHINE,
        NEW: Messages.AI_UNREVIEWED_NEW,
    }
    print_blue_bold(Messages.AI_NO_REVIEW_NEEDED.format(count=len(others)))
    for kind, reason in reasons.items():
        paths = [item.path for item in others if item.kind == kind]
        if paths:
            print(f"  {len(paths)} {reason}")
            shown = ", ".join(paths[:MAX_PATHS_SHOWN])
            more = len(paths) - MAX_PATHS_SHOWN
            print(f"    {shown}{f' and {more} more' if more > 0 else ''}")


def display_path(path: Path) -> str:
    """The path for use in a shell, with ~ for the home directory if possible."""
    try:
        return f"~/{shlex.quote(str(path.relative_to(Path.home())))}"
    except ValueError:
        return shlex.quote(str(path))


def apply_decisions(
    repo: DotfilesRepo,
    plan: Plan,
    files: list[ai.ReviewFile],
    decisions: dict[str, ai.Decision],
) -> None:
    before = {file.path: file.contents for file in files}
    for item in plan.items:
        decision = decisions.get(item.path)
        if not decision:
            continue
        item.ai_reason = decision.reason
        changed = decision.contents != before[item.path]
        if changed and not has_conflict_markers(decision.contents):
            mode = (item.merged or item.repo or item.machine).mode
            item.ai_merged = File(mode, repo.store(decision.contents))


def print_decisions(plan: Plan, tool_name: str) -> None:
    print_blue_bold(Messages.AI_DECISIONS.format(tool=tool_name))
    for item in plan.items:
        if not item.ai_merged and not item.ai_reason:
            continue
        if item.resolved_by_ai:
            result = Messages.AI_RESOLVED_CONFLICT
        elif item.kind == CONFLICT:
            result = Messages.AI_STILL_HAS_CONFLICTS
        else:
            result = "edited" if item.ai_merged else Messages.AI_NO_CHANGES
        print(f"  {Style.BRIGHT}{item.path}{Style.RESET_ALL}: {result}")
        reason = item.ai_reason or Messages.AI_NO_EXPLANATION
        print(textwrap.indent(textwrap.fill(reason, 80), "    "))


def update_from_remote(repo: DotfilesRepo) -> None:
    """Fast-forward to the remote's version, since that's what we want to sync with."""
    upstream = ("rev-parse", "--abbrev-ref", "-q", "@{upstream}")
    if repo.process(*upstream).returncode != 0:
        return
    print_yellow_bold(Messages.SYNC_FETCHING)
    # Not captured, so that ssh can ask for a passphrase.
    if (
        subprocess.run(
            ["git", "fetch", "--quiet"], cwd=repo.root, check=False
        ).returncode
        != 0
    ):
        print_red_bold(Messages.SYNC_FETCH_FAILED)
    counts = repo.text("rev-list", "--left-right", "--count", "HEAD...@{upstream}")
    ahead, behind = (int(count) for count in counts.split())
    if behind and ahead:
        raise SyncError(Messages.SYNC_REMOTE_DIVERGED.format(repo=repo.root))
    if behind:
        if not prompt_yes_no(
            Messages.SYNC_CONFIRM_PULL.format(count=behind), Fore.YELLOW
        ):
            raise SyncError(Messages.SYNC_PULL_FIRST)
        repo.run("merge", "--ff-only", "@{upstream}")


def commit_merge(repo: DotfilesRepo, tree_oid: str) -> bool:
    """Commit the merged tree to the repo. Returns False, with the repo back in its previous
    state, if there's no commit in the end."""
    repo.run("read-tree", "-m", "-u", "HEAD", tree_oid)
    committed = False
    try:
        install_trufflehog_git_hook(git.Repo(repo.root))
        if (repo.root / ".pre-commit-config.yaml").exists():
            repo.run("add", ".pre-commit-config.yaml")
        committed = (
            subprocess.run(
                ["git", "commit", "--verbose", "--edit", "-m", "Sync dotfiles"],
                cwd=repo.root,
                check=False,
            ).returncode
            == 0
        )
    finally:
        if not committed:
            repo.save_ref(FAILED_MERGE_REF, tree_oid, "Merged dotfiles, not committed")
            # The working tree was clean when we started, so this only undoes our changes.
            repo.run("read-tree", "-u", "--reset", "HEAD")
    return committed


def write_machine(repo: DotfilesRepo, plan: Plan, home: str) -> list[str]:
    """Install the merged files, and delete the ones that the repo deleted.
    Returns the files that failed, with the reason."""
    failed = []

    def unchanged_since_plan(path: str) -> bool:
        full_path = installed_path(path, home)
        expected = plan.installed.get(path)
        if not os.path.lexists(full_path):
            return expected is None
        if expected is None or not os.path.isfile(full_path):
            return False
        oid = repo.text("hash-object", "--no-filters", "--", full_path)
        return oid == expected.oid

    def attempt(path: str, action, sudo_hint: str):
        try:
            if unchanged_since_plan(path):
                action(installed_path(path, home))
            else:
                failed.append(Messages.SYNC_CHANGED_DURING_SYNC.format(path=path))
        except PermissionError:
            failed.append(
                Messages.SYNC_NO_PERMISSION.format(path=path, command=sudo_hint)
            )
        except (OSError, SyncError) as err:
            failed.append(f"{path}: {err}")

    def install(item: Item):
        contents = repo.read(item.merged)

        def action(full_path: str):
            os.makedirs(os.path.dirname(full_path), exist_ok=True)
            # Write in place: that keeps symlinks, the owner and the permissions.
            with open(full_path, "wb") as f:
                f.write(contents)
            mode = os.stat(full_path).st_mode
            executable = item.merged.mode == "100755"
            if executable != bool(mode & stat.S_IXUSR):
                # Like git: executable by whoever can read it.
                bits = (mode & 0o444) >> 2
                os.chmod(full_path, mode | bits if executable else mode & ~0o111)

        return action

    for item in plan.to_install():
        target = installed_path(item.path, home)
        source = str(repo.root / (repo.prefix + item.path))
        attempt(item.path, install(item), f"sudo {shlex.join(['cp', source, target])}")

    to_delete = plan.to_delete()
    if to_delete:
        print_red_bold(Messages.SYNC_DELETED_IN_REPO)
        for item in to_delete:
            target = installed_path(item.path, home)
            print("  " + target.replace(home + "/", "~/", 1))
        if prompt_yes_no(Messages.SYNC_CONFIRM_DELETE, Fore.RED, invert=True):
            for item in to_delete:
                target = installed_path(item.path, home)
                attempt(item.path, os.remove, f"sudo {shlex.join(['rm', target])}")
    return failed


def review(repo: DotfilesRepo, plan: Plan, tree_oid: str) -> str:
    """Let the user look at the changes. Returns "apply", "quit" or "discard-ai"."""
    before = {
        i.path: plan.installed[i.path] for i in plan.items if i.path in plan.installed
    }
    result = dict(before)
    result.update({item.path: item.merged for item in plan.to_install()})
    for item in plan.to_delete():
        del result[item.path]
    diffs = {
        "repo": ["HEAD", tree_oid],
        "machine": [repo.write_tree(before), repo.write_tree(result)],
    }
    choices = [
        (Messages.SYNC_SHOW_REPO_CHANGES, "repo"),
        (Messages.SYNC_SHOW_MACHINE_CHANGES, "machine"),
        (Messages.SYNC_APPLY, "apply"),
        (Messages.SYNC_QUIT, "quit"),
    ]
    if any(item.ai_merged for item in plan.items):
        choices.insert(3, (Messages.AI_DISCARD_CHANGES, "discard-ai"))
    while True:
        choice = choose(Messages.SYNC_CHOOSE_ACTION, choices)
        if choice in diffs:
            subprocess.run(["git", "diff", *diffs[choice]], cwd=repo.root, check=False)
        else:
            return choice


def sync_dotfiles(
    dotfiles_path: str,
    home: str = os.path.expanduser("~"),
    dry_run: bool = False,
    ai_tool: str | bool | None = None,
) -> int:
    """
    Merge this machine's dotfiles with the repo, then commit and install the result.
    :param ai_tool: Use this AI tool, or none if it's False, instead of the one in the config.
    :return: Exit code
    """
    print_section_header(Messages.SYNC_HEADER, Fore.BLUE)
    try:
        return _sync_dotfiles(dotfiles_path, home, dry_run, ai_tool)
    except SyncError as err:
        print_red_bold(f"\n{err}")
        return 1


def _sync_dotfiles(
    dotfiles_path: str, home: str, dry_run: bool, ai_tool: str | bool | None
) -> int:
    if not dry_run and not sys.stdin.isatty():
        raise SyncError(Messages.SYNC_NEEDS_TERMINAL)
    repo = DotfilesRepo(dotfiles_path)
    if repo.run("status", "--porcelain", "--ignore-submodules=dirty"):
        raise SyncError(Messages.SYNC_UNCOMMITTED_CHANGES.format(repo=repo.root))
    if dry_run:
        print_yellow_bold(Messages.SYNC_DRY_RUN)
    else:
        update_from_remote(repo)

    plan = make_plan(
        repo,
        home,
        get_config(),
        config_repo_path(),
        may_run=(lambda entry, command: False) if dry_run else ask_to_run,
    )
    print_plan(plan)
    if dry_run:
        return 0

    new_ai_tool = None
    if ai_tool is None:
        ai_tool = plan.config.get(ConfigKeys.AI_TOOL)
        if ai_tool is None:
            ai_tool = new_ai_tool = choose_ai_tool()
    if ai_tool is not False and ai_tool not in ai.TOOLS:
        print_yellow_bold(
            Messages.AI_UNKNOWN_TOOL.format(
                config_key=ConfigKeys.AI_TOOL,
                ai_tool=ai_tool,
                tools=", ".join(ai.TOOLS),
            )
        )
    elif ai_tool:
        review_with_ai(repo, plan, ai_tool)
        plan.use_ai_changes()

    choose_new_files(plan)
    managed = {item.path for item in plan.items}
    save_choice_directly = False
    while True:
        resolve_conflicts(repo, plan)
        if new_ai_tool is not None:
            save_choice_directly = not save_ai_tool(
                repo, plan, config_repo_path(), new_ai_tool
            )
        tree_oid = repo.tree_with_dotfiles(managed, plan.merged_tree())
        repo_changed = tree_oid != repo.text("rev-parse", "HEAD^{tree}")
        changed = repo_changed or plan.to_install() or plan.to_delete()
        choice = review(repo, plan, tree_oid) if changed else "apply"
        if choice != "discard-ai":
            break
        plan.discard_ai_changes()

    if choice == "quit":
        raise SyncError(Messages.SYNC_NOTHING_CHANGED)
    if save_choice_directly:
        write_config({**get_config(), ConfigKeys.AI_TOOL: new_ai_tool})
    if changed:
        repo.save_ref(
            PRE_SYNC_REF, repo.write_tree(plan.installed), "Dotfiles before the sync"
        )
        if repo_changed and not commit_merge(repo, tree_oid):
            raise SyncError(
                Messages.SYNC_COMMIT_FAILED.format(
                    repo=display_path(repo.root), ref=FAILED_MERGE_REF
                )
            )
    else:
        print_green_bold(Messages.SYNC_ALREADY_IN_SYNC)

    failed = write_machine(repo, plan, home)

    # Whatever is installed now has been merged, so it's the base of the next sync. That's
    # also right for files that couldn't be installed: next time, they'll count as
    # unchanged here, and the repo's version will be installed. Leave out files that aren't
    # in the repo, or the next sync would think that the repo deleted them.
    merged = plan.merged_tree()
    here = read_machine(repo, sorted(merged), home, set(merged), []).files
    record = {}
    previous = repo.synced_tree()
    for path in merged.keys() | plan.left_alone:
        now = here.get(path)
        if (
            path not in plan.left_alone
            and now
            and now in (merged[path], plan.installed.get(path))
        ):
            record[path] = now
        elif path in previous:
            # Left alone, or edited during the sync, so its changes aren't merged yet.
            record[path] = previous[path]
    record_sync(repo, record)

    if failed:
        print_red_bold(Messages.SYNC_FILES_NOT_UPDATED)
        for failure in failed:
            print(f"  {failure}")
    if (
        repo_changed
        and repo.text("remote")
        and prompt_yes_no(
            Messages.SYNC_CONFIRM_PUSH,
            Fore.YELLOW,
        )
    ):
        push = ["git", "push", "--quiet", "--set-upstream", "origin", "HEAD"]
        if subprocess.run(push, cwd=repo.root, check=False).returncode != 0:
            print_red_bold(Messages.PUSH_FAILED)
            return 1
        print_green_bold(Messages.SYNC_PUSHED)
    if changed:
        print_blue_bold(
            Messages.SYNC_HOW_TO_UNDO.format(
                repo=display_path(repo.root), ref=PRE_SYNC_REF
            )
        )
    return 1 if failed else 0
