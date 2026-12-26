import os
import sys
from pathlib import Path

import click
import git
from colorama import Fore

from .ai import TOOLS
from .auto_backup import prepare_auto_backup, start_log_entry, update_schedule
from .backup import (
    backup_all,
    backup_configs,
    backup_dotfiles,
    backup_fonts,
    backup_packages,
)
from .config import (
    ConfigKeys,
    add_dot_path_to_config,
    check_insecure_config_permissions,
    check_managed,
    delete_config_file,
    edit_config,
    get_backup_path,
    get_config,
    get_config_path,
    managed_dotfiles_path,
    move_paths_to_top,
    safe_create_config,
    write_config,
)
from .dotfiles_only import (
    change_managed,
    run_dotfiles_only,
    set_dotfiles_path,
    set_up_restore,
)
from .git_wrapper import (
    commit_and_push_without_asking,
    create_gitignore,
    git_add_all_commit_push,
    git_set_remote,
    handle_separate_git_dir_in_dotfiles,
    safe_git_init,
)
from .messages import Messages
from .printing import (
    print_path_blue,
    print_path_yellow,
    print_red_bold,
    print_version_info,
    print_yellow_bold,
    prompt_yes_no,
    splash_screen,
)
from .prompts import (
    add_to_config_prompt,
    first_run_prompt,
    git_url_prompt,
    main_menu_prompt,
    path_update_prompt,
    remove_from_config_prompt,
)
from .reinstall import (
    reinstall_all,
    reinstall_configs,
    reinstall_dotfiles,
    reinstall_fonts,
    reinstall_packages,
)
from .sync import record_matching_files, sync_dotfiles
from .upgrade import check_if_config_upgrade_needed
from .utils import (
    check_if_path_is_valid_dir,
    copy_error_summary,
    destroy_backup_dir,
    expand_to_abs_path,
    mkdir_warn_overwrite,
)

# The order matches the parameters of backup_all() and reinstall_all()
SECTIONS = ("dotfiles", "packages", "fonts", "configs")


def section_paths(backup_home_path: str, target: str) -> list[str]:
    """Get the backup directories of a section, or of every section for "all"."""
    sections = SECTIONS if target == "all" else (target,)
    return [os.path.join(backup_home_path, section) for section in sections]


def back_up(target: str, backup_home_path: str, **options):
    """Back up a section, or "all"."""
    functions = {
        "all": backup_all,
        "dotfiles": backup_dotfiles,
        "configs": backup_configs,
        "packages": backup_packages,
        "fonts": backup_fonts,
    }
    functions[target](*section_paths(backup_home_path, target), **options)


def reinstall(target: str, backup_home_path: str, **options):
    """Reinstall a section, or "all"."""
    functions = {
        "all": reinstall_all,
        "dotfiles": reinstall_dotfiles,
        "configs": reinstall_configs,
        "packages": reinstall_packages,
        "fonts": reinstall_fonts,
    }
    functions[target](*section_paths(backup_home_path, target), **options)


def run_from_flag(
    action: str, target: str, backup_home_path: str, repo, dry_run: bool, verbose: bool
):
    """Do what a command line flag asked for, without prompting to overwrite backups."""
    if action == "reinstall":
        reinstall(target, backup_home_path, dry_run=dry_run, verbose=verbose)
        return
    back_up(target, backup_home_path, dry_run=dry_run, verbose=verbose, skip=True)
    if target == "dotfiles":
        # The reason that dotfiles/.git is special cased, and none of the others are is because maintaining a separate git repo for dotfiles is a common use case.
        handle_separate_git_dir_in_dotfiles(
            os.path.join(backup_home_path, "dotfiles"), dry_run
        )
    git_add_all_commit_push(repo, dry_run=dry_run)


def run_auto_backup(backup_home_path: str, dry_run: bool, verbose: bool) -> int:
    """
    Back up everything without asking anything.
    :return: Exit code
    """
    dotfiles_path = os.path.join(backup_home_path, "dotfiles")
    settings = prepare_auto_backup(backup_home_path, dotfiles_path)
    if dry_run:
        repo = find_backup_repo(backup_home_path, None)
        run_from_flag("back up", "all", backup_home_path, repo, dry_run, verbose)
        return 0

    repo = set_up_backup_repo(backup_home_path, None)
    back_up("all", backup_home_path, dry_run=dry_run, verbose=verbose, skip=True)
    succeeded = True
    if os.path.exists(os.path.join(dotfiles_path, ".git")):
        # The parent repo can only commit the changes if they're committed here first
        succeeded = commit_and_push_without_asking(
            git.Repo(dotfiles_path), settings.push
        )
    succeeded = commit_and_push_without_asking(repo, settings.push) and succeeded
    # Even if a push failed. Otherwise, the next backup would find changes in the repo that
    # it doesn't know are from here.
    record_matching_files(dotfiles_path, os.path.expanduser("~"))
    return 0 if succeeded else 1


def run_from_menu(
    action: str, target: str, backup_home_path: str, repo, dry_run: bool, verbose: bool
):
    """Do what was selected in the main menu."""
    if action == "back up":
        back_up(target, backup_home_path, dry_run=dry_run, verbose=verbose)
        if target in ("all", "dotfiles"):
            handle_separate_git_dir_in_dotfiles(
                os.path.join(backup_home_path, "dotfiles"), dry_run
            )
        git_add_all_commit_push(repo, dry_run=dry_run)
    elif action == "reinstall":
        reinstall(target, backup_home_path, dry_run=dry_run, verbose=verbose)
    elif target in ("config", "manage") and dry_run:
        print_path_yellow(Messages.DRY_RUN_CONFIG, get_config_path())
    elif target == "manage":
        change_managed()
    elif target == "config":
        config_actions = {
            "edit": edit_config,
            "add path to": add_to_config_prompt,
            "remove path from": remove_from_config_prompt,
        }
        config_actions[action]()
    elif action == "destroy":
        confirm_destroy_backup(backup_home_path, dry_run)


def refuse_to_destroy_dotfiles_repo(backup_home_path: str):
    """Exit if the repo in dotfiles_path is in the backup directory, as it is by default."""
    dotfiles_path = get_config().get(ConfigKeys.DOTFILES_PATH)
    if not dotfiles_path:
        return
    repo = Path(expand_to_abs_path(dotfiles_path)).resolve()
    if repo.exists() and repo.is_relative_to(Path(backup_home_path).resolve()):
        print_red_bold(Messages.NOT_DELETING_DOTFILES_REPO.format(path=dotfiles_path))
        sys.exit(1)


def confirm_destroy_backup(backup_home_path: str, dry_run: bool):
    """Delete the backup directory if the user agrees."""
    refuse_to_destroy_dotfiles_repo(backup_home_path)
    if dry_run:
        print_path_yellow(Messages.DRY_RUN_DESTROY_BACKUP, backup_home_path)
    elif prompt_yes_no(
        Messages.CONFIRM_ERASE_BACKUP_DIR.format(path=backup_home_path), Fore.RED
    ):
        destroy_backup_dir(backup_home_path)
    else:
        print_red_bold(Messages.NOT_DELETING_BACKUP_DIR)


def set_backup_path(backup_config: dict, new_path: str, dry_run: bool):
    """Save a new backup path in the config. Exits if it's a file."""
    abs_path = os.path.abspath(new_path)

    if not check_if_path_is_valid_dir(abs_path):
        sys.exit(1)

    backup_config[ConfigKeys.BACKUP_PATH] = abs_path
    if dry_run:
        # The rest of the run still uses the new path, from backup_config
        print_path_yellow(Messages.DRY_RUN_CONFIG, get_config_path())
        return
    print_path_blue(Messages.UPDATING_BACKUP_PATH, abs_path)
    write_config(backup_config)


def set_up_backup_repo(backup_home_path: str, remote: str | None):
    """Create the backup directory, and set up git in it."""
    mkdir_warn_overwrite(backup_home_path)
    repo, new_git_repo_created = safe_git_init(backup_home_path)
    create_gitignore(backup_home_path, ConfigKeys.ROOT_GITIGNORE)

    # Prompt user for remote URL if needed
    if new_git_repo_created and not remote:
        git_url_prompt(repo)

    # Set remote URL from CLI arg
    if remote:
        git_set_remote(repo, remote)

    create_gitignore(
        os.path.join(backup_home_path, "dotfiles"), ConfigKeys.DOTFILES_GITIGNORE
    )
    return repo


def find_backup_repo(backup_home_path: str, remote: str | None) -> git.Repo | None:
    """Get the backup repo for a dry run, without setting anything up."""
    if remote:
        print_path_yellow(Messages.DRY_RUN_SET_REMOTE, remote)
    if os.path.isdir(os.path.join(backup_home_path, ".git")):
        return git.Repo(backup_home_path)
    print_path_yellow(Messages.DRY_RUN_NEW_REPO, backup_home_path)
    return None


def run_admin_action(
    backup_config: dict,
    add_dot: str | None,
    delete_config: bool,
    destroy_backup: bool,
    edit: bool,
    version: bool,
    dry_run: bool,
):
    """Do one administrative action. If there's more than one, the first one here."""
    if version:
        print_version_info()
    elif delete_config:
        if dry_run:
            print_path_yellow(Messages.DRY_RUN_DELETE_CONFIG, get_config_path())
        else:
            delete_config_file()
    elif destroy_backup:
        backup_home_path = get_backup_path(get_config())
        refuse_to_destroy_dotfiles_repo(backup_home_path)
        dotfiles_path = os.path.join(backup_home_path, "dotfiles")
        # Both are here by default, so this can be a dotfiles repo without a full backup,
        # if the config that had dotfiles_path was deleted.
        if os.path.exists(os.path.join(dotfiles_path, ".git")) and not os.path.exists(
            os.path.join(backup_home_path, ".git")
        ):
            print_red_bold(
                Messages.NOT_DELETING_DOTFILES_REPO.format(path=dotfiles_path)
            )
            sys.exit(1)
        if dry_run:
            print_path_yellow(Messages.DRY_RUN_DESTROY_BACKUP, backup_home_path)
        else:
            destroy_backup_dir(backup_home_path)
    elif dry_run:
        print_path_yellow(Messages.DRY_RUN_CONFIG, get_config_path())
    elif edit:
        edit_config()
    else:
        new_config = add_dot_path_to_config(backup_config, add_dot)
        write_config(new_config)


# custom help options
@click.command(context_settings={"help_option_names": ["-h", "-help", "--help"]})
@click.option(
    "--add-dot", default=None, help="Add a dotfile or dotfolder to config by path."
)
@click.option(
    "--auto-backup",
    is_flag=True,
    default=False,
    help="Back up and commit without asking anything. Used by the cron job.",
)
@click.option(
    "--backup-all", "backup_all_flag", is_flag=True, default=False, help="Full back up."
)
@click.option(
    "--backup-configs",
    "backup_configs_flag",
    is_flag=True,
    default=False,
    help="Back up app config files.",
)
@click.option(
    "--backup-dots",
    "backup_dots_flag",
    is_flag=True,
    default=False,
    help="Back up dotfiles.",
)
@click.option(
    "--backup-fonts",
    "backup_fonts_flag",
    is_flag=True,
    default=False,
    help="Back up installed fonts.",
)
@click.option(
    "--backup-packages",
    "backup_packages_flag",
    is_flag=True,
    default=False,
    help="Back up package libraries.",
)
@click.option(
    "--delete-config", is_flag=True, default=False, help="Delete config file."
)
@click.option(
    "--destroy-backup", is_flag=True, default=False, help="Delete backup directory."
)
@click.option(
    "--dots-repo",
    default=None,
    help="Only manage the dotfiles repo in this directory, from now on. With --remote, clones it if needed.",
)
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Don't change anything, just give verbose output.",
)
@click.option("--new-path", default=None, help="Input a new back up directory path.")
@click.option(
    "--no-new-backup-path-prompt",
    is_flag=True,
    default=False,
    help="Skip setting new back up directory path prompt.",
)
@click.option(
    "--no-splash", is_flag=True, default=False, help="Don't display splash screen."
)
@click.option(
    "--reinstall-all",
    "reinstall_all_flag",
    is_flag=True,
    default=False,
    help="Full reinstallation.",
)
@click.option(
    "--reinstall-configs",
    "reinstall_configs_flag",
    is_flag=True,
    default=False,
    help="Reinstall configs.",
)
@click.option(
    "--reinstall-dots",
    "reinstall_dots_flag",
    is_flag=True,
    default=False,
    help="Reinstall dotfiles and dotfolders.",
)
@click.option(
    "--reinstall-fonts",
    "reinstall_fonts_flag",
    is_flag=True,
    default=False,
    help="Reinstall fonts.",
)
@click.option(
    "--reinstall-packages",
    "reinstall_packages_flag",
    is_flag=True,
    default=False,
    help="Reinstall packages.",
)
@click.option(
    "--restore-dots-from-repo",
    metavar="URL|PATH",
    default=None,
    help="Set up a new machine from your dotfiles repo. Clones a URL (to --dots-repo, if given), or uses a repo that's already on disk.",
)
@click.option(
    "--sync-dots",
    is_flag=True,
    default=False,
    help="Merge this machine's dotfiles with the repo, then install the result.",
)
@click.option(
    "--ai-tool",
    type=click.Choice(list(TOOLS)),
    default=None,
    help="AI tool to help with --sync-dots, instead of ai_tool in the config.",
)
@click.option(
    "--no-ai", is_flag=True, default=False, help="Don't use AI for --sync-dots."
)
@click.option(
    "--update-schedule",
    "update_schedule_flag",
    is_flag=True,
    default=False,
    help="Add or remove the cron job for auto-backups in the config.",
)
@click.option("--remote", default=None, help="Set remote URL for the git repo.")
@click.option(
    "--verbose",
    is_flag=True,
    default=False,
    help="Print files being backed up or reinstalled.",
)
@click.option(
    "--edit", is_flag=True, default=False, help="Open config file in $EDITOR."
)
@click.option(
    "--version",
    "-v",
    is_flag=True,
    default=False,
    help="Display version and author info.",
)
@copy_error_summary()
def cli(
    add_dot,
    auto_backup,
    backup_configs_flag,
    delete_config,
    destroy_backup,
    backup_dots_flag,
    restore_dots_from_repo,
    dots_repo,
    dry_run,
    backup_fonts_flag,
    backup_all_flag,
    new_path,
    no_splash,
    no_new_backup_path_prompt,
    backup_packages_flag,
    reinstall_all_flag,
    reinstall_configs_flag,
    reinstall_dots_flag,
    reinstall_fonts_flag,
    reinstall_packages_flag,
    sync_dots,
    ai_tool,
    no_ai,
    update_schedule_flag,
    remote,
    verbose,
    edit,
    version,
):
    """
    \b
    Easily back up installed packages, dotfiles, and more.
    Use --edit to change which files are backed up.

    Written by Aaron Lichtman (@alichtman).
    """
    if auto_backup:
        start_log_entry()

    safe_create_config()
    check_if_config_upgrade_needed()
    check_insecure_config_permissions()

    if update_schedule_flag:
        sys.exit(update_schedule(dry_run))

    # dry_run implies verbose
    verbose = verbose or dry_run

    # Process CLI args
    admin_action = any([add_dot, delete_config, destroy_backup, edit, version])
    # If there's more than one flag, only the first one here is used
    flags = {
        ("reinstall", "packages"): reinstall_packages_flag,
        ("reinstall", "configs"): reinstall_configs_flag,
        ("reinstall", "fonts"): reinstall_fonts_flag,
        ("reinstall", "dotfiles"): reinstall_dots_flag,
        ("reinstall", "all"): reinstall_all_flag,
        ("back up", "all"): backup_all_flag,
        ("back up", "dotfiles"): backup_dots_flag,
        ("back up", "configs"): backup_configs_flag,
        ("back up", "packages"): backup_packages_flag,
        ("back up", "fonts"): backup_fonts_flag,
    }
    selected = next((selection for selection, flag in flags.items() if flag), None)
    has_cli_arg = selected or no_new_backup_path_prompt or sync_dots or auto_backup

    if restore_dots_from_repo:
        only_dotfiles_path = set_up_restore(dots_repo, restore_dots_from_repo, dry_run)
    elif dots_repo:
        only_dotfiles_path = set_dotfiles_path(dots_repo, remote, dry_run)
    else:
        only_dotfiles_path = managed_dotfiles_path(get_config())

    backup_config = get_config()

    # Perform administrative action and exit.
    if admin_action:
        if destroy_backup and only_dotfiles_path and not (version or delete_config):
            print_red_bold(
                Messages.NOT_DELETING_DOTFILES_REPO.format(path=only_dotfiles_path)
            )
            sys.exit(1)
        run_admin_action(
            backup_config,
            add_dot,
            delete_config,
            destroy_backup,
            edit,
            version,
            dry_run,
        )
        sys.exit()

    check_managed(backup_config)

    # Start CLI
    if not (no_splash or auto_backup):
        splash_screen()

    # Nothing has been backed up yet, so ask what to manage. Never ask in scripts. Look for
    # the backup's repo, because the folder also exists if it only has a dotfiles repo in it.
    if (
        (selected == ("back up", "dotfiles") or not has_cli_arg)
        and not (only_dotfiles_path or new_path)
        and ConfigKeys.MANAGE not in backup_config
        and not os.path.exists(os.path.join(get_backup_path(backup_config), ".git"))
        and sys.stdin.isatty()
    ):
        chosen_path, restore_dots_from_repo = first_run_prompt()
        if restore_dots_from_repo:
            only_dotfiles_path = set_up_restore(
                chosen_path, restore_dots_from_repo, dry_run
            )
        elif chosen_path:
            only_dotfiles_path = set_dotfiles_path(chosen_path, remote, dry_run)

    config = get_config()
    if not dry_run:
        move_paths_to_top()
    ignored_path = config.get(ConfigKeys.BACKUP_PATH)
    if only_dotfiles_path and ignored_path and ConfigKeys.MANAGE not in config:
        # Never ask in scripts, or if a flag says what to do
        if not (has_cli_arg or new_path or dry_run) and sys.stdin.isatty():
            if change_managed(can_postpone=True):
                sys.exit()  # Setting up the backup would change files in it before the sync
            backup_config = get_config()
            only_dotfiles_path = managed_dotfiles_path(backup_config)
        if ConfigKeys.MANAGE not in get_config():
            print_yellow_bold(
                Messages.BACKUP_PATH_IGNORED.format(
                    dotfiles_path=only_dotfiles_path, backup_path=ignored_path
                )
            )

    if only_dotfiles_path:
        action, target = selected or (None, "dotfiles")
        if new_path or target not in ("dotfiles", "all"):
            print_red_bold(
                Messages.ONLY_DOTFILES_SUPPORTED.format(path=only_dotfiles_path)
            )
            sys.exit(1)
        if restore_dots_from_repo:
            action = "restore"
        elif auto_backup:
            action = "auto back up"
        elif sync_dots:
            action = "sync"
        elif dots_repo and not action:
            # Only asked to set the path
            action = "none"
        sys.exit(
            run_dotfiles_only(
                expand_to_abs_path(only_dotfiles_path),
                action,
                remote=remote,
                dry_run=dry_run,
                verbose=verbose,
                ai_tool=False if no_ai else ai_tool,
            )
        )

    if auto_backup:
        sys.exit(run_auto_backup(get_backup_path(backup_config), dry_run, verbose))

    # User entered a new path, so update the config
    if new_path:
        set_backup_path(backup_config, new_path, dry_run)

    # User didn't enter any CLI args so prompt for path update before showing menu.
    # Not in a dry run, because updating the path moves the backup repo.
    elif not has_cli_arg and not dry_run:
        path_update_prompt(backup_config)

    # Create backup directory and do git setup
    backup_home_path = get_backup_path(backup_config)
    if sync_dots:
        # Before anything below regenerates .gitignore: sync needs a clean repo.
        sys.exit(
            sync_dotfiles(
                os.path.join(backup_home_path, "dotfiles"),
                dry_run=dry_run,
                ai_tool=False if no_ai else ai_tool,
            )
        )
    if dry_run:
        repo = find_backup_repo(backup_home_path, remote)
    else:
        repo = set_up_backup_repo(backup_home_path, remote)

    if selected:
        action, target = selected
        run_from_flag(action, target, backup_home_path, repo, dry_run, verbose)
    # No command line options, show action menu and process selected option.
    else:
        action, _, target = main_menu_prompt().rpartition(" ")
        run_from_menu(action, target, backup_home_path, repo, dry_run, verbose)

    synced_dotfiles = action in ("back up", "reinstall") and target in (
        "all",
        "dotfiles",
    )
    if synced_dotfiles and not dry_run:
        record_matching_files(os.path.join(backup_home_path, "dotfiles"))

    sys.exit()


if __name__ == "__main__":
    cli()
