import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from shlex import quote
from shutil import copy, copyfile, copytree

from colorama import Fore, Style

from .compatibility import *
from .config import get_config
from .printing import *
from .utils import (
    evaluate_condition,
    exit_if_dir_is_empty,
    find_path_for_permission_error_reporting,
    get_abs_path_subfiles,
    run_cmd,
    safe_mkdir,
)

# NOTE: Naming convention is like this since the CLI flags would otherwise
#       conflict with the function names.


def reinstall_dots_sb(
    dots_path: str,
    home_path: str = os.path.expanduser("~"),
    dry_run: bool = False,
    verbose: bool = False,
):
    """Reinstall all dotfiles and folders by copying them from dots_path
    to a path relative to home_path, or to an absolute path."""
    exit_if_dir_is_empty(dots_path, "dotfile")
    print_section_header("REINSTALLING DOTFILES", Fore.BLUE)

    # Get paths of ALL files that we will be reinstalling from config.
    # 	If .ssh is in the config, full paths of all dots_path/.ssh/* files
    # 	will be in dotfiles_to_reinstall
    config = get_config()["dotfiles"]

    dotfiles_to_reinstall = []
    for dotfile_path_from_config, options in config.items():
        # Evaluate condition, if specified. Skip if the command doesn't return true.
        condition_success = evaluate_condition(
            condition=options.get("reinstall_condition", ""),
            backup_or_reinstall="reinstall",
            dotfile_path=dotfile_path_from_config,
        )
        if not condition_success:
            continue

        if dotfile_path_from_config.startswith("/"):
            dotfile_path_from_config = ":" + dotfile_path_from_config[1:]

        real_path_dotfile = os.path.join(dots_path, dotfile_path_from_config)
        if os.path.isfile(real_path_dotfile):
            dotfiles_to_reinstall.append(real_path_dotfile)
        else:
            subfiles_to_add = get_abs_path_subfiles(real_path_dotfile)
            dotfiles_to_reinstall.extend(subfiles_to_add)

    reinstallation_error_count = 0
    # Create list of tuples containing source and dest paths for dotfile reinstallation
    # The absolute file paths prepended with ':' are converted back to valid paths
    # Format: [(source, dest), ... ]
    full_path_dotfiles_to_reinstall = []
    for source in dotfiles_to_reinstall:
        # If it's an absolute path, dest is the corrected path
        abs_path_start = os.path.join(dots_path, ":")
        if source.startswith(abs_path_start):
            dest = "/" + source[len(abs_path_start) :]
        else:
            # Otherwise, it should go in a path relative to the home path
            dest = source.replace(dots_path, home_path + "/")
        full_path_dotfiles_to_reinstall.append((Path(source), Path(dest)))

    files_with_permission_errors = set()
    # Copy files from backup to system
    for dot_source, dot_dest in full_path_dotfiles_to_reinstall:
        if verbose:
            print_dry_run_copy_info(dot_source, dot_dest)
            if dry_run:
                continue

        # Create dest parent dir if it doesn't exist
        # One case that this can fail is if dot_dest.parent is a FILE. We will try-catch this case specifically.
        # https://github.com/alichtman/shallow-backup/issues/343#issuecomment-2120024456
        parent_dir = dot_dest.parent
        if os.path.isfile(parent_dir):
            print(
                f"{Fore.RED}{Style.BRIGHT}ERROR: {Style.NORMAL}{parent_dir}{Style.BRIGHT} is a file, however, this reinstallation process attempts to create {Style.NORMAL}{dot_dest}{Style.BRIGHT}, which would use that path as a directory. You will have to manually remediate this issue (likely by renaming or moving {Style.NORMAL}{dot_dest.parent}{Style.BRIGHT}){Style.NORMAL}{Style.RESET_ALL}"
            )
            reinstallation_error_count += 1
            continue

        safe_mkdir(dot_dest.parent)
        try:
            copy(dot_source, dot_dest)
        except PermissionError as err:
            files_with_permission_errors.add(
                find_path_for_permission_error_reporting(err.filename)
            )
        except FileNotFoundError as err:
            print_red_bold(f"ERROR: {err}")

    if reinstallation_error_count != 0:
        print_red_bold("\nSome errors which require manual resolution detected.")

    num_permission_errors = len(files_with_permission_errors)
    if num_permission_errors != 0:
        print_red_bold(
            f"\n{num_permission_errors} permission errors detected. Most of the time, this is not a problem.\nGit repos will have some read-only files, and will prevent you from writing to them without using sudo.\nAdditionally, some package managers (like zcomet, etc) make their install files read-only.\nYou should update these files using the respective tools that created them.\nThe following paths were problematic:"
        )
        print_list_pretty(sorted(files_with_permission_errors))

    print_section_header("DOTFILE REINSTALLATION COMPLETED", Fore.BLUE)


def reinstall_fonts_sb(fonts_path: str, dry_run: bool = False, verbose: bool = False):
    """Reinstall all fonts."""
    exit_if_dir_is_empty(fonts_path, "font")
    print_section_header("REINSTALLING FONTS", Fore.BLUE)

    # Copy every file in fonts_path to ~/Library/Fonts
    for font in get_abs_path_subfiles(fonts_path):
        fonts_dir = get_fonts_dir()
        dest_path = os.path.join(fonts_dir, font.split("/")[-1])
        if verbose:
            print_dry_run_copy_info(font, dest_path)
            if dry_run:
                continue
        copyfile(font, dest_path)
    print_section_header("FONT REINSTALLATION COMPLETED", Fore.BLUE)


def reinstall_configs_sb(
    configs_path: str, dry_run: bool = False, verbose: bool = False
):
    """Reinstall all configs from the backup."""
    exit_if_dir_is_empty(configs_path, "config")
    print_section_header("REINSTALLING CONFIG FILES", Fore.BLUE)

    config = get_config()
    for dest_path, backup_loc in config["config_mapping"].items():
        source_path = os.path.join(configs_path, backup_loc)

        if verbose:
            print_dry_run_copy_info(source_path, dest_path)
            if dry_run:
                continue

        if os.path.isdir(source_path):
            copytree(source_path, dest_path, dirs_exist_ok=True)
        elif os.path.isfile(source_path):
            safe_mkdir(os.path.dirname(dest_path))
            copyfile(source_path, dest_path)

    print_section_header("CONFIG REINSTALLATION COMPLETED", Fore.BLUE)


def print_reinstall_failures(
    failures: list[tuple[str, str, str]], max_error_lines: int = 20
):
    """Print the commands that failed and their errors, grouped by package manager.
    :param failures: list of (package manager, command, error output)
    :param max_error_lines: Only the end of longer errors is shown.
    """
    print_red_bold("\nSome packages may not have been reinstalled:")
    previous_pm = None
    for pm, command, error in failures:
        if pm != previous_pm:
            print_red_bold(f"\n{pm}")
            previous_pm = pm
        print_yellow(f"  $ {command}")
        lines = error.splitlines()
        if len(lines) > max_error_lines:
            print(f"    ... ({len(lines) - max_error_lines} earlier lines hidden)")
        for line in lines[-max_error_lines:]:
            print(f"    {line}")


def reinstall_packages_sb(
    packages_path: str, dry_run: bool = False, verbose: bool = False
):
    """Reinstall all packages from the files in backup/installs."""

    exit_if_dir_is_empty(packages_path, "package")
    print_section_header("REINSTALLING PACKAGES", Fore.BLUE)

    # Figure out which install lists they have saved
    package_mgrs = set()
    for file in os.listdir(packages_path):
        manager = file.split("_")[0].replace("-", " ")
        if manager in [
            "gem",
            "cargo",
            "npm",
            "pip",
            "pip3",
            "brew",
            "vscode",
            "macports",
        ]:
            package_mgrs.add(file.split("_")[0])

    print_blue_bold("Package Manager Backups Found:")
    for mgr in package_mgrs:
        print_yellow(f"\t{mgr}")
    print()

    def reinstall(managers) -> list[tuple[str, str, str]]:
        """Run the commands for each of these package managers, one at a time.
        Returns (package manager, command, error output) for each failure."""
        failures = []
        for pm in managers:
            for command in commands.get(pm, []):
                process = run_cmd(command)
                if process is None:
                    failures.append(
                        (pm, command, "Command not found. Is it installed?")
                    )
                    # The rest of its commands would fail in the same way
                    break
                if process.returncode != 0:
                    # Some tools print their errors to stdout
                    error = process.stderr.strip() or process.stdout.strip()
                    failures.append((pm, command, error.decode(errors="replace")))
        return failures

    # Construct reinstallation commands
    commands = {}
    for pm in package_mgrs:
        package_list = quote(f"{packages_path}/{pm}_list.txt")
        if pm == "brew":
            commands[pm] = [f"brew bundle install --file {package_list}"]
        elif pm == "npm":
            commands[pm] = [f"cat {package_list} | xargs npm install -g"]
        elif pm in ("pip", "pip3"):
            commands[pm] = [f"{pm} install -r {package_list}"]
        elif pm in ("gem", "cargo", "vscode"):
            # Install one package at a time, so that errors can be matched to packages
            install = "code --install-extension" if pm == "vscode" else f"{pm} install"
            with open(f"{packages_path}/{pm}_list.txt", "r") as file:
                commands[pm] = [
                    f"{install} {package.strip()}"
                    for package in file
                    if package.strip()
                ]
        elif pm == "macports":
            print_red_bold("WARNING: Macports reinstallation is not supported.")

    # brew goes first, by itself, because it can install or upgrade the tools and
    # languages that the other package managers need. The rest don't conflict, except
    # for pip and pip3, which often share an environment.
    stages = [
        [["brew"]],
        [["gem"], ["cargo"], ["npm"], ["vscode"], ["pip", "pip3"]],
    ]
    failures = []
    for groups in stages:
        for pm in [pm for group in groups for pm in group if pm in commands]:
            print_pkg_mgr_reinstall(pm)
            if verbose:
                for command in commands[pm]:
                    print_yellow_bold(f"$ {command}")
        if not dry_run:
            with ThreadPoolExecutor(max_workers=len(groups)) as executor:
                for group_failures in executor.map(reinstall, groups):
                    failures.extend(group_failures)

    if failures:
        print_reinstall_failures(failures)

    print_section_header("PACKAGE REINSTALLATION COMPLETED", Fore.BLUE)


def reinstall_all_sb(
    dotfiles_path: str,
    packages_path: str,
    fonts_path: str,
    configs_path: str,
    dry_run: bool = False,
    verbose: bool = False,
):
    """Call all reinstallation methods."""
    reinstall_dots_sb(dotfiles_path, dry_run=dry_run, verbose=verbose)
    reinstall_packages_sb(packages_path, dry_run=dry_run, verbose=verbose)
    reinstall_fonts_sb(fonts_path, dry_run=dry_run, verbose=verbose)
    reinstall_configs_sb(configs_path, dry_run=dry_run, verbose=verbose)
