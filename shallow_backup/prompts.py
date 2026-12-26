import os
import readline  # noqa: F401 - imported to support arrow key navigation during input
import sys

import inquirer
from colorama import Fore, Style

from .config import (
    MANAGE_DOTFILES,
    MANAGE_EVERYTHING,
    ConfigKeys,
    add_dot_path_to_config,
    get_backup_path,
    get_config,
    get_default_dotfiles_path,
    write_config,
)
from .git_wrapper import git_set_remote, move_git_repo
from .messages import Messages
from .printing import (
    print_blue_bold,
    print_green_bold,
    print_path_blue,
    print_red_bold,
    print_yellow_bold,
    prompt_yes_no,
)
from .utils import (
    check_if_path_is_valid_dir,
    expand_to_abs_path,
    find_local_repo,
    mkdir_warn_overwrite,
)


def path_update_prompt(config):
    """
    Ask user if they'd like to update the backup path or not.
    If yes, update. If no... don't.
    """
    current_path = get_backup_path(config)
    print_path_blue(Messages.CURRENT_BACKUP_PATH, current_path)
    if prompt_yes_no(Messages.CONFIRM_MOVE_BACKUP, Fore.GREEN, invert=True):
        while True:
            print_green_bold(Messages.ENTER_BACKUP_PATH)
            abs_path = expand_to_abs_path(input())

            if not check_if_path_is_valid_dir(abs_path):
                continue

            print_path_blue(Messages.UPDATING_BACKUP_PATH, abs_path)
            mkdir_warn_overwrite(abs_path)
            move_git_repo(current_path, abs_path)
            config[ConfigKeys.BACKUP_PATH] = abs_path
            write_config(config)
            return


def git_url_prompt(repo):
    """
    Ask user if they'd like to add a remote URL to their git repo.
    If yes, do it.
    """
    print_red_bold(Messages.PUBLIC_REMOTE_WARNING)
    if prompt_yes_no(Messages.CONFIRM_SET_REMOTE, Fore.GREEN):
        print_green_bold(Messages.ENTER_URL)
        remote_url = input()
        git_set_remote(repo, remote_url)


def add_to_config_prompt():
    """
    Prompt sequence for a user to add a path to the config file under
    either the dot or config sections.
    """
    add_prompt = [
        inquirer.List(
            "choice",
            message=Fore.GREEN
            + Style.BRIGHT
            + Messages.CHOOSE_SECTION_TO_ADD_TO
            + Fore.BLUE,
            choices=[
                " Dots",
                " Configs",
            ],
        )
    ]

    section = inquirer.prompt(add_prompt).get("choice").strip().lower()
    config = get_config()

    # Prompt until we get a valid path.
    while True:
        print_green_bold(Messages.ENTER_PATH_TO_ADD.format(section=section))
        expanded_path = expand_to_abs_path(input())
        split_path = expanded_path.split("/")

        # Check if path exists.
        if not os.path.exists(expanded_path):
            print_red_bold(Messages.PATH_DOES_NOT_EXIST.format(path=expanded_path))
            continue

        if section == "dots":
            # Make sure it's actually a dotfile
            if split_path[-1][0] != ".":
                print_red_bold(Messages.NOT_A_DOTFILE)
                continue

            config = add_dot_path_to_config(config, expanded_path)
            write_config(config)
            break

        elif section == "configs":
            # Prompt for folder name
            print_green_bold(Messages.ENTER_CONFIG_NAME)
            dir_name = input()
            config_key = ConfigKeys.CONFIG_MAPPING
            to_add_to_cfg = (expanded_path, dir_name)
            print_blue_bold(Messages.ADDING_CONFIG.format(path=expanded_path))

            # Get dictionary of {path_to_backup: dest, ...}
            config_path_dict = config[config_key]
            config_path_dict[to_add_to_cfg[0]] = to_add_to_cfg[1]
            config[config_key] = config_path_dict
            write_config(config)
            break


def remove_from_config_prompt():
    """
    Sequence of prompts for a user to remove a path from the config.
    2-layer selection screen. First screen is for choosing dot or
    config, and then next selection is for the specific path.
    """
    # Get section to display.
    section_prompt = [
        inquirer.List(
            "choice",
            message=Fore.GREEN
            + Style.BRIGHT
            + Messages.CHOOSE_SECTION_TO_REMOVE_FROM
            + Fore.BLUE,
            choices=[" Dotfiles", " Configs"],
        )
    ]

    config = get_config()
    section = inquirer.prompt(section_prompt).get("choice").strip().lower()
    if section == "configs":
        section = ConfigKeys.CONFIG_MAPPING
    path_prompt = [
        inquirer.List(
            "choice",
            message=Fore.GREEN
            + Style.BRIGHT
            + Messages.CHOOSE_PATH_TO_REMOVE
            + Fore.BLUE,
            choices=list(config[section]),
        )
    ]
    path_to_remove = inquirer.prompt(path_prompt).get("choice")
    print_blue_bold(Messages.REMOVING_PATH.format(path=path_to_remove))
    del config[section][path_to_remove]
    write_config(config)


def first_run_prompt() -> tuple[str | None, str | None]:
    """
    Ask what to manage, before anything has been backed up.
    :return: (path for a dotfiles repo, URL or path to set up this computer from). The first
             is None for a repo that's already on disk, the second for a first backup, and
             both for a full backup.
    """
    new_repo = " Just my dotfiles, in their own git repo"
    existing_repo = " Set up this computer from a dotfiles repo I already have"
    answers = inquirer.prompt(
        [
            inquirer.List(
                "choice",
                message=Fore.GREEN
                + Style.BRIGHT
                + Messages.CHOOSE_WHAT_TO_MANAGE
                + Fore.BLUE,
                choices=[
                    new_repo,
                    existing_repo,
                    " Everything: dotfiles, packages, fonts and app configs",
                ],
            )
        ]
    )
    if not answers:
        # Cancelled. Nothing is set up yet, so the next run asks again.
        sys.exit(1)
    default_path = get_default_dotfiles_path()
    if answers["choice"] == existing_repo:
        source = ""
        while not source:
            print_green_bold(Messages.ENTER_EXISTING_REPO)
            source = input().strip()
        if find_local_repo(source):
            return None, source
        print_green_bold(Messages.ENTER_CLONE_PATH.format(default_path=default_path))
        return input().strip() or default_path, source
    if answers["choice"] == new_repo:
        print_green_bold(
            Messages.ENTER_DOTFILES_REPO_PATH.format(default_path=default_path)
        )
        return input().strip() or default_path, None
    return None, None


def manage_prompt(
    dotfiles_path: str | None, backup_path: str, can_postpone: bool
) -> str | None:
    """
    Ask whether to manage only the dotfiles or everything.
    :return: The value for ConfigKeys.MANAGE, or None to decide later.
    """
    dotfiles = f" Just my dotfiles, in {dotfiles_path or 'their own git repo'}"
    everything = (
        f" Everything: dotfiles, packages, fonts and app configs, in {backup_path}"
    )
    print_yellow_bold(Messages.CHOICE_IS_SHARED)
    answers = inquirer.prompt(
        [
            inquirer.List(
                "choice",
                message=Fore.GREEN
                + Style.BRIGHT
                + (
                    Messages.CHOOSE_LOCATION
                    if can_postpone
                    else Messages.CHOOSE_WHAT_TO_MANAGE
                )
                + Fore.BLUE,
                choices=[
                    dotfiles,
                    everything,
                    " Decide later" if can_postpone else " Cancel",
                ],
            )
        ]
    )
    if not answers:
        sys.exit(1)
    return {dotfiles: MANAGE_DOTFILES, everything: MANAGE_EVERYTHING}.get(
        answers["choice"]
    )


def keep_dotfiles_prompt() -> bool | None:
    """
    Ask whether to keep backing up the dotfiles that aren't in the repo's config.
    :return: None to stop.
    """
    keep = " Use the repo's config, and keep backing these up too"
    only_repo = " Use only the repo's config"
    answers = inquirer.prompt(
        [
            inquirer.List(
                "choice",
                message=Fore.GREEN + Style.BRIGHT + Messages.CHOOSE_CONFIG + Fore.BLUE,
                choices=[keep, only_repo, " Stop"],
            )
        ]
    )
    return {keep: True, only_repo: False}.get(answers["choice"]) if answers else None


def action_prompt(choices: list[str]) -> str:
    """
    Prompt user for an action.
    """
    questions = [
        inquirer.List(
            "choice",
            message=Fore.GREEN + Style.BRIGHT + Messages.CHOOSE_ACTION + Fore.BLUE,
            choices=choices,
        ),
    ]

    answers = inquirer.prompt(questions)

    if answers:
        choice = answers.get("choice")
        if choice:
            return choice.strip().lower()

    raise ValueError(Messages.INVALID_CHOICE)


def main_menu_prompt():
    return action_prompt(
        [
            " Back up all",
            " Back up configs",
            " Back up dotfiles",
            " Back up fonts",
            " Back up packages",
            " Reinstall all",
            " Reinstall configs",
            " Reinstall dotfiles",
            " Reinstall fonts",
            " Reinstall packages",
            " Add path to config",
            " Remove path from config",
            " Change what to manage",
            " Edit config",
            " Destroy backup",
        ]
    )


def dotfiles_menu_prompt():
    """The menu for when only a dotfiles repo is managed."""
    return action_prompt(
        [
            " Back up dotfiles",
            " Sync dotfiles",
            " Reinstall dotfiles",
            " Add path to config",
            " Remove path from config",
            " Change what to manage",
            " Edit config",
        ]
    )
