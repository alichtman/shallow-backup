import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from shlex import quote
from shutil import SameFileError, copy, copyfile, copytree, which

from colorama import Fore

from .compatibility import get_fonts_dir, get_os_name
from .config import ConfigKeys, get_config
from .messages import Messages
from .printing import (
    print_blue_bold,
    print_dry_run_copy_info,
    print_list_pretty,
    print_pkg_mgr_reinstall,
    print_red_bold,
    print_section_header,
    print_yellow,
    print_yellow_bold,
)
from .utils import (
    evaluate_condition,
    exit_if_dir_is_empty,
    expand_to_abs_path,
    find_path_for_permission_error_reporting,
    get_abs_path_subfiles,
    installed_path,
    run_cmd,
    safe_mkdir,
    to_repo_path,
)


def find_dotfiles_to_reinstall(dots_path: str) -> list[str]:
    """Get the full paths of ALL files to reinstall, including the ones in folders."""
    dotfiles_to_reinstall = []
    for dotfile_path_from_config, options in get_config()[ConfigKeys.DOTFILES].items():
        # Evaluate condition, if specified. Skip if the command doesn't return true.
        condition_success = evaluate_condition(
            condition=options.get(ConfigKeys.REINSTALL_CONDITION, ""),
            backup_or_reinstall="reinstall",
            dotfile_path=dotfile_path_from_config,
        )
        if not condition_success:
            continue

        real_path_dotfile = os.path.join(
            dots_path, to_repo_path(dotfile_path_from_config)
        )
        if os.path.isfile(real_path_dotfile):
            dotfiles_to_reinstall.append(real_path_dotfile)
        else:
            dotfiles_to_reinstall.extend(get_abs_path_subfiles(real_path_dotfile))
    return dotfiles_to_reinstall


def reinstall_dotfiles(
    dots_path: str,
    home_path: str = os.path.expanduser("~"),
    dry_run: bool = False,
    verbose: bool = False,
    skip: str | None = None,
) -> bool:
    """
    Reinstall all dotfiles and folders by copying them from dots_path
    to a path relative to home_path, or to an absolute path.
    :param skip: Path of an installed file to leave alone.
    :return: Whether that file would have been installed.
    """
    exit_if_dir_is_empty(dots_path, "dotfile")
    print_section_header(Messages.REINSTALLING_DOTFILES_HEADER, Fore.BLUE)

    # Format: [(source, dest), ... ]
    full_path_dotfiles_to_reinstall = [
        (
            Path(source),
            Path(installed_path(os.path.relpath(source, dots_path), home_path)),
        )
        for source in find_dotfiles_to_reinstall(dots_path)
    ]

    reinstallation_error_count = 0
    files_with_permission_errors = set()
    skipped = False
    # Copy files from backup to system
    for dot_source, dot_dest in full_path_dotfiles_to_reinstall:
        if skip and os.path.abspath(dot_dest) == os.path.abspath(skip):
            skipped = True
            if not dry_run:
                continue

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
                Messages.PARENT_IS_A_FILE.format(
                    parent_dir=parent_dir, dest=dot_dest, dest_parent=dot_dest.parent
                )
            )
            reinstallation_error_count += 1
            continue

        # copy() would put the file inside the directory
        if dot_dest.is_dir():
            print(Messages.DEST_IS_A_DIRECTORY.format(dest=dot_dest))
            reinstallation_error_count += 1
            continue

        try:
            safe_mkdir(dot_dest.parent)
            copy(dot_source, dot_dest)
        except SameFileError:
            # The installed file is a symlink to the one in the repo
            continue
        except PermissionError as err:
            files_with_permission_errors.add(
                find_path_for_permission_error_reporting(err.filename)
            )
        except OSError as err:
            print_red_bold(Messages.REINSTALL_ERROR.format(error=err))

    if reinstallation_error_count != 0:
        print_red_bold(Messages.MANUAL_RESOLUTION_NEEDED)

    num_permission_errors = len(files_with_permission_errors)
    if num_permission_errors != 0:
        print_red_bold(Messages.PERMISSION_ERRORS.format(count=num_permission_errors))
        print_list_pretty(sorted(files_with_permission_errors))

    print_section_header(Messages.DOTFILES_REINSTALLED_HEADER, Fore.BLUE)
    return skipped


def reinstall_fonts(fonts_path: str, dry_run: bool = False, verbose: bool = False):
    """Reinstall all fonts."""
    exit_if_dir_is_empty(fonts_path, "font")
    print_section_header(Messages.REINSTALLING_FONTS_HEADER, Fore.BLUE)

    # Copy every file in fonts_path to ~/Library/Fonts
    for font in get_abs_path_subfiles(fonts_path):
        fonts_dir = get_fonts_dir()
        dest_path = os.path.join(fonts_dir, font.split("/")[-1])
        if verbose:
            print_dry_run_copy_info(font, dest_path)
            if dry_run:
                continue
        copyfile(font, dest_path)
    print_section_header(Messages.FONTS_REINSTALLED_HEADER, Fore.BLUE)


def reinstall_configs(configs_path: str, dry_run: bool = False, verbose: bool = False):
    """Reinstall all configs from the backup."""
    exit_if_dir_is_empty(configs_path, "config")
    print_section_header(Messages.REINSTALLING_CONFIGS_HEADER, Fore.BLUE)

    config = get_config()
    for dest_path, backup_loc in config[ConfigKeys.CONFIG_MAPPING].items():
        dest_path = expand_to_abs_path(dest_path)
        source_path = expand_to_abs_path(os.path.join(configs_path, backup_loc))

        if verbose:
            print_dry_run_copy_info(source_path, dest_path)
            if dry_run:
                continue

        if os.path.isdir(source_path):
            copytree(source_path, dest_path, dirs_exist_ok=True)
        elif os.path.isfile(source_path):
            safe_mkdir(os.path.dirname(dest_path))
            copyfile(source_path, dest_path)

    print_section_header(Messages.CONFIGS_REINSTALLED_HEADER, Fore.BLUE)


def print_reinstall_failures(
    failures: list[tuple[str, str, str]], max_error_lines: int = 20
):
    """Print the commands that failed and their errors, grouped by package manager.
    :param failures: list of (package manager, command, error output)
    :param max_error_lines: Only the end of longer errors is shown.
    """
    print_red_bold(Messages.PACKAGES_NOT_REINSTALLED)
    previous_pm = None
    for pm, command, error in failures:
        if pm != previous_pm:
            print_red_bold(f"\n{pm}")
            previous_pm = pm
        print_yellow(f"  $ {command}")
        lines = error.splitlines()
        if len(lines) > max_error_lines:
            print(
                Messages.EARLIER_LINES_HIDDEN.format(count=len(lines) - max_error_lines)
            )
        for line in lines[-max_error_lines:]:
            print(f"    {line}")


def find_package_managers(packages_path: str) -> set[str]:
    """Figure out which install lists they have saved."""
    supported = {
        "gem",
        "cargo",
        "npm",
        "pip",
        "pip3",
        "brew",
        "vscode",
        "snap",
        "macports",
    }
    return {file.split("_")[0] for file in os.listdir(packages_path)} & supported


def get_install_commands(pm: str, packages_path: str) -> list[str]:
    """Returns the commands that reinstall the saved packages of a package manager."""
    package_list = f"{packages_path}/{pm}_list.txt"
    if pm == "brew":
        return [f"brew bundle install --file {quote(package_list)}"]
    if pm == "npm":
        return [f"cat {quote(package_list)} | xargs npm install -g"]
    if pm in ("pip", "pip3"):
        return [f"{pm} install -r {quote(package_list)}"]
    # Install one package at a time, so that errors can be matched to packages
    install = "code --install-extension" if pm == "vscode" else f"{pm} install"
    # snap can't ask for a password itself, because its stdin isn't a terminal. Don't ask
    # for one if snap isn't on this computer.
    if pm == "snap" and os.geteuid() != 0 and which("snap"):
        install = f"sudo {install}"
    with open(package_list, "r") as file:
        return [f"{install} {package.strip()}" for package in file if package.strip()]


def run_install_commands(
    commands: list[tuple[str, str]],
) -> list[tuple[str, str, str]]:
    """Run (package manager, command) pairs, one at a time, and return the failures."""
    # Format: [(package manager, command, error output), ...]
    failures = []
    missing = set()
    for pm, command in commands:
        # The rest of its commands would fail in the same way
        if pm in missing:
            continue
        process = run_cmd(command)
        if process is None:
            failures.append((pm, command, Messages.COMMAND_NOT_FOUND))
            missing.add(pm)
        elif process.returncode != 0:
            # Some tools print their errors to stdout
            error = process.stderr.strip() or process.stdout.strip()
            failures.append((pm, command, error.decode(errors="replace")))
    return failures


def reinstall_packages(
    packages_path: str, dry_run: bool = False, verbose: bool = False
):
    """Reinstall all packages from the files in backup/installs."""

    exit_if_dir_is_empty(packages_path, "package")
    print_section_header(Messages.REINSTALLING_PACKAGES_HEADER, Fore.BLUE)

    package_mgrs = find_package_managers(packages_path)
    print_blue_bold(Messages.PACKAGE_MANAGERS_FOUND)
    for mgr in package_mgrs:
        print_yellow(f"\t{mgr}")
    print()

    if "macports" in package_mgrs:
        print_red_bold(Messages.MACPORTS_NOT_SUPPORTED)
    if "snap" in package_mgrs and get_os_name() != "linux":
        print_yellow(Messages.SNAPS_ONLY_ON_LINUX)
        package_mgrs.remove("snap")
    commands = {
        pm: get_install_commands(pm, packages_path)
        for pm in package_mgrs - {"macports"}
    }

    # brew and snap go first, because they can install or upgrade the tools and languages
    # that the other package managers need. The rest don't conflict, except for pip and
    # pip3, which often share an environment.
    stages = [
        [["brew"], ["snap"]],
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
                group_commands = [
                    [(pm, command) for pm in group for command in commands.get(pm, [])]
                    for group in groups
                ]
                for group_failures in executor.map(
                    run_install_commands, group_commands
                ):
                    failures.extend(group_failures)

    if failures:
        print_reinstall_failures(failures)

    print_section_header(Messages.PACKAGES_REINSTALLED_HEADER, Fore.BLUE)


def reinstall_all(
    dotfiles_path: str,
    packages_path: str,
    fonts_path: str,
    configs_path: str,
    dry_run: bool = False,
    verbose: bool = False,
):
    """Call all reinstallation methods."""
    reinstall_dotfiles(dotfiles_path, dry_run=dry_run, verbose=verbose)
    reinstall_packages(packages_path, dry_run=dry_run, verbose=verbose)
    reinstall_fonts(fonts_path, dry_run=dry_run, verbose=verbose)
    reinstall_configs(configs_path, dry_run=dry_run, verbose=verbose)
