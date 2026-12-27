"""
Dotfiles-only mode: work directly on one dotfiles repo, without a parent backup directory.
It's on when dotfiles_path is in the config, which --dots-repo sets.
"""

import filecmp
import json
import os
import shutil
import sys
from pathlib import Path

import git
from colorama import Fore

from .auto_backup import prepare_auto_backup
from .auto_backup_menu import automatic_backups_menu
from .backup import backup_dotfiles
from .config import (
    MANAGE_DOTFILES_ONLY,
    ConfigKeys,
    config_repo_path,
    edit_config,
    get_backup_path,
    get_config,
    get_config_path,
    get_default_backup_path,
    get_default_config,
    get_default_dotfiles_path,
    managed_dotfiles_path,
    write_config,
)
from .git_wrapper import (
    commit_and_push_without_asking,
    create_gitignore,
    git_add_all_commit_push,
    git_set_remote,
    safe_git_init,
)
from .messages import Messages
from .printing import (
    print_green_bold,
    print_list_pretty,
    print_path_blue,
    print_path_yellow,
    print_red_bold,
    print_yellow_bold,
    prompt_yes_no,
)
from .prompts import (
    add_to_config_prompt,
    dotfiles_menu_prompt,
    git_url_prompt,
    keep_dotfiles_prompt,
    manage_prompt,
    remove_from_config_prompt,
)
from .reinstall import reinstall_dotfiles
from .state import acquire_lock, locked
from .sync import (
    change_ai_tool,
    last_synced_config,
    record_matching_files,
    record_repo_config,
    sync_dotfiles,
)
from .utils import (
    check_if_path_is_valid_dir,
    contract_home,
    expand_to_abs_path,
    find_local_repo,
    get_abs_path_subfiles,
    installed_path,
    safe_mkdir,
    to_repo_path,
)


def dotfiles_only_here(config: dict, repo_config: dict) -> list[str]:
    """Dotfiles on this machine that its config backs up, and the repo's config doesn't."""
    in_repo = {Path(entry) for entry in repo_config[ConfigKeys.DOTFILES]}
    return [
        entry
        for entry in config[ConfigKeys.DOTFILES]
        if in_repo.isdisjoint([Path(entry), *Path(entry).parents])
        and os.path.lexists(os.path.join(os.path.expanduser("~"), entry))
    ]


def print_dotfiles(message: str, entries: list[str]) -> None:
    home = os.path.expanduser("~")
    print_yellow_bold(message)
    print_list_pretty(
        [contract_home(os.path.join(home, entry)) for entry in entries],
        color=Fore.YELLOW,
    )


def ignore_rules(config: dict) -> list[str]:
    """
    The .gitignore rules that apply to the dotfiles. In a full backup, that includes the ones
    of the parent repo, unless the dotfiles have their own repo in it.
    """
    rules = list(config.get(ConfigKeys.DOTFILES_GITIGNORE, []))
    dotfiles = os.path.join(get_backup_path(config), "dotfiles")
    if managed_dotfiles_path(config) or os.path.exists(os.path.join(dotfiles, ".git")):
        return rules
    for rule in config.get(
        ConfigKeys.ROOT_GITIGNORE, config.get(ConfigKeys.DEFAULT_GITIGNORE, [])
    ):
        in_dotfiles = rule.removeprefix("/").removeprefix("dotfiles/")
        if in_dotfiles != rule.removeprefix("/"):
            # A rule without another slash would match in every folder
            if "/" not in in_dotfiles.rstrip("/") and in_dotfiles not in rules:
                in_dotfiles = "/" + in_dotfiles
        elif "/" in rule.rstrip("/") and not rule.startswith("**/"):
            continue  # Only matches outside of the dotfiles folder
        if in_dotfiles not in rules:
            rules.append(in_dotfiles)
    return rules


def add_missing_settings(config: dict, other: dict) -> None:
    """Add the dotfiles and .gitignore rules that are only in the other config."""
    for entry, options in other[ConfigKeys.DOTFILES].items():
        config[ConfigKeys.DOTFILES].setdefault(entry, options)
    rules = config.setdefault(ConfigKeys.DOTFILES_GITIGNORE, [])
    rules += [
        rule
        for rule in other.get(ConfigKeys.DOTFILES_GITIGNORE, [])
        if rule not in rules
    ]


def load_repo_config(repo_config_path: str) -> dict | None:
    """Read the config in the repo, or print why it can't be used."""
    try:
        config = json.loads(Path(repo_config_path).read_text())
    except json.JSONDecodeError:
        print_red_bold(Messages.INVALID_CONFIG_SYNTAX.format(path=repo_config_path))
        return None
    if (
        not isinstance(config, dict)
        or ConfigKeys.LOWEST_SUPPORTED_VERSION not in config
        or ConfigKeys.DOTFILES not in config
    ):
        print_red_bold(Messages.REPO_CONFIG_NOT_SUPPORTED.format(path=repo_config_path))
        return None
    return config


def save_repo_config(repo_config_path: str, config: dict) -> None:
    """
    Install the repo's config, with the changes that were made to it for this machine. It's
    identical to the repo's file if there are none, so that they count as being in sync.
    """
    if config != json.loads(Path(repo_config_path).read_text()):
        write_config(config, formatting_from=repo_config_path)
    elif not os.path.samefile(repo_config_path, get_config_path()):
        shutil.copyfile(repo_config_path, get_config_path())


def use_repo_config(dotfiles_path: str, dry_run: bool) -> None:
    """
    Replace the config with the repo's. If it isn't the default config, save a copy, and ask
    whether to keep the dotfiles that are only in this one.
    """
    repo_config_path = os.path.join(dotfiles_path, config_repo_path())
    repo_config = load_repo_config(repo_config_path)
    if repo_config is None:
        sys.exit(1)
    if dry_run:
        # Any preview would be of the dotfiles in the wrong config
        print_path_yellow(Messages.DRY_RUN_REPO_CONFIG, repo_config_path)

    config = get_config()
    is_default = config == get_default_config()
    only_here = [] if is_default else dotfiles_only_here(config, repo_config)
    if only_here:
        print_dotfiles(Messages.DOTFILES_ONLY_HERE, only_here)
    if dry_run:
        sys.exit()

    if not is_default:
        keep = True
        if only_here:
            keep = keep_dotfiles_prompt() if sys.stdin.isatty() else None
        if keep is None:
            print_red_bold(Messages.CONFIG_NOT_CHANGED)
            sys.exit(1)
        # Always keep the .gitignore rules. Without them, private files could be committed.
        add_missing_settings(
            repo_config,
            {
                ConfigKeys.DOTFILES: {
                    entry: config[ConfigKeys.DOTFILES][entry]
                    for entry in only_here
                    if keep
                },
                ConfigKeys.DOTFILES_GITIGNORE: ignore_rules(config),
            },
        )
        old_config_path = get_config_path() + ".bak"
        number = 1
        while os.path.exists(old_config_path):
            number += 1
            old_config_path = f"{get_config_path()}.bak{number}"
        shutil.copy2(get_config_path(), old_config_path)
        print_path_yellow(Messages.SAVED_OLD_CONFIG, old_config_path)

    print_path_blue(Messages.USING_REPO_CONFIG, repo_config_path)
    # An older record would make merge_repo_config() drop what was kept above, if it has been
    # in the repo's config before.
    record_repo_config(dotfiles_path)
    save_repo_config(repo_config_path, repo_config)


def set_dotfiles_path(
    new_path: str, remote: str | None, dry_run: bool, replace_config: bool = False
) -> str:
    """
    Turn on dotfiles-only mode for this directory. Clones the remote if there's nothing there.
    :param replace_config: Use the config in the repo, even if this machine's isn't the default.
    :return: Absolute path of the dotfiles repo.
    """
    dotfiles_path = expand_to_abs_path(new_path)
    if not check_if_path_is_valid_dir(dotfiles_path):
        sys.exit(1)

    if not os.path.isdir(dotfiles_path) or not os.listdir(dotfiles_path):
        if dry_run:
            message = Messages.DRY_RUN_CLONE if remote else Messages.DRY_RUN_CREATE
            print_yellow_bold(message.format(url=remote, path=dotfiles_path))
            sys.exit()
        if remote:
            print_path_yellow(Messages.CLONING, dotfiles_path)
            try:
                git.Repo.clone_from(remote, dotfiles_path)
            except git.GitCommandError as err:
                print_red_bold(
                    Messages.CLONE_FAILED.format(url=remote, error=err.stderr.strip())
                )
                sys.exit(1)
        else:
            safe_mkdir(dotfiles_path)
            print_path_blue(Messages.CREATED_DIRECTORY, dotfiles_path)

    # On a new machine, the config in the repo is the one to use
    repo_config = os.path.join(dotfiles_path, config_repo_path())
    if os.path.isfile(repo_config) and (
        replace_config or get_config() == get_default_config()
    ):
        use_repo_config(dotfiles_path, dry_run)

    if dry_run:
        return dotfiles_path

    config = get_config()
    config[ConfigKeys.DOTFILES_PATH] = contract_home(dotfiles_path)
    # Unused from now on. Keep any other path, because there may be a full backup there.
    if config.get(ConfigKeys.BACKUP_PATH) == contract_home(get_default_backup_path()):
        del config[ConfigKeys.BACKUP_PATH]
    if ConfigKeys.BACKUP_PATH in config or ConfigKeys.MANAGE in config:
        config[ConfigKeys.MANAGE] = MANAGE_DOTFILES_ONLY
    # .gitignore is generated from the config, so keep the rules that are already in it
    gitignore = Path(dotfiles_path) / ".gitignore"
    if gitignore.is_file():
        rules = config.setdefault(ConfigKeys.DOTFILES_GITIGNORE, [])
        rules += [
            line
            for line in gitignore.read_text().splitlines()
            if line.strip() and line not in rules
        ]
    write_config(config)
    print_path_blue(Messages.ONLY_MANAGING_DOTFILES, dotfiles_path)
    return dotfiles_path


def set_managed(choice: str, dry_run: bool = False) -> bool:
    """
    Save whether to manage only the dotfiles repo or a full backup.
    :return: True if the dotfiles are in another clone now, which should be synced first.
    """
    config = get_config()
    old_clone = dotfiles_location(config)
    config[ConfigKeys.MANAGE] = choice
    if dry_run:
        print_path_yellow(Messages.DRY_RUN_CONFIG, get_config_path())
    else:
        write_config(config)
        if choice == MANAGE_DOTFILES_ONLY:
            print_path_blue(
                Messages.ONLY_MANAGING_DOTFILES, config[ConfigKeys.DOTFILES_PATH]
            )
        else:
            print_path_blue(Messages.NOW_MANAGING_ALL, get_backup_path(config))
    return should_sync_after_switch(old_clone, dotfiles_location(config))


def dotfiles_location(config: dict) -> str:
    dotfiles_path = managed_dotfiles_path(config)
    if dotfiles_path:
        return expand_to_abs_path(dotfiles_path)
    return os.path.join(get_backup_path(config), "dotfiles")


def should_sync_after_switch(old_clone: str, new_clone: str) -> bool:
    if old_clone == new_clone or not os.path.exists(os.path.join(new_clone, ".git")):
        return False
    print_yellow_bold(Messages.SYNC_AFTER_SWITCH.format(path=contract_home(new_clone)))
    return True


def change_managed(can_postpone: bool = False) -> bool:
    """
    Ask whether to manage only the dotfiles repo or a full backup, and save the choice.
    :return: True if the dotfiles are in another clone now, which should be synced first.
    """
    config = get_config()
    dotfiles_path = config.get(ConfigKeys.DOTFILES_PATH)
    choice = manage_prompt(
        dotfiles_path, contract_home(get_backup_path(config)), can_postpone
    )
    if choice is None:
        return False
    if choice == MANAGE_DOTFILES_ONLY and not dotfiles_path:
        default_path = get_default_dotfiles_path()
        print_green_bold(
            Messages.ENTER_DOTFILES_REPO_PATH.format(default_path=default_path)
        )
        set_dotfiles_path(input().strip() or default_path, None, dry_run=False)
        return should_sync_after_switch(
            dotfiles_location(config), dotfiles_location(get_config())
        )
    return set_managed(choice)


def warn_if_not_up_to_date(dotfiles_path: str) -> None:
    repo = git.Repo(dotfiles_path)
    try:
        repo.remotes.origin.fetch()
        behind = repo.git.rev_list("--count", "HEAD..@{upstream}") != "0"
    except git.GitCommandError:
        behind = False  # Offline, or no upstream branch
    if behind or repo.is_dirty(untracked_files=True):
        print_yellow_bold(Messages.CLONE_NOT_UP_TO_DATE.format(path=dotfiles_path))


def set_up_restore(new_path: str | None, source: str, dry_run: bool) -> str:
    """
    Get the dotfiles repo on a new machine, and use its config. Can be run again if it was
    interrupted.
    :param new_path: Where to clone the repo.
    :param source: URL or path of the repo. A repo on disk is used where it is, unless there's
                   a new_path.
    :return: Absolute path of the dotfiles repo.
    """
    local_path = expand_to_abs_path(source)
    if os.path.isdir(local_path):
        try:
            git.Repo(local_path)
        except git.InvalidGitRepositoryError:
            print_red_bold(Messages.NOT_A_GIT_REPO.format(path=local_path))
            sys.exit(1)
        source = local_path
    dotfiles_path = expand_to_abs_path(
        new_path or find_local_repo(source) or get_default_dotfiles_path()
    )
    current_path = get_config().get(ConfigKeys.DOTFILES_PATH)
    if current_path and expand_to_abs_path(current_path) != dotfiles_path:
        print_red_bold(Messages.ALREADY_SET_UP.format(path=current_path))
        sys.exit(1)

    if (
        dotfiles_path != source
        and os.path.isdir(dotfiles_path)
        and os.listdir(dotfiles_path)
    ):
        try:
            urls = [
                remote.url
                for remote in git.Repo(dotfiles_path).remotes
                if remote.name == "origin"
            ]
        except git.InvalidGitRepositoryError:
            urls = []
        if source not in urls:
            print_red_bold(Messages.NOT_A_CLONE.format(path=dotfiles_path, url=source))
            sys.exit(1)
        if not dry_run:
            warn_if_not_up_to_date(dotfiles_path)

    set_dotfiles_path(dotfiles_path, source, dry_run, replace_config=not current_path)
    if not os.path.isfile(os.path.join(dotfiles_path, config_repo_path())):
        print_yellow_bold(Messages.NO_CONFIG_IN_REPO)
    return dotfiles_path


def files_to_replace(dotfiles_path: str, home: str) -> list[str]:
    """Installed files that are different from the repo's."""
    different = set()
    for entry in get_config()[ConfigKeys.DOTFILES]:
        source = os.path.join(dotfiles_path, to_repo_path(entry))
        files = [source] if os.path.isfile(source) else get_abs_path_subfiles(source)
        for file in files:
            dest = installed_path(os.path.relpath(file, dotfiles_path), home)
            # dotfiles_path is only in the installed config, so it's always different
            if not os.path.isfile(dest) or os.path.realpath(dest) == os.path.realpath(
                get_config_path()
            ):
                continue
            try:
                same = filecmp.cmp(file, dest, shallow=False)
            except OSError:
                same = False
            if not same:
                different.add(dest)
    return sorted(different)


def restore_from_repo(dotfiles_path: str, dry_run: bool, verbose: bool) -> int:
    different = files_to_replace(dotfiles_path, os.path.expanduser("~"))
    if different:
        print_yellow_bold(Messages.FILES_DIFFERENT_FROM_REPO)
        print_list_pretty(different)
        may_replace = dry_run or (
            sys.stdin.isatty()
            and prompt_yes_no(Messages.CONFIRM_REPLACE_FILES, Fore.RED, invert=True)
        )
        if not may_replace:
            print_red_bold(Messages.NOTHING_INSTALLED)
            return 1
    reinstall(dotfiles_path, dry_run, verbose)
    return 0


def exit_if_backed_up_folder_contains(dotfiles_path: str) -> None:
    """A folder can't be copied into itself."""
    repo = Path(dotfiles_path).resolve()
    for entry in get_config()[ConfigKeys.DOTFILES]:
        source = Path(os.path.expanduser("~"), entry).resolve()
        if source == repo or source in repo.parents:
            print_red_bold(
                Messages.FOLDER_CONTAINS_REPO.format(entry=entry, path=dotfiles_path)
            )
            sys.exit(1)


def back_up_in_place(dotfiles_path: str, dry_run: bool, verbose: bool) -> None:
    """
    Update the repo's copy of every dotfile in the config. Unlike a backup to a parent
    directory, this never touches other files in the repo, or dotfiles that were skipped or
    don't exist on this machine.
    """
    exit_if_backed_up_folder_contains(dotfiles_path)
    backup_dotfiles(
        dotfiles_path, dry_run=dry_run, verbose=verbose, skip=True, replace_all=False
    )


def back_up(
    dotfiles_path: str, remote: str | None, dry_run: bool, verbose: bool
) -> None:
    if dry_run:
        back_up_in_place(dotfiles_path, dry_run, verbose)
        git_add_all_commit_push(None, dry_run=True)
        return
    repo, is_new = safe_git_init(dotfiles_path)
    if is_new and not remote:
        git_url_prompt(repo)
    create_gitignore(dotfiles_path, ConfigKeys.DOTFILES_GITIGNORE)
    back_up_in_place(dotfiles_path, dry_run, verbose)
    git_add_all_commit_push(repo)
    record_matching_files(dotfiles_path, os.path.expanduser("~"))


def auto_back_up(dotfiles_path: str, dry_run: bool, verbose: bool) -> int:
    """
    Back up without asking anything.
    :return: Exit code
    """
    settings = prepare_auto_backup(dotfiles_path, dotfiles_path)
    if dry_run:
        back_up(dotfiles_path, None, dry_run, verbose)
        return 0
    create_gitignore(dotfiles_path, ConfigKeys.DOTFILES_GITIGNORE)
    back_up_in_place(dotfiles_path, dry_run, verbose)
    succeeded = commit_and_push_without_asking(git.Repo(dotfiles_path), settings.push)
    # Even if the push failed. Otherwise, the next backup would find changes in the repo that
    # it doesn't know are from here.
    record_matching_files(dotfiles_path, os.path.expanduser("~"))
    return 0 if succeeded else 1


def merge_repo_config(dotfiles_path: str) -> bool:
    """
    Install the repo's config, and keep what's only in this machine's: dotfiles_path, and the
    dotfiles and .gitignore rules that aren't in the repo yet. If they were there at the last
    sync, they've been removed from the repo since then, so they're removed here too.
    :return: False if the repo's config can't be used.
    """
    repo_config_path = os.path.join(dotfiles_path, config_repo_path())
    if not os.path.isfile(repo_config_path):
        return False  # It's in the config with another spelling of its path
    merged = load_repo_config(repo_config_path)
    if merged is None:
        return False
    config = get_config()
    last_synced = last_synced_config(dotfiles_path)
    add_missing_settings(
        merged,
        {
            ConfigKeys.DOTFILES: {
                entry: options
                for entry, options in config[ConfigKeys.DOTFILES].items()
                if entry not in last_synced.get(ConfigKeys.DOTFILES, {})
            },
            ConfigKeys.DOTFILES_GITIGNORE: [
                rule
                for rule in config.get(ConfigKeys.DOTFILES_GITIGNORE, [])
                if rule not in last_synced.get(ConfigKeys.DOTFILES_GITIGNORE, [])
            ],
        },
    )
    merged[ConfigKeys.DOTFILES_PATH] = config.get(
        ConfigKeys.DOTFILES_PATH
    ) or contract_home(dotfiles_path)
    if ConfigKeys.MANAGE in config:
        merged[ConfigKeys.MANAGE] = config[ConfigKeys.MANAGE]
    save_repo_config(repo_config_path, merged)
    return True


def reinstall(dotfiles_path: str, dry_run: bool, verbose: bool) -> None:
    home = os.path.expanduser("~")
    # The config comes last, and in one step. If the installation is interrupted, this
    # machine's config is still complete.
    has_config = reinstall_dotfiles(
        dotfiles_path,
        home_path=home,
        dry_run=dry_run,
        verbose=verbose,
        skip=get_config_path(),
    )
    if dry_run:
        return
    merged = has_config and merge_repo_config(dotfiles_path)
    record_matching_files(dotfiles_path, home)
    if merged:
        record_repo_config(dotfiles_path)


def offer_sync(dotfiles_path: str) -> bool:
    """After restoring, ask to add the dotfiles that the repo's config doesn't have yet."""
    repo_config = Path(dotfiles_path, config_repo_path())
    if not repo_config.is_file():
        return False
    in_repo = load_repo_config(str(repo_config))
    only_here = dotfiles_only_here(get_config(), in_repo) if in_repo else []
    if not only_here:
        return False
    print_dotfiles(Messages.NOT_IN_REPO_YET, only_here)
    if sys.stdin.isatty() and prompt_yes_no(Messages.CONFIRM_SYNC, Fore.GREEN):
        return True
    print_yellow_bold(Messages.SYNC_LATER)
    return False


def keep_dotfiles_path(value: str | None) -> None:
    """The repo's config may not have dotfiles_path yet, and syncing can replace ours."""
    if value and os.path.exists(get_config_path()):
        config = get_config()
        if config.get(ConfigKeys.DOTFILES_PATH) != value:
            config[ConfigKeys.DOTFILES_PATH] = value
            write_config(config)


def run_dotfiles_only(
    dotfiles_path: str,
    action: str | None,
    remote: str | None = None,
    dry_run: bool = False,
    verbose: bool = False,
    ai_tool: str | bool | None = None,
) -> int:
    """
    :param action: "back up", "auto back up", "reinstall", "restore" or "sync". Shows a menu if it's None.
    :return: Exit code
    """
    if not os.path.isdir(dotfiles_path):
        print_red_bold(Messages.DOTFILES_REPO_MISSING.format(path=dotfiles_path))
        return 1

    if remote and dry_run:
        print_path_yellow(Messages.DRY_RUN_SET_REMOTE, remote)
    elif remote:
        with locked():
            repo, _ = safe_git_init(dotfiles_path)
            if remote not in [r.url for r in repo.remotes if r.name == "origin"]:
                git_set_remote(repo, remote)

    if action is None:
        choice = dotfiles_menu_prompt()
        if choice == "automatic backups":
            return automatic_backups_menu(
                dotfiles_path,
                dotfiles_path,
                lambda: back_up(dotfiles_path, remote, dry_run, verbose),
                dry_run,
            )
        if choice != "edit config" and not dry_run:
            acquire_lock()
        config_actions = {
            "add path to config": add_to_config_prompt,
            "remove path from config": remove_from_config_prompt,
            "change what to manage": change_managed,
            "change ai tool": change_ai_tool,
            "edit config": edit_config,
        }
        if choice in config_actions and dry_run:
            print_path_yellow(Messages.DRY_RUN_CONFIG, get_config_path())
            return 0
        if choice in config_actions:
            config_actions[choice]()
            return 0
        action = choice.removesuffix(" dotfiles")

    saved_path = get_config().get(ConfigKeys.DOTFILES_PATH)
    exit_code = 0
    if action == "back up":
        back_up(dotfiles_path, remote, dry_run, verbose)
    elif action == "auto back up":
        exit_code = auto_back_up(dotfiles_path, dry_run, verbose)
    elif action == "reinstall":
        reinstall(dotfiles_path, dry_run, verbose)
    elif action == "restore":
        exit_code = restore_from_repo(dotfiles_path, dry_run, verbose)
    elif action == "sync":
        exit_code = sync_dotfiles(
            dotfiles_path,
            home=os.path.expanduser("~"),
            dry_run=dry_run,
            ai_tool=ai_tool,
        )
    if not dry_run:
        keep_dotfiles_path(saved_path)
        if action == "restore" and not exit_code and offer_sync(dotfiles_path):
            return run_dotfiles_only(dotfiles_path, "sync", ai_tool=ai_tool)
    return exit_code or 0
