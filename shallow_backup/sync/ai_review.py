"""Let an AI tool review the plan of a sync. ai.py runs the tool itself."""

from __future__ import annotations

import shutil
import sys
import textwrap

from colorama import Fore, Style

from .. import ai
from ..config import (
    ConfigKeys,
    add_config_value,
    get_config,
    parse_config,
    write_config,
)
from ..git_wrapper import DotfilesRepo, File, SyncError
from ..messages import Messages
from ..printing import (
    print_blue_bold,
    print_section_header,
    print_yellow_bold,
    prompt_yes_no,
)
from .merge import (
    CONFLICT,
    FROM_MACHINE,
    FROM_REPO,
    MERGED,
    NEW,
    SAME,
    has_conflict_markers,
)
from .plan import Plan
from .prompts import choose

MAX_PATHS_SHOWN = 4


def choose_ai_tool(current: str | bool | None = None) -> str | bool:
    """Ask which AI tool to use from now on. False means none."""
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
    return choose(Messages.AI_CHOOSE_TOOL, choices, default=current)


def change_ai_tool() -> None:
    """Ask which AI tool to use, and save it."""
    try:
        choice = choose_ai_tool(get_config().get(ConfigKeys.AI_TOOL))
    except SyncError:
        sys.exit(1)  # Cancelled
    write_config({**get_config(), ConfigKeys.AI_TOOL: choice})
    print_blue_bold(Messages.AI_TOOL_CHANGED.format(tool=ai.describe_tool(choice)))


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
    repo: DotfilesRepo, plan: Plan, commits: list[str]
) -> tuple[list[ai.ReviewFile], list[tuple[str, str]]]:
    """Returns the files that need judgment, and the ones that do but can't be reviewed,
    with the reason. Files that only changed on one side don't need a review.
    :param commits: Show the messages of these commits and the ones before them."""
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
        log = ("log", "-8", "--date=short", "--format=%h %ad %s")
        history = repo.text(*log, *commits, "--", path).splitlines()
        files.append(ai.ReviewFile(item.path, why, contents, versions, history))
    return files, left_out


def leave_out_secrets(
    tool_name: str,
    files: list[ai.ReviewFile],
    left_out: list[tuple[str, str]],
    secrets: set[str],
) -> list[ai.ReviewFile]:
    """Move the files that may contain a secret to left_out, and drop the commit messages if
    they do. Returns the files that can be sent."""
    if ai.BRIEF_NAME in secrets:
        secrets.remove(ai.BRIEF_NAME)
        print_yellow_bold(Messages.AI_COMMIT_MESSAGES_NOT_SENT.format(tool=tool_name))
        for file in files:
            file.history = []
    left_out += [(path, Messages.AI_LEFT_OUT_BY_SCAN) for path in sorted(secrets)]
    return [file for file in files if file.path not in secrets]


def print_files_for_ai(
    tool_name: str,
    plan: Plan,
    files: list[ai.ReviewFile],
    left_out: list[tuple[str, str]],
) -> None:
    changes = sum(item.kind != SAME for item in plan.items)
    if files:
        print_blue_bold(
            Messages.AI_CAN_REVIEW.format(
                tool=tool_name, count=len(files), total=changes
            )
        )
        for file in files:
            print(f"  {file.path}\n    {file.why}")
    if left_out:
        print_yellow_bold(Messages.AI_NOT_SENT)
        for path, reason in left_out:
            print(f"  {path}\n    {reason}")


def review_with_ai(
    repo: DotfilesRepo, plan: Plan, key: str, commits: list[str]
) -> None:
    """Let the AI tool improve the merge. If anything goes wrong, the sync goes on without
    it, so this doesn't raise errors."""
    tool = ai.TOOLS[key]
    files, left_out = files_for_ai(repo, plan, commits)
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
            files = leave_out_secrets(tool.name, files, left_out, secrets)
            ai.write_review(directory, files)
        print_files_for_ai(tool.name, plan, files, left_out)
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
