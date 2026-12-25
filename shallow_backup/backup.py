import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from shlex import quote
from shutil import copyfile

from colorama import Fore

from .compatibility import *
from .config import get_config
from .printing import *
from .utils import *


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
    :param skip: Boolean flag to skip prompting for overwrite. Used for scripting.
    :param backup_dest_path: Destination path for dotfiles. Like, ~/shallow-backup/dotfiles. Used in tests.
    :param home_path: Path where dotfiles will be found. $HOME by default.
    :param dry_run: Flag for determining if debug info should be shown or copying should occur.
    """
    if home_path is None:
        home_path = os.path.expanduser("~")

    print_section_header("DOTFILES", Fore.BLUE)
    if not dry_run:
        overwrite_dir_prompt_if_needed(backup_dest_path, skip)

    # get dotfolders and dotfiles
    config = get_config()["dotfiles"]

    # Aggregate pairs of [(Installed dotfile path, backup dest path)] in a list to be sorted into
    # dotfiles and dotfolders later
    dot_path_pairs = []
    for dotfile_path_from_config, options in config.items():
        # Evaluate condition, if specified. Skip if the command doesn't return true.
        condition_success = evaluate_condition(
            condition=options.get("backup_condition", ""),
            backup_or_reinstall="backup",
            dotfile_path=dotfile_path_from_config,
        )
        if not condition_success:
            continue

        # Drop trailing slashes, which would make the parent of the destination the
        # destination itself.
        dotfile_path_from_config = os.path.normpath(dotfile_path_from_config)

        # If a file path in the config starts with /, it's a full path like /etc/ssh/
        if dotfile_path_from_config.startswith("/"):
            installed_dotfile_path = dotfile_path_from_config
            installed_dotfile_path = ":" + installed_dotfile_path[1:]
            backup_dotfile_path = os.path.join(backup_dest_path, installed_dotfile_path)
            dot_path_pairs.append((dotfile_path_from_config, backup_dotfile_path))

        else:  # Dotfile living in $HOME
            installed_dotfile_path = os.path.join(home_path, dotfile_path_from_config)
            backup_dotfile_path = os.path.join(
                backup_dest_path, dotfile_path_from_config
            )
            dot_path_pairs.append((installed_dotfile_path, backup_dotfile_path))

    # Copying a folder also copies everything in it, so skip paths inside other folders
    copied_folders = {
        Path(dest)
        for source, dest in dot_path_pairs
        if os.path.isdir(source) and not is_excluded_dir(source)
    }
    dot_path_pairs = [
        (source, dest)
        for source, dest in dot_path_pairs
        if copied_folders.isdisjoint(Path(dest).parents)
    ]

    # Separate dotfiles and dotfolders
    dotfolder_pairs = []
    dotfile_pairs = []
    for path_pair in dot_path_pairs:
        installed_path = path_pair[0]
        if os.path.isdir(installed_path):
            dotfolder_pairs.append(path_pair)
        else:
            dotfile_pairs.append(path_pair)

    # Print source -> dest info
    if verbose:
        print_yellow_bold("Dotfiles:")
        for source, dest in dotfile_pairs:
            print_dry_run_copy_info(source, dest)

        print_yellow_bold("\nDotfolders:")
        for source, dest in dotfolder_pairs:
            print_dry_run_copy_info(source, dest)

        if dry_run:
            return

    # Fix https://github.com/alichtman/shallow-backup/issues/230
    for dest_path in [path_pair[1] for path_pair in dotfile_pairs + dotfolder_pairs]:
        # print(f"Creating: {os.path.split(dest_path)[0]}")
        safe_mkdir(os.path.split(dest_path)[0])

    # Copying is I/O bound, so threads are enough. list() waits for each batch to
    # finish, and re-raises any unexpected exception from a worker.
    with ThreadPoolExecutor() as executor:
        print_blue_bold("Backing up dotfolders...")
        list(executor.map(lambda pair: copy_dir_if_valid(*pair), dotfolder_pairs))

        print_blue_bold("Backing up dotfiles...")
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
    path relative to the configs/ directory.
    """
    print_section_header("CONFIGS", Fore.BLUE)
    # Don't clear any directories if this is a dry run
    if not dry_run:
        overwrite_dir_prompt_if_needed(backup_path, skip)
    config = get_config()

    print_blue_bold("Backing up configs...")

    # backup config files + dirs in backup_path/<target>/
    for config_path, target in config["config_mapping"].items():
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


def backup_packages(
    backup_path, dry_run: bool = False, verbose: bool = False, skip=False
):
    """
    Creates `packages` directory and places install list text files there.
    """

    def run_cmd_if_no_dry_run(command, dest, dry_run) -> int:
        if verbose:
            print_dry_run_copy_info(f"$ {command}", dest)
        if dry_run:
            # Return -1 for any processes depending on chained successful commands (npm)
            return -1
        return run_cmd_write_stdout(command, dest)

    print_section_header("PACKAGES", Fore.BLUE)
    if not dry_run:
        overwrite_dir_prompt_if_needed(backup_path, skip)

    # brew
    print_pkg_mgr_backup("brew")
    dest = f"{backup_path}/brew_list.txt"
    command = f"brew bundle dump --file {quote(dest)}"
    if not dry_run and not run_cmd(command):
        print_yellow("brew package manager not found.")

    # ruby
    print_pkg_mgr_backup("gem")
    command = r"gem list | tail -n+1 | sed -E 's/\((default: )?(.*)\)/--version \2/'"
    dest = f"{backup_path}/gem_list.txt"
    run_cmd_if_no_dry_run(command, dest, dry_run)

    # cargo
    print_pkg_mgr_backup("cargo")
    command = (
        r"cargo install --list | grep '^\w.*:$' | sed -E 's/ v(.*):$/ --version \1/'"
    )
    dest = f"{backup_path}/cargo_list.txt"
    run_cmd_if_no_dry_run(command, dest, dry_run)

    # pip
    print_pkg_mgr_backup("pip")
    command = "pip list --format=freeze"
    dest = f"{backup_path}/pip_list.txt"
    run_cmd_if_no_dry_run(command, dest, dry_run)

    # pip3
    print_pkg_mgr_backup("pip3")
    command = "pip3 list --format=freeze"
    dest = f"{backup_path}/pip3_list.txt"
    run_cmd_if_no_dry_run(command, dest, dry_run)

    # npm
    print_pkg_mgr_backup("npm")
    command = "npm ls --global --json=true --depth=0"
    temp_file_path = f"{backup_path}/npm_temp_list.json"
    # If command is successful, go to the next parsing step.
    npm_backup_cmd_success = (
        run_cmd_if_no_dry_run(command, temp_file_path, dry_run) == 0
    )
    if npm_backup_cmd_success:
        npm_dest_file = f"{backup_path}/npm_list.txt"
        with open(temp_file_path, "r") as temp_file:
            npm_packages = json.load(temp_file).get("dependencies", {}).keys()
            if len(npm_packages) >= 1:
                with open(npm_dest_file, "w") as dest:
                    [dest.write(f"{package}\n") for package in npm_packages]
        os.remove(temp_file_path)

    # vscode extensions
    print_pkg_mgr_backup("VSCode")
    command = "code --list-extensions --show-versions"
    dest = f"{backup_path}/vscode_list.txt"
    run_cmd_if_no_dry_run(command, dest, dry_run)

    # macports
    print_pkg_mgr_backup("macports")
    command = "port installed requested"
    dest = f"{backup_path}/macports_list.txt"
    run_cmd_if_no_dry_run(command, dest, dry_run)

    # system installs
    print_pkg_mgr_backup("System Applications")
    applications_path = get_applications_dir()
    command = f"ls {applications_path}"
    dest = f"{backup_path}/system_apps_list.txt"
    run_cmd_if_no_dry_run(command, dest, dry_run)


def backup_fonts(
    backup_path: str, dry_run: bool = False, verbose: bool = False, skip: bool = False
):
    """Copies all .ttf and .otf files in the  to backup/fonts/"""
    print_section_header("FONTS", Fore.BLUE)
    if not dry_run:
        overwrite_dir_prompt_if_needed(backup_path, skip)
    print_blue("Copying '.otf' and '.ttf' fonts...")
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
        print_red("Skipping fonts backup. No fonts directory found.")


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
