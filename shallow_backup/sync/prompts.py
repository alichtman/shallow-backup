"""Show the plan of a sync, and ask the user to make the decisions."""

from __future__ import annotations

import os
import shlex
import subprocess
import tempfile
from pathlib import Path

import inquirer
from colorama import Fore, Style

from ..git_wrapper import DotfilesRepo, File, SyncError
from ..messages import Messages
from ..printing import print_red_bold, print_yellow_bold, printable, prompt_yes_no
from .merge import (
    CONFLICT,
    FROM_MACHINE,
    FROM_REPO,
    MERGED,
    NEW,
    SAME,
    Item,
    has_conflict_markers,
    merge_text,
)
from .plan import Plan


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


def choose(message: str, choices: list[tuple[str, str]], default=None) -> str:
    question = inquirer.List(
        "choice", message=message, choices=choices, default=default
    )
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
            choices = [
                (Messages.SYNC_USE_REPO_LINES, "repo lines"),
                (Messages.SYNC_USE_MACHINE_LINES, "machine lines"),
                (Messages.SYNC_EDIT_CONFLICTS, "edit"),
                *choices,
            ]
        while True:
            choice = choose(Messages.SYNC_CONFLICT_IN.format(path=item.path), choices)
            if choice in ("repo lines", "machine lines"):
                prefer = "ours" if choice == "repo lines" else "theirs"
                contents, _ = merge_text(
                    repo, item.base, item.repo, item.machine, prefer
                )
                item.merged = File(item.repo.mode, repo.store(contents))
                break
            if choice != "edit":
                item.merged = item.repo if choice == "repo" else item.machine
                break
            resolved = edit_conflict(repo, item)
            if resolved:
                item.merged = resolved
                break
            print_red_bold(Messages.SYNC_STILL_HAS_CONFLICTS.format(path=item.path))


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
