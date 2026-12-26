"""Three-way merge of a single file."""

from __future__ import annotations

import os
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from ..git_wrapper import DotfilesRepo, File

# How many old versions of a file to compare when guessing where a machine left off.
MAX_VERSIONS_TO_COMPARE = 200

# What happened to a file since the last sync.
SAME = "same"
FROM_REPO = "from repo"
FROM_MACHINE = "from machine"
NEW = "new on machine"
MERGED = "merged"
CONFLICT = "conflict"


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
    repo: DotfilesRepo,
    base: File | None,
    ours: File,
    theirs: File,
    prefer: str | None = None,
) -> tuple[bytes | None, bool]:
    """
    Returns (merged contents, whether it merged cleanly). Contents are None for binaries.
    :param prefer: "ours" or "theirs", to use that side's lines where they conflict.
    """
    contents = [repo.read(ours), repo.read(base) if base else b"", repo.read(theirs)]
    if any(b"\0" in content for content in contents):
        return None, False
    with tempfile.TemporaryDirectory() as tmp:
        names = []
        for name, content in zip(("ours", "base", "theirs"), contents):
            names.append(os.path.join(tmp, name))
            Path(names[-1]).write_bytes(content)
        options = ["-L", "repo", "-L", "last sync", "-L", "this machine"]
        if prefer:
            options.append(f"--{prefer}")
        result = repo.process("merge-file", "-p", *options, *names)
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


def has_conflict_markers(contents: bytes) -> bool:
    return any(
        line.startswith((b"<<<<<<< ", b">>>>>>> ")) for line in contents.splitlines()
    )
