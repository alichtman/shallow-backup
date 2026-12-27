import os
import sys
from pathlib import Path

import click
import git
from colorama import Fore

from .ai import TOOLS
from .auto_backup import (
    limit_run_time,
    prepare_auto_backup,
    remove_schedule,
    report_result,
    show_logs,
    start_log_entry,
    update_schedule,
)
from .auto_backup_menu import automatic_backups_menu
from .backup import (
    backup_all,
    backup_configs,
    backup_dotfiles,
    backup_fonts,
    backup_packages,
)
from .config import (
    MANAGE_ALL,
    MANAGE_DOTFILES_ONLY,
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
    set_managed,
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
    move_backup_prompt,
    remove_from_config_prompt,
)
from .reinstall import (
    reinstall_all,
    reinstall_configs,
    reinstall_dotfiles,
    reinstall_fonts,
    reinstall_packages,
)
from .state import AUTO_BACKUP_LOCK_TIMEOUT_SECONDS, acquire_lock
from .sync import change_ai_tool, record_matching_files, sync_dotfiles
from .upgrade import check_if_config_upgrade_needed
from .utils import (
    check_if_path_is_valid_dir,
    contract_home,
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


def check_flag_combination(actions: dict, locations: dict) -> None:
    """Refuse flags that can't be used together, instead of ignoring some of them."""
    used = [name for name, value in actions.items() if value]
    used_locations = [name for name, value in locations.items() if value]
    conflicts = used if len(used) > 1 else used_locations
    if len(conflicts) < 2 and used and used_locations:
        uses_location = used[0] in (
            "--backup-*",
            "--reinstall-*",
            "--sync-dots",
            "--auto-backup",
        )
        if not uses_location and used_locations != ["--dots-repo"]:
            conflicts = used + used_locations
    if len(conflicts) > 1:
        raise click.UsageError(
            Messages.CONFLICTING_FLAGS.format(flags=" and ".join(conflicts))
        )


def run_from_flag(
    action: str,
    sections: list[str],
    backup_home_path: str,
    repo,
    dry_run: bool,
    verbose: bool,
):
    """Do what command line flags asked for, without prompting to overwrite backups."""
    if action == "reinstall":
        for section in sections:
            reinstall(section, backup_home_path, dry_run=dry_run, verbose=verbose)
        return
    for section in sections:
        back_up(section, backup_home_path, dry_run=dry_run, verbose=verbose, skip=True)
    if "all" in sections or "dotfiles" in sections:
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
        run_from_flag("back up", ["all"], backup_home_path, repo, dry_run, verbose)
        return 0

    repo = set_up_backup_repo(backup_home_path, None, ask=False)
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
    elif target in ("config", "manage", "tool") and dry_run:
        print_path_yellow(Messages.DRY_RUN_CONFIG, get_config_path())
    elif target == "manage":
        change_managed()
    elif target == "tool":
        change_ai_tool()
    elif action == "move" and dry_run:
        print_path_yellow(Messages.DRY_RUN_CONFIG, get_config_path())
    elif action == "move":
        move_backup_prompt(get_config())
    elif target == "config":
        config_actions = {
            "edit": edit_config,
            "add path to": add_to_config_prompt,
            "remove path from": remove_from_config_prompt,
        }
        config_actions[action]()
    elif action == "destroy":
        confirm_destroy_backup(backup_home_path, dry_run)


def make_first_backup(backup_home_path: str, verbose: bool) -> None:
    """Back up everything, and let the user check it."""
    repo = set_up_backup_repo(backup_home_path, None)
    run_from_menu("back up", "all", backup_home_path, repo, False, verbose)
    record_matching_files(os.path.join(backup_home_path, "dotfiles"))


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
    """Use a full backup in another directory from now on. Exits if it's a file."""
    abs_path = expand_to_abs_path(new_path)

    if not check_if_path_is_valid_dir(abs_path):
        sys.exit(1)

    backup_config[ConfigKeys.BACKUP_PATH] = contract_home(abs_path)
    if ConfigKeys.DOTFILES_PATH in backup_config or ConfigKeys.MANAGE in backup_config:
        backup_config[ConfigKeys.MANAGE] = MANAGE_ALL
    if dry_run:
        # The rest of the run still uses the new path, from backup_config
        print_path_yellow(Messages.DRY_RUN_CONFIG, get_config_path())
        return
    print_path_blue(Messages.UPDATING_BACKUP_PATH, abs_path)
    write_config(backup_config)


def set_up_backup_repo(backup_home_path: str, remote: str | None, ask: bool = True):
    """Create the backup directory, and set up git in it."""
    if ask:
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


# The options in --help, by section
HELP_SECTIONS = {
    "Back up": (
        "backup_all_flag",
        "backup_dots_flag",
        "backup_configs_flag",
        "backup_fonts_flag",
        "backup_packages_flag",
    ),
    "Reinstall": (
        "reinstall_all_flag",
        "reinstall_dots_flag",
        "reinstall_configs_flag",
        "reinstall_fonts_flag",
        "reinstall_packages_flag",
    ),
    "Sync dotfiles between computers": ("sync_dots", "ai_tool", "no_ai"),
    "Set up": (
        "restore_dots_from_repo",
        "dots_repo",
        "backup_path",
        "manage",
        "remote",
        "add_dot",
        "edit",
        "delete_config",
        "destroy_backup",
    ),
    "Automatic backups": (
        "update_schedule_flag",
        "remove_schedule_flag",
        "show_logs_flag",
        "auto_backup",
    ),
    "Other options": ("dry_run", "verbose", "no_splash", "version"),
}


class CommandWithSections(click.Command):
    """Groups the options in --help."""

    def format_options(self, ctx, formatter):
        options = {option.name: option for option in self.get_params(ctx)}
        help_option = self.get_help_option(ctx)
        for title, names in HELP_SECTIONS.items():
            with formatter.section(title):
                records = [options[name].get_help_record(ctx) for name in names]
                if title == "Other options":
                    records.append(help_option.get_help_record(ctx))
                formatter.write_dl(records)


@click.command(
    cls=CommandWithSections,
    context_settings={"help_option_names": ["-h", "-help", "--help"]},
)
@click.option(
    "--backup-all",
    "backup_all_flag",
    is_flag=True,
    default=False,
    help="Back up everything that's managed: only the dotfiles, if manage is dotfiles_only.",
)
@click.option(
    "--backup-dots",
    "backup_dots_flag",
    is_flag=True,
    default=False,
    help="Back up dotfiles.",
)
@click.option(
    "--backup-configs",
    "backup_configs_flag",
    is_flag=True,
    default=False,
    help="Back up app config files.",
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
    "--reinstall-all",
    "reinstall_all_flag",
    is_flag=True,
    default=False,
    help="Reinstall everything that's managed.",
)
@click.option(
    "--reinstall-dots",
    "reinstall_dots_flag",
    is_flag=True,
    default=False,
    help="Replace this computer's dotfiles with the ones in the backup.",
)
@click.option(
    "--reinstall-configs",
    "reinstall_configs_flag",
    is_flag=True,
    default=False,
    help="Reinstall app config files.",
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
    help="Merge the changes on this computer and in the repo, then install the result.",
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
    "--restore-dots-from-repo",
    metavar="URL|PATH",
    default=None,
    help="Set up a new computer from your dotfiles repo. Clones a URL (to --dots-repo, if given), or uses a repo that's already on disk.",
)
@click.option(
    "--dots-repo",
    metavar="PATH",
    default=None,
    help="Only manage the dotfiles repo in this directory, from now on. With --remote, clones it if needed.",
)
@click.option(
    "--backup-path",
    metavar="PATH",
    default=None,
    help="Manage a full backup in this directory, from now on. Doesn't move an existing backup.",
)
@click.option(
    "--new-path", hidden=True, default=None, help="Old name of --backup-path."
)
@click.option(
    "--manage",
    type=click.Choice([MANAGE_DOTFILES_ONLY, MANAGE_ALL]),
    default=None,
    help="Switch between the dotfiles repo and the full backup, if the config has both.",
)
@click.option(
    "--remote", metavar="URL", default=None, help="Set the remote URL of the git repo."
)
@click.option(
    "--add-dot",
    metavar="PATH",
    default=None,
    help="Add a dotfile or dotfolder to the config.",
)
@click.option(
    "--edit", is_flag=True, default=False, help="Open the config file in $EDITOR."
)
@click.option(
    "--delete-config", is_flag=True, default=False, help="Delete the config file."
)
@click.option(
    "--destroy-backup", is_flag=True, default=False, help="Delete the backup directory."
)
@click.option(
    "--update-schedule",
    "update_schedule_flag",
    is_flag=True,
    default=False,
    help="Make the schedule on this computer match auto-backups in the config.",
)
@click.option(
    "--remove-schedule",
    "remove_schedule_flag",
    is_flag=True,
    default=False,
    help="Stop automatic backups on this computer. Doesn't change the config.",
)
@click.option(
    "--show-logs",
    "show_logs_flag",
    is_flag=True,
    default=False,
    help="Show the logs of automatic backups.",
)
@click.option(
    "--auto-backup",
    is_flag=True,
    default=False,
    help="Back up and commit without asking anything. Used by the schedule.",
)
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Don't change anything, just give verbose output.",
)
@click.option(
    "--verbose",
    is_flag=True,
    default=False,
    help="Print files being backed up or reinstalled.",
)
@click.option(
    "--no-splash", is_flag=True, default=False, help="Don't display the splash screen."
)
@click.option(
    "--version",
    "-v",
    is_flag=True,
    default=False,
    help="Display version and author info.",
)
@report_result()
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
    backup_path,
    manage,
    no_splash,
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
    remove_schedule_flag,
    show_logs_flag,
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
    backup_path = backup_path or new_path
    # The order is the order in which they run
    targets = {
        "back up": {
            "dotfiles": backup_dots_flag,
            "packages": backup_packages_flag,
            "fonts": backup_fonts_flag,
            "configs": backup_configs_flag,
            "all": backup_all_flag,
        },
        "reinstall": {
            "dotfiles": reinstall_dots_flag,
            "packages": reinstall_packages_flag,
            "fonts": reinstall_fonts_flag,
            "configs": reinstall_configs_flag,
            "all": reinstall_all_flag,
        },
    }
    # The sections that were selected for each action. "all" includes the others.
    selected = {
        action: ["all"] if flags["all"] else [name for name in SECTIONS if flags[name]]
        for action, flags in targets.items()
    }
    if not version:
        check_flag_combination(
            {
                "--backup-*": selected["back up"],
                "--reinstall-*": selected["reinstall"],
                "--sync-dots": sync_dots,
                "--restore-dots-from-repo": restore_dots_from_repo,
                "--auto-backup": auto_backup,
                "--update-schedule": update_schedule_flag,
                "--remove-schedule": remove_schedule_flag,
                "--show-logs": show_logs_flag,
                "--add-dot": add_dot,
                "--edit": edit,
                "--delete-config": delete_config,
                "--destroy-backup": destroy_backup,
            },
            {
                "--dots-repo": dots_repo,
                "--backup-path": backup_path,
                "--manage": manage,
            },
        )
    action = next((name for name, sections in selected.items() if sections), None)
    sections = selected[action] if action else []

    if auto_backup:
        start_log_entry(dry_run)

    safe_create_config()
    check_if_config_upgrade_needed()
    check_insecure_config_permissions()

    if update_schedule_flag:
        sys.exit(update_schedule(dry_run))
    if remove_schedule_flag:
        sys.exit(remove_schedule(dry_run))
    if show_logs_flag:
        sys.exit(show_logs())

    # dry_run implies verbose
    verbose = verbose or dry_run

    # Process CLI args
    admin_action = any([add_dot, delete_config, destroy_backup, edit, version])
    has_cli_arg = action or sync_dots or auto_backup or backup_path or manage

    changes_backup = has_cli_arg or restore_dots_from_repo or dots_repo
    if (changes_backup or destroy_backup) and not dry_run:
        acquire_lock(AUTO_BACKUP_LOCK_TIMEOUT_SECONDS if auto_backup else None)
        if auto_backup:
            limit_run_time()

    if restore_dots_from_repo:
        only_dotfiles_path = set_up_restore(dots_repo, restore_dots_from_repo, dry_run)
    elif dots_repo:
        only_dotfiles_path = set_dotfiles_path(dots_repo, remote, dry_run)
    elif manage:
        config = {**get_config(), ConfigKeys.MANAGE: manage}
        check_managed(config)
        needs_sync = set_managed(manage, dry_run)
        if not (action or sync_dots or auto_backup):
            sys.exit()
        if needs_sync and not sync_dots:
            sys.exit(1)
        only_dotfiles_path = managed_dotfiles_path(config)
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

    if backup_path:
        set_backup_path(backup_config, backup_path, dry_run)
        only_dotfiles_path = None

    check_managed(backup_config)

    # Start CLI
    if not (no_splash or auto_backup):
        splash_screen()

    # Nothing has been backed up yet, so ask what to manage. Never ask in scripts. Look for
    # the backup's repo, because the folder also exists if it only has a dotfiles repo in it.
    if (
        (selected["back up"] == ["dotfiles"] or not has_cli_arg)
        and not (only_dotfiles_path or backup_path or manage)
        and ConfigKeys.MANAGE not in backup_config
        and not os.path.exists(os.path.join(get_backup_path(backup_config), ".git"))
        and sys.stdin.isatty()
    ):
        chosen_path, restore_dots_from_repo = first_run_prompt()
        if (chosen_path or restore_dots_from_repo) and not dry_run:
            acquire_lock()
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
    undecided = ConfigKeys.MANAGE not in config and not manage
    if only_dotfiles_path and ignored_path and undecided:
        # Never ask in scripts, or if a flag says what to do
        if not (has_cli_arg or dry_run) and sys.stdin.isatty():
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
        print_path_blue(
            Messages.MODE_DOTFILES,
            contract_home(expand_to_abs_path(only_dotfiles_path)),
        )
    else:
        print_path_blue(
            Messages.MODE_ALL, contract_home(get_backup_path(backup_config))
        )

    if only_dotfiles_path:
        if not set(sections) <= {"dotfiles", "all"}:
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

    backup_home_path = get_backup_path(backup_config)
    # No command line options, so show the menu. Before setting up the repo, because not every
    # choice needs one.
    menu_choice = not (action or sync_dots or backup_path)
    if menu_choice:
        choice = main_menu_prompt()
        if choice == "automatic backups":
            sys.exit(
                automatic_backups_menu(
                    backup_home_path,
                    os.path.join(backup_home_path, "dotfiles"),
                    lambda: make_first_backup(backup_home_path, verbose),
                    dry_run,
                )
            )
        action, _, target = choice.rpartition(" ")
        sections = [target]
        if action != "edit" and not dry_run:
            acquire_lock()

    if sync_dots or action == "sync":
        # Before anything below regenerates .gitignore: sync needs a clean repo.
        sys.exit(
            sync_dotfiles(
                os.path.join(backup_home_path, "dotfiles"),
                dry_run=dry_run,
                ai_tool=False if no_ai else ai_tool,
            )
        )

    # Create backup directory and do git setup
    repo = None
    if action in ("back up", "reinstall") or backup_path or remote:
        if dry_run:
            repo = find_backup_repo(backup_home_path, remote)
        else:
            repo = set_up_backup_repo(backup_home_path, remote)

    if menu_choice:
        run_from_menu(action, target, backup_home_path, repo, dry_run, verbose)
    elif action:
        run_from_flag(action, sections, backup_home_path, repo, dry_run, verbose)
    # Otherwise, --backup-path was only used to set the path

    synced_dotfiles = action in ("back up", "reinstall") and (
        "all" in sections or "dotfiles" in sections
    )
    if synced_dotfiles and not dry_run:
        record_matching_files(os.path.join(backup_home_path, "dotfiles"))

    sys.exit()


if __name__ == "__main__":
    cli()
