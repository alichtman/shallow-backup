import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from shlex import quote
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

from colorama import Fore

from .compatibility import (
    get_applications_dir,
    get_fonts_dir,
)
from .config import ConfigKeys, get_config
from .messages import Messages
from .printing import (
    print_blue,
    print_blue_bold,
    print_dry_run_copy_info,
    print_path_yellow,
    print_pkg_mgr_backup,
    print_red,
    print_section_header,
    print_yellow,
    print_yellow_bold,
)
from .utils import (
    confirm_erase_dir,
    contract_home,
    copy_dir_if_valid,
    copy_errors,
    copyfile_with_exception_handler,
    evaluate_condition,
    expand_to_abs_path,
    installed_path,
    is_excluded_dir,
    mkdir_overwrite,
    overwrite_dir_prompt_if_needed,
    replace_path,
    report_copy_error,
    run_cmd,
    safe_mkdir,
    to_repo_path,
    write_cmd_stdout,
)


def get_dotfile_path_pairs(
    backup_dest_path: str, home_path: str
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Get [(installed dotfile path, backup dest path), ...] for everything to back up,
    and the pairs skipped by a backup condition."""
    dot_path_pairs = []
    skipped_pairs = []
    for dotfile_path_from_config, options in get_config()[ConfigKeys.DOTFILES].items():
        # Evaluate condition, if specified. Skip if the command doesn't return true.
        condition_success = evaluate_condition(
            condition=options.get(ConfigKeys.BACKUP_CONDITION, ""),
            backup_or_reinstall="backup",
            dotfile_path=dotfile_path_from_config,
        )

        # Drop trailing slashes, which would make the parent of the destination the
        # destination itself.
        dotfile_path = os.path.normpath(dotfile_path_from_config)

        backup_name = to_repo_path(dotfile_path)
        path_pair = (
            installed_path(backup_name, home_path),
            os.path.join(backup_dest_path, backup_name),
        )
        if condition_success:
            dot_path_pairs.append(path_pair)
        else:
            skipped_pairs.append(path_pair)

    # Copying a folder also copies everything in it, so skip paths inside other folders
    copied_folders = {
        Path(dest)
        for source, dest in dot_path_pairs
        if os.path.isdir(source) and not is_excluded_dir(source)
    }

    def without_copied_folders(pairs: list[tuple[str, str]]) -> list[tuple[str, str]]:
        return [
            (source, dest)
            for source, dest in pairs
            if copied_folders.isdisjoint(Path(dest).parents)
        ]

    return without_copied_folders(dot_path_pairs), without_copied_folders(skipped_pairs)


def keep_skipped_copies(
    skipped_pairs: list[tuple[str, str]], backup_path: str, staging: str
) -> None:
    """Move the old copy of dotfiles that aren't backed up this run to the new backup.

    A condition may be false on this computer while the dotfile is still in the config,
    and a dotfile that isn't on this computer may exist on another one.
    """

    def merge_old(old: Path, new: Path) -> None:
        # The new copy of the dotfile takes precedence over the old one.
        if not os.path.lexists(new):
            replace_path(old, new)
        elif (
            old.is_dir()
            and not old.is_symlink()
            and new.is_dir()
            and not new.is_symlink()
        ):
            for entry in old.iterdir():
                merge_old(entry, new / entry.name)

    for _, dest in skipped_pairs:
        old = Path(dest)
        if not os.path.lexists(old):
            continue
        new = Path(staging, os.path.relpath(old, backup_path))
        merge_old(old, new)


def keep_old_copies(
    dot_path_pairs: list[tuple[str, str]], backup_path: str, staging: str
) -> None:
    """Move the old copy of everything that couldn't be copied to the new backup."""
    for failed_path in list(copy_errors):
        for source, dest in dot_path_pairs:
            if not Path(failed_path).is_relative_to(source):
                continue
            old = Path(dest, os.path.relpath(failed_path, source))
            new = Path(staging, os.path.relpath(old, backup_path))
            # If a folder was copied, any errors for the files in it are separate
            if os.path.lexists(old) and not new.is_dir():
                replace_path(old, new)
                copy_errors[failed_path] = True


def backup_dotfiles(
    backup_dest_path,
    dry_run=False,
    verbose=False,
    home_path=None,
    skip=False,
    replace_all=True,
):
    """
    Create `dotfiles` dir and makes copies of dotfiles and dotfolders.
    Assumes that dotfiles are stored in the home directory.
    The old backup isn't touched until everything is copied. If something can't be copied,
    its old copy is kept.
    :param replace_all: Delete everything else in backup_dest_path, like dotfiles that aren't in the config anymore.
    :param skip: Boolean flag to skip prompting for overwrite. Used for scripting.
    :param backup_dest_path: Destination path for dotfiles. Like, ~/.local/share/shallow-backup/dotfiles. Used in tests.
    :param home_path: Path where dotfiles will be found. $HOME by default.
    :param dry_run: Flag for determining if debug info should be shown or copying should occur.
    """
    if home_path is None:
        home_path = os.path.expanduser("~")

    print_section_header(Messages.DOTFILES_HEADER, Fore.BLUE)
    if not dry_run and not skip and os.path.exists(backup_dest_path):
        confirm_erase_dir(backup_dest_path)

    dot_path_pairs, skipped_pairs = get_dotfile_path_pairs(backup_dest_path, home_path)

    # Separate dotfiles and dotfolders
    dotfolder_pairs = []
    dotfile_pairs = []
    missing = []
    missing_pairs = []
    for path_pair in dot_path_pairs:
        source = path_pair[0]
        if os.path.isdir(source):
            dotfolder_pairs.append(path_pair)
        elif os.path.lexists(source):
            dotfile_pairs.append(path_pair)
        else:
            missing.append(contract_home(source))
            missing_pairs.append(path_pair)

    if missing:
        print_path_yellow(Messages.NOT_ON_THIS_COMPUTER, ", ".join(missing))

    # Print source -> dest info
    if verbose:
        print_yellow_bold(Messages.DOTFILES_LIST)
        for source, dest in dotfile_pairs:
            print_dry_run_copy_info(source, dest)

        print_yellow_bold(Messages.DOTFOLDERS_LIST)
        for source, dest in dotfolder_pairs:
            print_dry_run_copy_info(source, dest)

    if dry_run:
        return

    # Copy everything before replacing anything. Installed dotfiles can be symlinks to the
    # files in the backup, and a run that's cut short shouldn't leave half a backup.
    safe_mkdir(backup_dest_path)
    with TemporaryDirectory(dir=backup_dest_path, prefix=".shallow-backup-") as temp:
        # If this directory is left behind, it should never be committed
        Path(temp, ".gitignore").write_text("*\n")
        staging = os.path.join(temp, "dotfiles")

        def staged(dest: str) -> str:
            return os.path.join(staging, os.path.relpath(dest, backup_dest_path))

        copy_dotfiles(
            [(source, staged(dest)) for source, dest in dotfolder_pairs],
            [(source, staged(dest)) for source, dest in dotfile_pairs],
        )
        keep_old_copies(dot_path_pairs, backup_dest_path, staging)
        if replace_all:
            keep_skipped_copies(
                skipped_pairs + missing_pairs, backup_dest_path, staging
            )
            mkdir_overwrite(backup_dest_path, keep=temp)
        for _, dest in skipped_pairs + missing_pairs:
            if os.path.lexists(staged(dest)):
                replace_path(staged(dest), dest)
        for source, dest in dotfolder_pairs + dotfile_pairs:
            if os.path.relpath(dest, backup_dest_path).split(os.sep)[0] == ".git":
                report_copy_error(source, Messages.REPLACES_GIT_DIR)
            elif os.path.lexists(staged(dest)):
                replace_path(staged(dest), dest)


def copy_dotfiles(
    dotfolder_pairs: list[tuple[str, str]], dotfile_pairs: list[tuple[str, str]]
) -> None:
    # Fix https://github.com/alichtman/shallow-backup/issues/230
    for _, dest in dotfile_pairs + dotfolder_pairs:
        safe_mkdir(os.path.dirname(dest))

    # Copying is I/O bound, so threads are enough. list() waits for each batch to
    # finish, and re-raises any unexpected exception from a worker.
    with ThreadPoolExecutor() as executor:
        print_blue_bold(Messages.BACKING_UP_DOTFOLDERS)
        list(executor.map(lambda pair: copy_dir_if_valid(*pair), dotfolder_pairs))

        print_blue_bold(Messages.BACKING_UP_DOTFILES)
        list(
            executor.map(
                lambda pair: copyfile_with_exception_handler(*pair), dotfile_pairs
            )
        )


def backup_configs(
    backup_path, dry_run: bool = False, verbose: bool = False, skip=False
):
    """
    Creates `configs` directory and places config backups there.
    Configs are application settings, generally. .plist files count.
    In the config file, the value of the configs dictionary is the dest
    path relative to the configs/ directory. Both can contain environment variables,
    and the path of the config can start with ~.
    """
    print_section_header(Messages.CONFIGS_HEADER, Fore.BLUE)
    # Don't clear any directories if this is a dry run
    if not dry_run:
        overwrite_dir_prompt_if_needed(backup_path, skip)
    config = get_config()

    print_blue_bold(Messages.BACKING_UP_CONFIGS)

    # backup config files + dirs in backup_path/<target>/
    for config_path, target in config[ConfigKeys.CONFIG_MAPPING].items():
        config_path = expand_to_abs_path(config_path)
        dest = expand_to_abs_path(os.path.join(backup_path, target))

        if verbose:
            print_dry_run_copy_info(config_path, dest)
            if dry_run:
                continue

        if os.path.isdir(config_path):
            copytree(config_path, dest, symlinks=True)
        elif os.path.isfile(config_path):
            parent_dir = Path(dest).parent
            safe_mkdir(parent_dir)
            copyfile(config_path, dest)


def save_npm_list(npm_json_path: str, dest: str):
    """Convert npm's JSON to a list of package names, and delete the JSON."""
    if not os.path.exists(npm_json_path):
        return
    with open(npm_json_path, "r") as temp_file:
        npm_packages = json.load(temp_file).get("dependencies", {}).keys()
    if npm_packages:
        with open(dest, "w") as npm_file:
            npm_file.writelines(f"{package}\n" for package in npm_packages)
    os.remove(npm_json_path)


# Turns the table from `snap list` into arguments for `snap install`.
# Columns: Name, Version, Rev, Tracking, Publisher, Notes (separated by commas)
# Skipped: the system's own snaps, which snapd installs when they're needed, and snaps
# installed from a local file (revision x1, x2, ...), which aren't in the store.
# Branches are shown as `latest/stable/…`, so only the track and risk level are kept.
SNAP_LIST_TO_ARGS = r"""
NR == 1 || $3 ~ /^x/ { next }
$NF ~ /(^|,)(core|base|snapd|os|gadget|kernel)(,|$)/ { next }
{
    sub("/…$", "", $4)
    args = $1
    if ($4 != "-") args = args " --channel=" $4
    count = split($NF, notes, ",")
    for (i = 1; i <= count; i++)
        if (notes[i] ~ /^(classic|devmode|jailmode)$/) args = args " --" notes[i]
    print args
}
"""


def backup_packages(
    backup_path, dry_run: bool = False, verbose: bool = False, skip=False
):
    """
    Creates `packages` directory and places install list text files there.
    """

    print_section_header(Messages.PACKAGES_HEADER, Fore.BLUE)
    if not dry_run:
        overwrite_dir_prompt_if_needed(backup_path, skip)

    brew_dest = f"{backup_path}/brew_list.txt"
    npm_temp_dest = f"{backup_path}/npm_temp_list.json"
    # Format: [(name, command, file to write the command's stdout to), ...]
    commands = [
        # brew writes the file itself
        ("brew", f"brew bundle dump --file {quote(brew_dest)}", None),
        (
            "gem",
            r"gem list | tail -n+1 | sed -E 's/\((default: )?(.*)\)/--version \2/'",
            f"{backup_path}/gem_list.txt",
        ),
        (
            "cargo",
            r"cargo install --list | grep '^\w.*:$' | sed -E 's/ v(.*):$/ --version \1/'",
            f"{backup_path}/cargo_list.txt",
        ),
        ("pip", "pip list --format=freeze", f"{backup_path}/pip_list.txt"),
        ("pip3", "pip3 list --format=freeze", f"{backup_path}/pip3_list.txt"),
        ("npm", "npm ls --global --json=true --depth=0", npm_temp_dest),
        (
            "VSCode",
            "code --list-extensions --show-versions",
            f"{backup_path}/vscode_list.txt",
        ),
        (
            "snap",
            f"snap list | awk {quote(SNAP_LIST_TO_ARGS)}",
            f"{backup_path}/snap_list.txt",
        ),
        ("macports", "port installed requested", f"{backup_path}/macports_list.txt"),
        (
            "System Applications",
            f"ls {get_applications_dir()}",
            f"{backup_path}/system_apps_list.txt",
        ),
    ]

    if dry_run:
        for name, command, dest in commands:
            print_pkg_mgr_backup(name)
            if verbose and dest:
                print_dry_run_copy_info(f"$ {command}", dest)
        return

    # Run every command at once, but report on them in order. The commands spend their
    # time in other processes, so each one gets a thread.
    with ThreadPoolExecutor(max_workers=len(commands)) as executor:
        processes = executor.map(run_cmd, [command for _, command, _ in commands])
        for name, command, dest in commands:
            print_pkg_mgr_backup(name)
            if verbose and dest:
                print_dry_run_copy_info(f"$ {command}", dest)
            process = next(processes)
            if dest:
                write_cmd_stdout(process, command, dest)
            elif not process:
                print_yellow(Messages.BREW_NOT_FOUND)

    save_npm_list(npm_temp_dest, f"{backup_path}/npm_list.txt")


def backup_fonts(
    backup_path: str, dry_run: bool = False, verbose: bool = False, skip: bool = False
):
    """Copies all .ttf and .otf files in the  to backup/fonts/"""
    print_section_header(Messages.FONTS_HEADER, Fore.BLUE)
    if not dry_run:
        overwrite_dir_prompt_if_needed(backup_path, skip)
    print_blue(Messages.BACKING_UP_FONTS)
    fonts_path = get_fonts_dir()
    if os.path.isdir(fonts_path):
        fonts = [
            os.path.join(fonts_path, font)
            for font in os.listdir(fonts_path)
            if font.endswith((".otf", ".ttf"))
        ]

        for font in fonts:
            dest = os.path.join(backup_path, font.split("/")[-1])
            if os.path.exists(font):
                if verbose:
                    print_dry_run_copy_info(font, dest)
                if not dry_run:
                    copyfile(font, dest)
    else:
        print_red(Messages.NO_FONTS_DIR)


def backup_all(
    dotfiles_path,
    packages_path,
    fonts_path,
    configs_path,
    dry_run=False,
    verbose=False,
    skip=False,
):
    """Complete backup procedure."""
    backup_dotfiles(dotfiles_path, dry_run=dry_run, verbose=verbose, skip=skip)
    backup_packages(packages_path, dry_run=dry_run, verbose=verbose, skip=skip)
    backup_fonts(fonts_path, dry_run=dry_run, verbose=verbose, skip=skip)
    backup_configs(configs_path, dry_run=dry_run, verbose=verbose, skip=skip)


# vim: autoindent noexpandtab tabstop=4 shiftwidth=4
