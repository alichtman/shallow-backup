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

from .ai_review import change_ai_tool
from .command import sync_dotfiles
from .record import last_synced_config, record_matching_files, record_repo_config

__all__ = [
    "change_ai_tool",
    "last_synced_config",
    "record_matching_files",
    "record_repo_config",
    "sync_dotfiles",
]
