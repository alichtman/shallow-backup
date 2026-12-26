"""The record of what this machine and the repo last had in common."""

from __future__ import annotations

import json
import os

from ..config import ConfigKeys, config_repo_path, get_config
from ..git_wrapper import SYNCED_REF, DotfilesRepo, SyncError, Tree
from ..messages import Messages
from ..printing import print_yellow_bold
from ..utils import to_repo_path
from .machine import read_machine
from .plan import Plan


def record_sync(repo: DotfilesRepo, tree: Tree) -> None:
    repo.save_ref(SYNCED_REF, repo.write_tree(tree), "Last synced dotfiles")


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


def record_result(repo: DotfilesRepo, plan: Plan, home: str) -> None:
    """Record what this machine has after a sync."""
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
