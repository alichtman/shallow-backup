"""Carry out an approved sync: commit it to the repo and install it on this machine."""

from __future__ import annotations

import os
import shlex
import stat
import subprocess

import git
from colorama import Fore

from ..git_wrapper import (
    FAILED_MERGE_REF,
    DotfilesRepo,
    SyncError,
    install_trufflehog_git_hook,
)
from ..messages import Messages
from ..printing import print_red_bold, prompt_yes_no
from ..utils import installed_path
from .merge import Item
from .plan import Plan


def commit_merge(
    repo: DotfilesRepo, tree_oid: str, merge_commit: str | None = None
) -> bool:
    """
    Commit the merged tree to the repo.
    :param merge_commit: The remote's commit, if this also merges it with this computer's.
    :return: False, with the repo back in its previous state, if there's no commit in the end
    """
    merge_head = repo.root / repo.text("rev-parse", "--git-path", "MERGE_HEAD")
    repo.run("read-tree", "-m", "-u", "HEAD", tree_oid)
    committed = False
    try:
        if merge_commit:
            # Makes git commit create a merge commit
            merge_head.write_text(merge_commit + "\n")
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
            merge_head.unlink(missing_ok=True)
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
