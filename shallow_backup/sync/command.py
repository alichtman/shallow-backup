"""The --sync-dots command: runs the steps of a sync in order."""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from colorama import Fore

from .. import ai
from ..config import ConfigKeys, config_repo_path, get_config, write_config
from ..git_wrapper import FAILED_MERGE_REF, PRE_SYNC_REF, DotfilesRepo, SyncError
from ..messages import Messages
from ..printing import (
    print_blue_bold,
    print_green_bold,
    print_red_bold,
    print_section_header,
    print_yellow_bold,
    prompt_yes_no,
)
from .ai_review import choose_ai_tool, review_with_ai, save_ai_tool
from .apply import commit_merge, write_machine
from .diverged import combine_with_remote
from .merge import CONFLICT
from .plan import Plan, RepoVersion, make_plan
from .prompts import ask_to_run, choose_new_files, print_plan, resolve_conflicts, review
from .record import record_result


def display_path(path: Path) -> str:
    """The path for use in a shell, with ~ for the home directory if possible."""
    try:
        return f"~/{shlex.quote(str(path.relative_to(Path.home())))}"
    except ValueError:
        return shlex.quote(str(path))


def update_from_remote(
    repo: DotfilesRepo,
    home: str,
    dry_run: bool,
    resolve: Callable[[Plan, list[str]], None],
) -> RepoVersion:
    """
    Get the remote's version, since that's what we want to sync with. Fast-forwards to it, or
    combines it with the commits that are only on this computer. A dry run only fetches.
    :param resolve: See combine_with_remote().
    """
    upstream = ("rev-parse", "--abbrev-ref", "-q", "@{upstream}")
    if repo.process(*upstream).returncode != 0:
        return RepoVersion()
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
    if not behind:
        return RepoVersion()
    question = Messages.SYNC_CONFIRM_MERGE if ahead else Messages.SYNC_CONFIRM_PULL
    if not dry_run and not prompt_yes_no(
        question.format(count=behind, ahead=ahead), Fore.YELLOW
    ):
        raise SyncError(Messages.SYNC_PULL_FIRST)
    if ahead:
        return combine_with_remote(
            repo, home, get_config(), config_repo_path(), resolve
        )
    if dry_run:
        return RepoVersion("@{upstream}", ["@{upstream}"])
    repo.run("merge", "--ff-only", "@{upstream}")
    return RepoVersion()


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

    new_ai_tool = None

    def review_with_tool(plan: Plan, commits: list[str]) -> None:
        nonlocal ai_tool, new_ai_tool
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
            review_with_ai(repo, plan, ai_tool, commits)
            plan.use_ai_changes()

    def resolve(plan: Plan, commits: list[str]) -> None:
        """Merge files that changed in both the remote's commits and this computer's."""
        conflicts = [item.path for item in plan.of_kind(CONFLICT)]
        if dry_run:
            if conflicts:
                print_yellow_bold(
                    Messages.SYNC_DRY_RUN_CONFLICTS.format(files=", ".join(conflicts))
                )
            return
        review_with_tool(plan, commits)
        resolve_conflicts(repo, plan)

    version = update_from_remote(repo, home, dry_run, resolve)

    plan = make_plan(
        repo,
        home,
        get_config(),
        config_repo_path(),
        may_run=(lambda entry, command: False) if dry_run else ask_to_run,
        version=version,
    )
    print_plan(plan)
    if dry_run:
        return 0

    review_with_tool(plan, version.commits)

    choose_new_files(plan)
    managed = {item.path for item in plan.items}
    save_choice_directly = False
    while True:
        resolve_conflicts(repo, plan)
        if new_ai_tool is not None:
            save_choice_directly = not save_ai_tool(
                repo, plan, config_repo_path(), new_ai_tool
            )
        tree_oid = repo.tree_with_dotfiles(managed, plan.merged_tree(), version.treeish)
        # Merging the remote's commits needs a commit even if this computer's version is kept
        repo_changed = version.merge_commit is not None or tree_oid != repo.text(
            "rev-parse", "HEAD^{tree}"
        )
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
        if repo_changed and not commit_merge(repo, tree_oid, version.merge_commit):
            raise SyncError(
                Messages.SYNC_COMMIT_FAILED.format(
                    repo=display_path(repo.root), ref=FAILED_MERGE_REF
                )
            )
    else:
        print_green_bold(Messages.SYNC_ALREADY_IN_SYNC)

    failed = write_machine(repo, plan, home)
    record_result(repo, plan, home)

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
