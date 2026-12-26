import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from shlex import quote
from shutil import copyfile, copytree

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
    print_red_bold,
    print_section_header,
    print_yellow,
    print_yellow_bold,
)
from .utils import (
    contract_home,
    copy_dir_if_valid,
    copyfile_with_exception_handler,
    evaluate_condition,
    is_excluded_dir,
    overwrite_dir_prompt_if_needed,
    run_cmd,
    safe_mkdir,
    write_cmd_stdout,
)


def get_dotfile_path_pairs(
    backup_dest_path: str, home_path: str
) -> list[tuple[str, str]]:
    """Get [(installed dotfile path, backup dest path), ...] for everything to back up."""
    dot_path_pairs = []
    for dotfile_path_from_config, options in get_config()[ConfigKeys.DOTFILES].items():
        # Evaluate condition, if specified. Skip if the command doesn't return true.
        condition_success = evaluate_condition(
            condition=options.get(ConfigKeys.BACKUP_CONDITION, ""),
            backup_or_reinstall="backup",
            dotfile_path=dotfile_path_from_config,
        )
        if not condition_success:
            continue

        # Drop trailing slashes, which would make the parent of the destination the
        # destination itself.
        dotfile_path = os.path.normpath(dotfile_path_from_config)

        # If a file path in the config starts with /, it's a full path like /etc/ssh/
        if dotfile_path.startswith("/"):
            installed_path, backup_name = dotfile_path, ":" + dotfile_path[1:]
        else:  # Dotfile living in $HOME
            installed_path = os.path.join(home_path, dotfile_path)
            backup_name = dotfile_path
        dot_path_pairs.append(
            (installed_path, os.path.join(backup_dest_path, backup_name))
        )

    # Copying a folder also copies everything in it, so skip paths inside other folders
    copied_folders = {
        Path(dest)
        for source, dest in dot_path_pairs
        if os.path.isdir(source) and not is_excluded_dir(source)
    }
    return [
        (source, dest)
        for source, dest in dot_path_pairs
        if copied_folders.isdisjoint(Path(dest).parents)
    ]


def backup_dotfiles(
    backup_dest_path,
    dry_run=False,
    verbose=False,
    home_path=None,
    skip=False,
):
    """
    Create `dotfiles` dir and makes copies of dotfiles and dotfolders.
    Assumes that dotfiles are stored in the home directory.
    Exits if anything can't be copied, so that an incomplete backup is never committed.
    :param skip: Boolean flag to skip prompting for overwrite. Used for scripting.
    :param backup_dest_path: Destination path for dotfiles. Like, ~/.local/share/shallow-backup/dotfiles. Used in tests.
    :param home_path: Path where dotfiles will be found. $HOME by default.
    :param dry_run: Flag for determining if debug info should be shown or copying should occur.
    """
    if home_path is None:
        home_path = os.path.expanduser("~")

    print_section_header(Messages.DOTFILES_HEADER, Fore.BLUE)
    if not dry_run:
        overwrite_dir_prompt_if_needed(backup_dest_path, skip)

    dot_path_pairs = get_dotfile_path_pairs(backup_dest_path, home_path)

    # Separate dotfiles and dotfolders
    dotfolder_pairs = []
    dotfile_pairs = []
    missing = []
    for path_pair in dot_path_pairs:
        installed_path = path_pair[0]
        if os.path.isdir(installed_path):
            dotfolder_pairs.append(path_pair)
        elif os.path.lexists(installed_path):
            dotfile_pairs.append(path_pair)
        else:
            missing.append(contract_home(installed_path))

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

    # Fix https://github.com/alichtman/shallow-backup/issues/230
    for dest_path in [path_pair[1] for path_pair in dotfile_pairs + dotfolder_pairs]:
        # print(f"Creating: {os.path.split(dest_path)[0]}")
        safe_mkdir(os.path.split(dest_path)[0])

    # Copying is I/O bound, so threads are enough. list() waits for each batch to
    # finish, and re-raises any unexpected exception from a worker. Everything is tried
    # before exiting, to report all of the errors at once.
    with ThreadPoolExecutor() as executor:
        print_blue_bold(Messages.BACKING_UP_DOTFOLDERS)
        copied = list(
            executor.map(lambda pair: copy_dir_if_valid(*pair), dotfolder_pairs)
        )

        print_blue_bold(Messages.BACKING_UP_DOTFILES)
        copied += executor.map(
            lambda pair: copyfile_with_exception_handler(*pair), dotfile_pairs
        )

    if not all(copied):
        print_red_bold(Messages.DOTFILES_BACKUP_FAILED)
        sys.exit(1)


def backup_configs(
    backup_path, dry_run: bool = False, verbose: bool = False, skip=False
):
    """
    Creates `configs` directory and places config backups there.
    Configs are application settings, generally. .plist files count.
    In the config file, the value of the configs dictionary is the dest
    path relative to the configs/ directory.
    """
    print_section_header(Messages.CONFIGS_HEADER, Fore.BLUE)
    # Don't clear any directories if this is a dry run
    if not dry_run:
        overwrite_dir_prompt_if_needed(backup_path, skip)
    config = get_config()

    print_blue_bold(Messages.BACKING_UP_CONFIGS)

    # backup config files + dirs in backup_path/<target>/
    for config_path, target in config[ConfigKeys.CONFIG_MAPPING].items():
        dest = os.path.join(backup_path, target)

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
