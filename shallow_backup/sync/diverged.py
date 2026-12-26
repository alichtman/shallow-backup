"""Merge the remote's commits with this computer's, if both have new ones."""

from __future__ import annotations

import os
from collections.abc import Callable

from ..config import parse_config
from ..git_wrapper import DotfilesRepo, File, SyncError
from ..messages import Messages
from .merge import CONFLICT, Item, merge_file
from .plan import Plan, RepoVersion, make_plan


def backed_up_from_here(plan: Plan, item: Item, committed: File | None) -> bool:
    """Whether the installed file has all the changes in this computer's commits. If it does,
    syncing it with the remote's version merges them."""
    return (
        item.path not in plan.left_alone
        and item.path not in plan.no_backup
        and committed in (item.base, item.machine)
    )


def merge_file_from_commits(
    repo: DotfilesRepo,
    path: str,
    base: File | None,
    remote: File | None,
    local: File | None,
) -> Item:
    if any(file and not file.mode.startswith("100") for file in (base, remote, local)):
        # Symlinks and submodules
        return Item(path, base, remote, local, remote, CONFLICT)
    return merge_file(repo, path, base, remote, local)


def combine_with_remote(
    repo: DotfilesRepo,
    home: str,
    config: dict,
    config_path: str,
    resolve: Callable[[Plan, list[str]], None],
) -> RepoVersion:
    """
    Merge the commits of the remote and this computer, without changing any branch or file.
    :param resolve: Resolves the conflicts in files that the sync itself doesn't merge. Called
                    with a plan that only has those files, and the commits of both sides.
    """
    merge_commit = repo.text("rev-parse", "@{upstream}")
    ancestor = repo.text("merge-base", "HEAD", merge_commit, ok=(0, 1))
    if not ancestor:
        raise SyncError(Messages.SYNC_UNRELATED_REMOTE.format(repo=repo.root))
    before, local, remote = (
        repo.full_tree(commit) for commit in (ancestor, "HEAD", merge_commit)
    )

    result: dict[str, File | None] = {}
    changed_on_both = []
    for path in sorted(before.keys() | local.keys() | remote.keys()):
        versions = before.get(path), local.get(path), remote.get(path)
        base, ours, theirs = versions
        if ours == theirs or theirs == base:
            result[path] = ours
        elif ours == base:
            result[path] = theirs
        else:
            changed_on_both.append((path, *versions))

    commits = ["HEAD", merge_commit]
    bases: dict[str, File | None] = {}
    items = {}
    if changed_on_both:
        plan = make_plan(repo, home, config, config_path)
        dotfiles = {repo.prefix + item.path: item for item in plan.items}
        for path, base, ours, theirs in changed_on_both:
            item = dotfiles.get(path)
            if item and backed_up_from_here(plan, item, ours):
                result[path] = theirs
                bases[item.path] = base
            else:
                # Like the paths of the dotfiles
                relative = os.path.relpath(path, repo.prefix or ".")
                items[path] = merge_file_from_commits(
                    repo, relative, base, theirs, ours
                )
        if items:
            remote_config = remote.get(repo.prefix + config_path)
            if remote_config:
                plan.config = {**parse_config(repo.read(remote_config)), **plan.config}
            resolve(
                Plan(items=list(items.values()), installed={}, config=plan.config),
                commits,
            )
    result.update({path: item.merged for path, item in items.items()})

    tree = {path: file for path, file in result.items() if file}
    return RepoVersion(repo.write_checked_tree(tree), commits, merge_commit, bases)
