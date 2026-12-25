import os
import sys

import click
from colorama import Fore

from .ai import TOOLS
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
    delete_config_file,
    edit_config,
    get_config,
    safe_create_config,
    write_config,
)
from .git_wrapper import (
    create_gitignore,
    git_add_all_commit_push,
    git_set_remote,
    handle_separate_git_dir_in_dotfiles,
    safe_git_init,
)
from .messages import Messages
from .printing import (
    print_path_blue,
    print_red_bold,
    print_version_info,
    prompt_yes_no,
    splash_screen,
)
from .prompts import (
    add_to_config_prompt,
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
    destroy_backup_dir,
    expand_to_abs_path,
    mkdir_warn_overwrite,
)


# custom help options
@click.command(context_settings={"help_option_names": ["-h", "-help", "--help"]})
@click.option(
    "--add-dot", default=None, help="Add a dotfile or dotfolder to config by path."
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
    "--dry-run",
    is_flag=True,
    default=False,
    help="Don't backup or reinstall any files, just give verbose output.",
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
def cli(
    add_dot,
    backup_configs_flag,
    delete_config,
    destroy_backup,
    backup_dots_flag,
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
    remote,
    verbose,
    edit,
    version,
):
    """
    \b
    Easily back up installed packages, dotfiles, and more.
    You can edit which files are backed up in ~/.shallow-backup.

    Written by Aaron Lichtman (@alichtman).
    """
    safe_create_config()
    check_if_config_upgrade_needed()
    check_insecure_config_permissions()

    # dry_run implies verbose
    verbose = verbose or dry_run

    # Process CLI args
    admin_action = any([add_dot, delete_config, destroy_backup, edit, version])
    has_cli_arg = any(
        [
            no_new_backup_path_prompt,
            backup_all_flag,
            backup_dots_flag,
            backup_packages_flag,
            backup_fonts_flag,
            backup_configs_flag,
            reinstall_dots_flag,
            reinstall_fonts_flag,
            reinstall_all_flag,
            reinstall_configs_flag,
            reinstall_packages_flag,
            sync_dots,
        ]
    )
    skip_prompt = any(
        [
            backup_all_flag,
            backup_dots_flag,
            backup_configs_flag,
            backup_packages_flag,
            backup_fonts_flag,
            reinstall_all_flag,
            reinstall_packages_flag,
            reinstall_configs_flag,
            reinstall_dots_flag,
            reinstall_fonts_flag,
        ]
    )

    backup_config = get_config()

    # Perform administrative action and exit.
    if admin_action:
        if version:
            print_version_info()
        elif delete_config:
            delete_config_file()
        elif destroy_backup:
            backup_home_path = expand_to_abs_path(get_config()[ConfigKeys.BACKUP_PATH])
            destroy_backup_dir(backup_home_path)
        elif edit:
            edit_config()
        elif add_dot:
            new_config = add_dot_path_to_config(backup_config, add_dot)
            write_config(new_config)
        sys.exit()

    # Start CLI
    if not no_splash:
        splash_screen()

    # User entered a new path, so update the config
    if new_path:
        abs_path = os.path.abspath(new_path)

        if not check_if_path_is_valid_dir(abs_path):
            sys.exit(1)

        print_path_blue(Messages.UPDATING_BACKUP_PATH, abs_path)
        backup_config[ConfigKeys.BACKUP_PATH] = abs_path
        write_config(backup_config)

    # User didn't enter any CLI args so prompt for path update before showing menu
    elif not has_cli_arg:
        path_update_prompt(backup_config)

    # Create backup directory and do git setup
    backup_home_path = expand_to_abs_path(get_config()[ConfigKeys.BACKUP_PATH])
    if sync_dots:
        # Before anything below regenerates .gitignore: sync needs a clean repo.
        sys.exit(
            sync_dotfiles(
                os.path.join(backup_home_path, "dotfiles"),
                dry_run=dry_run,
                ai_tool=False if no_ai else ai_tool,
            )
        )
    mkdir_warn_overwrite(backup_home_path)
    repo, new_git_repo_created = safe_git_init(backup_home_path)
    create_gitignore(backup_home_path, ConfigKeys.ROOT_GITIGNORE)

    # Prompt user for remote URL if needed
    if new_git_repo_created and not remote:
        git_url_prompt(repo)

    # Set remote URL from CLI arg
    if remote:
        git_set_remote(repo, remote)

    dotfiles_path = os.path.join(backup_home_path, "dotfiles")
    create_gitignore(dotfiles_path, ConfigKeys.DOTFILES_GITIGNORE)

    configs_path = os.path.join(backup_home_path, "configs")
    packages_path = os.path.join(backup_home_path, "packages")
    fonts_path = os.path.join(backup_home_path, "fonts")

    synced_dotfiles = any(
        [backup_all_flag, backup_dots_flag, reinstall_all_flag, reinstall_dots_flag]
    )

    # Command line options
    if skip_prompt:
        if reinstall_packages_flag:
            reinstall_packages(packages_path, dry_run=dry_run, verbose=verbose)
        elif reinstall_configs_flag:
            reinstall_configs(configs_path, dry_run=dry_run, verbose=verbose)
        elif reinstall_fonts_flag:
            reinstall_fonts(fonts_path, dry_run=dry_run, verbose=verbose)
        elif reinstall_dots_flag:
            reinstall_dotfiles(dotfiles_path, dry_run=dry_run, verbose=verbose)
        elif reinstall_all_flag:
            reinstall_all(
                dotfiles_path,
                packages_path,
                fonts_path,
                configs_path,
                dry_run=dry_run,
                verbose=verbose,
            )
        elif backup_all_flag:
            backup_all(
                dotfiles_path,
                packages_path,
                fonts_path,
                configs_path,
                dry_run=dry_run,
                verbose=verbose,
                skip=True,
            )
            git_add_all_commit_push(repo, dry_run=dry_run)
        elif backup_dots_flag:
            backup_dotfiles(dotfiles_path, dry_run=dry_run, verbose=verbose, skip=True)
            # The reason that dotfiles/.git is special cased, and none of the others are is because maintaining a separate git repo for dotfiles is a common use case.
            handle_separate_git_dir_in_dotfiles(dotfiles_path, dry_run)
            git_add_all_commit_push(repo, dry_run=dry_run)
        elif backup_configs_flag:
            backup_configs(configs_path, dry_run=dry_run, verbose=verbose, skip=True)
            git_add_all_commit_push(repo, dry_run=dry_run)
        elif backup_packages_flag:
            backup_packages(packages_path, dry_run=dry_run, verbose=verbose, skip=True)
            git_add_all_commit_push(repo, dry_run=dry_run)
        elif backup_fonts_flag:
            backup_fonts(fonts_path, dry_run=dry_run, verbose=verbose, skip=True)
            git_add_all_commit_push(repo, dry_run=dry_run)
    # No command line options, show action menu and process selected option.
    else:
        selection = main_menu_prompt()
        action, _, target = selection.rpartition(" ")
        synced_dotfiles = action in ("back up", "reinstall") and target in (
            "all",
            "dotfiles",
        )
        if action == "back up":
            if target == "all":
                backup_all(dotfiles_path, packages_path, fonts_path, configs_path)
                handle_separate_git_dir_in_dotfiles(dotfiles_path, dry_run=dry_run)
                git_add_all_commit_push(repo)
            elif target == "dotfiles":
                backup_dotfiles(dotfiles_path)
                handle_separate_git_dir_in_dotfiles(dotfiles_path, dry_run)
                git_add_all_commit_push(repo)
            elif target == "configs":
                backup_configs(configs_path)
                git_add_all_commit_push(repo)
            elif target == "packages":
                backup_packages(packages_path)
                git_add_all_commit_push(repo)
            elif target == "fonts":
                backup_fonts(fonts_path)
                git_add_all_commit_push(repo)
        elif action == "reinstall":
            if target == "packages":
                reinstall_packages(packages_path)
            elif target == "configs":
                reinstall_configs(configs_path)
            elif target == "fonts":
                reinstall_fonts(fonts_path)
            elif target == "dotfiles":
                reinstall_dotfiles(dotfiles_path)
            elif target == "all":
                reinstall_all(dotfiles_path, packages_path, fonts_path, configs_path)
        elif target == "config":
            if action.startswith("edit"):
                edit_config()
            elif action.startswith("add"):
                add_to_config_prompt()
            elif action.startswith("remove"):
                remove_from_config_prompt()
        elif action == "destroy":
            if prompt_yes_no(
                Messages.CONFIRM_ERASE_BACKUP_DIR.format(path=backup_home_path),
                Fore.RED,
            ):
                destroy_backup_dir(backup_home_path)
            else:
                print_red_bold(Messages.NOT_DELETING_BACKUP_DIR)

    if synced_dotfiles and not dry_run:
        record_matching_files(dotfiles_path)

    sys.exit()


if __name__ == "__main__":
    cli()
