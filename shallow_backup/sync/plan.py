"""Work out what a sync would do, without changing anything."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from ..config import ConfigKeys, parse_config
from ..git_wrapper import DotfilesRepo, File, Tree
from ..messages import Messages
from ..printing import printable
from ..utils import evaluate_condition, is_excluded_dir, to_repo_path
from .machine import is_under, read_machine
from .merge import CONFLICT, NEW, SAME, Item, guess_base, merge_file


@dataclass
class Plan:
    items: list[Item]
    # The files on this machine right now. Unlike Item.machine, this isn't affected by
    # backup conditions.
    installed: Tree
    no_install: set[str] = field(default_factory=set)
    # Files whose changes on this machine are ignored, because of a backup condition.
    no_backup: set[str] = field(default_factory=set)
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


@dataclass
class RepoVersion:
    """What to sync this machine's dotfiles with."""

    treeish: str = "HEAD"
    # The commits that treeish comes from
    commits: list[str] = field(default_factory=lambda: ["HEAD"])
    # Set if the remote's commits still have to be merged. treeish is a tree with the changes
    # of both sides then, and isn't in any branch yet.
    merge_commit: str | None = None
    # Dotfiles that changed on both sides. treeish has the remote's version, and this is the
    # one from before both changes. Merging it with the installed one includes the changes
    # in this computer's commits.
    bases: dict[str, File | None] = field(default_factory=dict)


class LastSynced:
    """The version of each file that this machine and the repo last had in common."""

    def __init__(self, repo: DotfilesRepo, head: Tree, version: RepoVersion):
        self.repo = repo
        self.head = head
        self.tree: dict[str, File | None] = {**repo.synced_tree(), **version.bases}
        self.commits = version.commits
        self.history: dict[str, list[File]] = {}

    def find(self, path: str, machine: File | None) -> tuple[File | None, bool]:
        """Returns (last synced version, whether it's a guess)"""
        if path in self.tree:
            return self.tree[path], False
        # A file that isn't here and has no record was never installed.
        if machine is None or machine == self.head.get(path):
            return self.head.get(path) if machine else None, False
        if not self.history:
            self.history = self.repo.history(self.commits)
        base = guess_base(self.repo, machine, self.history.get(path, []))
        return base, base is not None


def merge_configs(
    repo: DotfilesRepo, home: str, config: dict, config_path: str, synced: LastSynced
) -> tuple[dict, dict]:
    """Returns (merged config, the repo's config)"""
    head = synced.head
    if config_path not in head:
        return config, {}
    repo_config = parse_config(repo.read(head[config_path]))
    here = read_machine(repo, [config_path], home, set(head), []).files
    if config_path not in here:
        return repo_config, repo_config
    base, _ = synced.find(config_path, here[config_path])
    result = merge_file(repo, config_path, base, head[config_path], here[config_path])
    if result.kind != CONFLICT and result.merged:
        return parse_config(repo.read(result.merged)) or config, repo_config
    return config, repo_config


@dataclass
class Entries:
    """The config entries to sync, as repo paths, and the ones that a condition limits."""

    paths: list[str] = field(default_factory=list)
    no_backup: list[str] = field(default_factory=list)
    no_install: list[str] = field(default_factory=list)
    # Entries with a command that we didn't run, and the command.
    unchecked: dict[str, str] = field(default_factory=dict)


def check_entries(
    configs: list[dict], config: dict, may_run: Callable[[str, str], bool]
) -> Entries:
    """
    Evaluate the conditions of every entry in configs.
    :param configs: If an entry is in more than one, the options of the first are used.
    :param config: This machine's config.
    :param may_run: See make_plan().
    """
    options: dict[str, dict] = {}
    for cfg in configs:
        for entry, entry_options in cfg.get(ConfigKeys.DOTFILES, {}).items():
            options.setdefault(entry, entry_options or {})

    # Conditions are shell commands. The ones in this machine's config run anyway, but the
    # repo's config may have new ones from someone else, that the user hasn't seen.
    allowed = {
        entry_options.get(key): True
        for entry_options in config.get(ConfigKeys.DOTFILES, {}).values()
        for key in (ConfigKeys.BACKUP_CONDITION, ConfigKeys.REINSTALL_CONDITION)
        if entry_options
    }

    entries = Entries()
    for entry, entry_options in options.items():
        path = to_repo_path(entry)
        if is_excluded_dir(path):
            continue
        entries.paths.append(path)
        for key, action, skipped in (
            (ConfigKeys.BACKUP_CONDITION, "backup", entries.no_backup),
            (ConfigKeys.REINSTALL_CONDITION, "reinstall", entries.no_install),
        ):
            command = entry_options.get(key, "")
            if command and command not in allowed:
                allowed[command] = may_run(entry, command)
            if command and not allowed[command]:
                entries.unchecked[path] = command
                break
            if not evaluate_condition(command, action, entry):
                skipped.append(path)
    return entries


def lost_gitignore_rules(repo: DotfilesRepo, head: Tree, config: dict) -> list[str]:
    """Rules in the repo's .gitignore that aren't in the config. Other commands regenerate
    .gitignore from the config, so they'd remove these."""
    if ".gitignore" not in head:
        return []
    in_config = set(config.get(ConfigKeys.DOTFILES_GITIGNORE, []))
    lines = repo.read(head[".gitignore"]).decode(errors="replace").splitlines()
    return [
        line
        for line in lines
        if line.strip() and not line.startswith("#") and line not in in_config
    ]


def make_plan(
    repo: DotfilesRepo,
    home: str,
    config: dict,
    config_path: str,
    may_run: Callable[[str, str], bool] = lambda entry, command: False,
    version: RepoVersion | None = None,
) -> Plan:
    """
    Work out what a sync would do, without changing the repo's files or this machine's.
    :param config: This machine's shallow-backup config.
    :param config_path: Repo path of the shallow-backup config.
    :param may_run: Whether to run the command of a condition that isn't in this machine's
                    config yet. Called with the config entry and the command.
    :param version: The repo's version of the dotfiles. HEAD by default.
    """
    version = version or RepoVersion()
    head = repo.dotfiles_tree(version.treeish)
    synced = LastSynced(repo, head, version)

    # The config decides which files to sync, and it's a synced file itself. An outdated
    # config on this machine must not hide files that were added to the repo's config, so
    # use the entries of both, and the options of the merged config.
    merged_config, repo_config = merge_configs(repo, home, config, config_path, synced)
    configs = [merged_config, config, repo_config]
    entries = check_entries(configs, config, may_run)
    ignore_patterns = [
        p for cfg in configs for p in cfg.get(ConfigKeys.DOTFILES_GITIGNORE, [])
    ]

    def matches(path: str, parents) -> bool:
        return any(is_under(path, parent) for parent in parents)

    tracked = set(head) | set(synced.tree)
    machine = read_machine(repo, entries.paths, home, tracked, ignore_patterns)
    plan = Plan(items=[], installed=machine.files, config=merged_config)
    for path, reason in sorted(machine.blocked.items()):
        plan.warnings.append(Messages.SYNC_SKIPPED.format(path=path, reason=reason))

    for path, command in entries.unchecked.items():
        plan.warnings.append(
            Messages.SYNC_NOT_CHECKED.format(path=path, command=printable(command))
        )

    for path in sorted(tracked | set(machine.files)):
        if not matches(path, entries.paths):
            continue
        ours, here = head.get(path), machine.files.get(path)
        special = [
            f for f in (ours, synced.tree.get(path)) if f and f.mode[:3] != "100"
        ]
        if (
            special
            or matches(path, machine.blocked)
            or matches(path, entries.unchecked)
        ):
            # Symlinks, submodules, unreadable files, and files with a condition that we
            # didn't run: leave both sides alone.
            plan.no_install.add(path)
            plan.left_alone.add(path)
            if ours:
                plan.items.append(Item(path, None, ours, None, ours, SAME))
            continue
        if matches(path, entries.no_install):
            plan.no_install.add(path)
        base, guessed = synced.find(path, here)
        if guessed:
            plan.guessed.append(path)
        # Never take changes from this machine if it shouldn't be backed up.
        if matches(path, entries.no_backup):
            plan.no_backup.add(path)
        theirs = base if path in plan.no_backup else here
        item = merge_file(repo, path, base, ours, theirs)
        if item.repo or item.machine or path in plan.installed and base:
            plan.items.append(item)

    lost = lost_gitignore_rules(repo, head, merged_config)
    if lost:
        plan.warnings.append(Messages.SYNC_GITIGNORE_RULES_LOST + ", ".join(lost))
    return plan
