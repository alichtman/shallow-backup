import os
import readline  # noqa: F401 - imported to support arrow key navigation during input
import subprocess
import sys
import traceback
from difflib import unified_diff
from pathlib import Path
from shutil import move, which

import git
from colorama import Fore
from git import GitCommandError

from .config import ConfigKeys, get_config
from .messages import Messages
from .printing import (
    print_blue_bold,
    print_error_report_github_issue_and_exit,
    print_green_bold,
    print_path_red,
    print_path_yellow,
    print_red_bold,
    print_yellow,
    print_yellow_bold,
    prompt_yes_no,
)
from .utils import safe_mkdir

###########
# FUNCTIONS
###########


def color_diff(diff):
    """Colorizes the diff output. https://chezsoi.org/lucas/blog/colored-diff-output-with-python.html"""
    for line in diff:
        if line.startswith("+"):
            yield Fore.GREEN + line + Fore.RESET
        elif line.startswith("-"):
            yield Fore.RED + line + Fore.RESET
        elif line.startswith("^"):
            yield Fore.BLUE + line + Fore.RESET
        else:
            yield line


def git_set_remote(repo, remote_url):
    """
    Sets git repo upstream URL and fast-forwards history.
    """
    print_path_yellow(Messages.SETTING_REMOTE, f"{remote_url}...")

    try:
        origin = repo.create_remote("origin", remote_url)
        origin.fetch()
    except git.CommandError:
        print_yellow_bold(Messages.UPDATING_REMOTE)
        repo.delete_remote(repo.remotes.origin)
        origin = repo.create_remote("origin", remote_url)
        origin.fetch()


def create_gitignore(dir_path, key: str):
    """
    Creates a .gitignore file that ignores all files listed in config.
    Handles backwards compatibility for the default-gitignore -> root-gitignore
    change and the introduction of the dotfiles-gitignore key in v4.0.
    """
    safe_mkdir(dir_path)
    gitignore_path = os.path.join(dir_path, ".gitignore")
    print_yellow_bold(Messages.UPDATING_GITIGNORE.format(path=gitignore_path, key=key))
    try:
        files_to_ignore = get_config()[key]
    except KeyError:
        if key == ConfigKeys.ROOT_GITIGNORE:
            files_to_ignore = get_config()[ConfigKeys.DEFAULT_GITIGNORE]
        elif key == ConfigKeys.DOTFILES_GITIGNORE:
            files_to_ignore = []
        else:
            print_error_report_github_issue_and_exit()
            # This next line will never be hit, but it is here to silence the lint about files_to_ignore possibly being unset.
            sys.exit(1)
    with open(os.path.join(dir_path, ".gitignore"), "w+") as f:
        f.writelines(f"{ignore}\n" for ignore in files_to_ignore)


def safe_git_init(dir_path) -> tuple[git.Repo, bool]:
    """
    If there is no git repo inside the dir_path, initialize one.
    Returns tuple of (git.Repo, bool new_git_repo_created)
    """
    # .git is a file in worktrees and submodules
    if not os.path.exists(os.path.join(dir_path, ".git")):
        print_yellow_bold(Messages.INITIALIZING_GIT_REPO)
        try:
            repo = git.Repo.init(dir_path)
            return repo, True
        except GitCommandError:
            print_red_bold(Messages.GIT_INIT_FAILED)
            sys.exit(1)
    else:
        print_yellow_bold(Messages.DETECTED_GIT_REPO)
        repo = git.Repo(dir_path)
        return repo, False


def handle_separate_git_dir_in_dotfiles(
    dotfiles_path: Path,
    dry_run: bool = False,
    auto_commit: bool = False,
    auto_push: bool = False,
):
    print_yellow_bold(Messages.CHECKING_FOR_NESTED_REPO)
    # In a dry run, the dotfiles directory might not exist
    if os.path.exists(os.path.join(dotfiles_path, ".git")):
        dotfiles_repo = git.Repo(dotfiles_path)
        if dotfiles_repo.git.status("--porcelain"):
            print_green_bold(Messages.NESTED_REPO_DIRTY)
            if dry_run:
                git_add_all_commit_push(dotfiles_repo, dry_run=True)
                return
            if auto_commit:
                print_green_bold(Messages.ENTERING_NESTED_REPO)
                git_add_all_commit_push(
                    dotfiles_repo, auto_commit=True, auto_push=auto_push
                )
                print_green_bold(Messages.LEAVING_NESTED_REPO)
                return
            print_green_bold(Messages.COMMIT_NESTED_REPO_FIRST)
            if prompt_yes_no(
                Messages.CONFIRM_COMMIT_NESTED_REPO,
                Fore.YELLOW,
            ):
                print_green_bold(Messages.ENTERING_NESTED_REPO)
                git_add_all_commit_push(dotfiles_repo)
                print_green_bold(Messages.LEAVING_NESTED_REPO)
        else:
            print_green_bold(Messages.NESTED_REPO_CLEAN)
    else:
        print_yellow_bold(Messages.NO_NESTED_REPO)


def git_add_all_and_print_status(repo: git.Repo):
    print_yellow(Messages.STAGING_FILES)
    repo.git.add(all=True)
    print_yellow_bold(Messages.GIT_STATUS.format(repo=repo.working_dir))
    print(repo.git.status())


def install_trufflehog_git_hook(repo: git.Repo, auto_commit: bool = False):
    """
    Make sure trufflehog and pre-commit are installed and on the PATH. Then register a pre-commit hook for the repo.
    """

    trufflehog_hook_text = """repos:
  - repo: local
    hooks:
      - id: trufflehog
        name: TruffleHog
        description: Detect secrets in your data.
        entry: bash -c 'trufflehog git file://. --since-commit HEAD --fail --only-verified --no-update'
        language: system
        stages: ["pre-commit", "pre-push"]
"""

    def update_precommit_file():
        with open(precommit_file, "w+") as f:
            f.write(trufflehog_hook_text)

    if not which("trufflehog"):
        print_red_bold(Messages.TRUFFLEHOG_NOT_INSTALLED)
        sys.exit(1 if auto_commit else 0)
    if not which("pre-commit"):
        print_red_bold(Messages.PRE_COMMIT_NOT_INSTALLED)
        sys.exit(1 if auto_commit else 0)

    precommit_file = Path(repo.working_dir) / ".pre-commit-config.yaml"
    if not precommit_file.exists():
        print_yellow_bold(Messages.ADDING_PRE_COMMIT_CONFIG)
        update_precommit_file()
    else:
        # TODO: Add an update check opt out config option
        current_precommit_file_contents = precommit_file.read_text()
        if current_precommit_file_contents != trufflehog_hook_text:
            diff = unified_diff(
                current_precommit_file_contents.splitlines(),
                trufflehog_hook_text.splitlines(),
                lineterm="",
            )

            colored_diff = "\n".join(color_diff(diff))
            if colored_diff.strip() == "":
                print_yellow_bold(Messages.PRE_COMMIT_CONFIG_WHITESPACE_CHANGE)
                update_precommit_file()
            else:
                print_yellow_bold(Messages.PRE_COMMIT_CONFIG_OUTDATED)
                print(colored_diff)

                if not auto_commit and prompt_yes_no(
                    Messages.CONFIRM_PRE_COMMIT_UPDATE, Fore.YELLOW
                ):
                    print_yellow_bold(Messages.UPDATING_PRE_COMMIT_CONFIG)
                    update_precommit_file()

    # Safe to run every time
    subprocess.call("pre-commit install", cwd=repo.working_dir, shell=True)


def git_add_all_commit_push(
    repo: git.Repo | None,
    dry_run: bool = False,
    auto_commit: bool = False,
    auto_push: bool = False,
):
    """
    Stages all changed files in dir_path and its children folders for commit,
    commits them and pushes to a remote if it's configured.

    :param git.repo repo: The repo. None if a dry run would have created it.
    :param dry_run: Don't change anything, including the index and the git hooks.
    :param auto_commit: Commit without interactive prompts or opening an editor.
    :param auto_push: When auto_commit is True, push to origin without prompting.
    """
    if dry_run:
        print_yellow_bold(Messages.DRY_RUN_COMMIT)
        return
    install_trufflehog_git_hook(repo, auto_commit=auto_commit)
    if repo.is_dirty(untracked_files=True):
        git_add_all_and_print_status(repo)
        if not auto_commit and not prompt_yes_no(
            Messages.CONFIRM_COMMIT,
            Fore.YELLOW,
        ):
            return
        print_yellow_bold(Messages.COMMITTING)
        commit_cmd = (
            ["git", "commit", "-m", Messages.AUTO_BACKUP_COMMIT_MESSAGE]
            if auto_commit
            else ["git", "commit", "--verbose"]
        )
        process = subprocess.run(commit_cmd, cwd=repo.working_dir, check=False)
        if process.returncode != 0:
            print_red_bold(Messages.COMMIT_FAILED)
            sys.exit(1)
        else:
            print_yellow_bold(Messages.COMMIT_SUCCEEDED)

        should_push = (
            auto_push
            if auto_commit
            else prompt_yes_no(Messages.CONFIRM_PUSH_BACKUP, Fore.YELLOW)
        )
        if should_push and "origin" in [remote.name for remote in repo.remotes]:
            print_path_yellow(
                Messages.PUSHING,
                f"{repo.remotes.origin.url}[origin/{repo.active_branch.name}]...",
            )
            repo.git.fetch()
            try:
                repo.git.push("--set-upstream", "origin", "HEAD")
            except GitCommandError as e:
                if "non-fast-forward" in str(e):
                    print_red_bold(Messages.PUSH_FAILED_REMOTE_AHEAD)
                else:
                    print_red_bold(Messages.PUSH_FAILED)
                print_red_bold(Messages.EXCEPTION + traceback.format_exc())
    else:
        print_yellow_bold(Messages.NOTHING_TO_COMMIT)


def move_git_repo(source_path, dest_path):
    """
    Moves git folder and .gitignore to the new backup directory.
    Exits if there is already a git repo in the directory.
    """
    dest_git_dir = os.path.join(dest_path, ".git")
    dest_git_ignore = os.path.join(dest_path, ".gitignore")
    git_exists = os.path.exists(dest_git_dir)
    gitignore_exists = os.path.exists(dest_git_ignore)

    if git_exists or gitignore_exists:
        print_red_bold(Messages.GIT_REPO_EVIDENCE)
        if git_exists:
            print_path_red(Messages.GIT_REPO_EXISTS, dest_git_dir)
        if gitignore_exists:
            print_path_red(Messages.GITIGNORE_EXISTS, dest_git_ignore)
        print_red_bold(Messages.NOT_OVERWRITING_USER_DATA)
        sys.exit(1)

    git_dir = os.path.join(source_path, ".git")
    git_ignore_file = os.path.join(source_path, ".gitignore")

    try:
        move(git_dir, dest_path)
        move(git_ignore_file, dest_path)
        print_blue_bold(Messages.MOVING_GIT_REPO)
    except FileNotFoundError:
        pass
