import os
import readline  # noqa: F401 - imported to support arrow key navigation during input
import sys

import inquirer
from colorama import Fore, Style

from .ai import describe_tool
from .auto_backup import describe_schedule
from .config import (
    MANAGE_ALL,
    MANAGE_DOTFILES_ONLY,
    ConfigKeys,
    add_dot_path_to_config,
    get_backup_path,
    get_config,
    get_config_path,
    get_default_dotfiles_path,
    write_config,
)
from .git_wrapper import git_set_remote
from .messages import Messages
from .printing import (
    print_blue_bold,
    print_green_bold,
    print_path_blue,
    print_path_red,
    print_red_bold,
    print_yellow_bold,
    prompt_yes_no,
)
from .utils import (
    check_if_path_is_valid_dir,
    contract_home,
    expand_to_abs_path,
    find_local_repo,
    is_inside,
    move_directory,
)


def ask(questions: list) -> dict:
    """Show a menu. Exits on Ctrl-C, after inquirer has said that it was cancelled."""
    answers = inquirer.prompt(questions)
    if not answers:
        sys.exit(1)
    return answers


def move_backup_prompt(config: dict) -> None:
    """Ask where to move the backup. Moves all of it, including any git repos in it."""
    source = get_backup_path(config)
    if not os.path.isdir(source):
        print_red_bold(Messages.NO_BACKUP_TO_MOVE.format(path=source))
        sys.exit(1)
    # A backup_path that also has other things in it
    for path in (os.path.expanduser("~"), get_config_path()):
        if is_inside(path, source):
            print_red_bold(Messages.NOT_MOVING_HOME.format(path=source))
            sys.exit(1)

    while True:
        print_green_bold(Messages.ENTER_BACKUP_PATH)
        new_path = input().strip()
        if not new_path:
            return
        dest = expand_to_abs_path(new_path)
        if not check_if_path_is_valid_dir(dest):
            continue
        if is_inside(dest, source):
            print_path_red(Messages.CANNOT_MOVE_INTO_ITSELF, dest)
        elif os.path.lexists(dest) and (not os.path.isdir(dest) or os.listdir(dest)):
            print_path_red(Messages.MOVE_NEEDS_EMPTY_DIRECTORY, dest)
        else:
            break

    question = Messages.CONFIRM_MOVE_BACKUP.format(source=source, dest=dest)
    if not prompt_yes_no(question, Fore.YELLOW):
        return
    dotfiles_path = config.get(ConfigKeys.DOTFILES_PATH)
    if dotfiles_path and is_inside(expand_to_abs_path(dotfiles_path), source):
        inside = os.path.relpath(
            os.path.realpath(expand_to_abs_path(dotfiles_path)),
            os.path.realpath(source),
        )
        config[ConfigKeys.DOTFILES_PATH] = contract_home(os.path.join(dest, inside))
    try:
        move_directory(source, dest)
    except OSError as err:  # Includes shutil.Error
        print_red_bold(Messages.MOVE_FAILED.format(error=err))
        sys.exit(1)
    config[ConfigKeys.BACKUP_PATH] = contract_home(dest)
    write_config(config)
    print_path_blue(Messages.MOVED_BACKUP, dest)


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

    section = ask(add_prompt)["choice"].strip().lower()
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
    section = ask(section_prompt)["choice"].strip().lower()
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
    path_to_remove = ask(path_prompt)["choice"]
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
    answers = ask(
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
                    " All: dotfiles, packages, fonts and app configs",
                ],
            )
        ]
    )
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
    all_choice = f" All: dotfiles, packages, fonts and app configs, in {backup_path}"
    print_yellow_bold(Messages.CHOICE_IS_SHARED)
    answers = ask(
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
                    all_choice,
                    " Decide later" if can_postpone else " Cancel",
                ],
            )
        ]
    )
    return {dotfiles: MANAGE_DOTFILES_ONLY, all_choice: MANAGE_ALL}.get(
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


def menu_descriptions() -> dict[str, str]:
    """What to show next to the choices that are in both menus."""
    ai_tool = describe_tool(get_config().get(ConfigKeys.AI_TOOL))
    return {
        " Back up dotfiles": Messages.DESCRIBE_BACK_UP,
        " Sync dotfiles": Messages.DESCRIBE_SYNC,
        " Reinstall dotfiles": Messages.DESCRIBE_REINSTALL,
        " Automatic backups": Messages.DESCRIBE_AUTO_BACKUPS.format(
            state=describe_schedule()
        ),
        " Change AI tool": Messages.DESCRIBE_AI_TOOL.format(tool=ai_tool),
    }


def action_prompt(
    choices: list[str], descriptions: dict[str, str] | None = None
) -> str:
    """
    Prompt user for an action.
    :param descriptions: Shown next to the choices.
    """
    descriptions = descriptions or {}
    width = max(len(choice) for choice in choices)
    labels = [
        f"{choice:<{width}}   {descriptions[choice]}"
        if choice in descriptions
        else choice
        for choice in choices
    ]
    questions = [
        inquirer.List(
            "choice",
            message=Fore.GREEN + Style.BRIGHT + Messages.CHOOSE_ACTION + Fore.BLUE,
            choices=list(zip(labels, choices, strict=True)),
        ),
    ]

    return ask(questions)["choice"].strip().lower()


def main_menu_prompt():
    return action_prompt(
        [
            " Back up all",
            " Back up configs",
            " Back up dotfiles",
            " Back up fonts",
            " Back up packages",
            " Sync dotfiles",
            " Reinstall all",
            " Reinstall configs",
            " Reinstall dotfiles",
            " Reinstall fonts",
            " Reinstall packages",
            " Automatic backups",
            " Add path to config",
            " Remove path from config",
            " Change what to manage",
            " Change AI tool",
            " Edit config",
            " Move backup",
            " Destroy backup",
        ],
        descriptions={
            " Back up all": Messages.DESCRIBE_BACK_UP_ALL,
            " Reinstall all": Messages.DESCRIBE_REINSTALL_ALL,
            **menu_descriptions(),
        },
    )


def dotfiles_menu_prompt():
    """The menu for when only a dotfiles repo is managed."""
    return action_prompt(
        [
            " Back up dotfiles",
            " Sync dotfiles",
            " Reinstall dotfiles",
            " Automatic backups",
            " Add path to config",
            " Remove path from config",
            " Change what to manage",
            " Change AI tool",
            " Edit config",
        ],
        descriptions=menu_descriptions(),
    )
