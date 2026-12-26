"""The dotfiles installed on this machine."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass

from ..git_wrapper import DotfilesRepo, File, Tree
from ..messages import Messages
from ..utils import installed_path


def is_under(path: str, parent: str) -> bool:
    return path == parent or path.startswith(parent + "/")


@dataclass
class Machine:
    """What's installed on this machine for a set of config entries."""

    files: Tree
    # Paths that exist but can't be read, or that we don't know how to sync, with the
    # reason. They must never be mistaken for deleted files.
    blocked: dict[str, str]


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
