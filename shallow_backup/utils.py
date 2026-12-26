from __future__ import annotations

import os
import subprocess as sp
import sys
from contextlib import contextmanager
from pathlib import Path
from re import fullmatch
from shlex import split
from shutil import Error as CopytreeError
from shutil import copyfile, copytree, move, rmtree

from colorama import Fore

from .messages import Messages
from .printing import (
    print_blue,
    print_path_blue,
    print_path_red,
    print_red,
    print_red_bold,
    prompt_yes_no,
)


def run_cmd(command: str | list):
    """
    Wrapper on subprocess.run to handle shell commands as either a list of args
    or a single string.
    """
    if not isinstance(command, list):
        command = split(command)
    output = None
    try:
        while "|" in command:
            index = command.index("|")
            first_command, command = command[:index], command[index + 1 :]
            output = sp.Popen(
                first_command,
                stdin=output.stdout if output else None,
                stdout=sp.PIPE,
                stderr=sp.DEVNULL,
            )
        return sp.run(
            command,
            # Output is captured, so nobody would see a prompt. Don't wait for an answer.
            stdin=output.stdout if output else sp.DEVNULL,
            capture_output=True,
            check=False,
        )
    except (FileNotFoundError, NotADirectoryError):
        # If package manager is missing
        # Both indicate the command is not a valid executable.
        # NotADirectoryError (ENOTDIR) can occur when the OS encounters
        # a non-directory path component while resolving the command.
        return None


def write_cmd_stdout(
    process: sp.CompletedProcess | None, command: str, filepath: str
) -> int:
    """
    Writes the stdout of a finished command to a file.
    Returns 0 on success, and -1 if the command failed.
    :param: process result of run_cmd(command)
    :param: command str representing the command that was run
    :param: filepath str file to write command's stdout to
    """
    if process and process.returncode == 0:
        with open(filepath, "w+") as f:
            f.write(process.stdout.decode("utf-8"))
        return 0
    else:
        print_path_red(Messages.COMMAND_FAILED, command)
        return -1


def run_cmd_return_bool(command: str) -> bool:
    """Run a bash command and return True if the exit code is 0, False otherwise"""
    return os.system(f"/bin/bash -c '{command}'") == 0


def evaluate_condition(
    condition: str, backup_or_reinstall: str, dotfile_path: str
) -> bool:
    """Evaluates the condition, if it exists, in bash and returns True or False, while providing output
    detailing what is going on.
    :param condition: A string that will be evaluated by bash.
    :param backup_or_reinstall: The only valid inputs are: "backup" or "reinstall"
    :param dotfile_path: Path to dotfile (relative to $HOME, or absolute) for which the condition is being evaluated
    """
    if condition:
        print_blue(
            Messages.CONDITION_DETECTED.format(
                action=backup_or_reinstall.capitalize(), path=dotfile_path
            )
        )
        condition_success = run_cmd_return_bool(condition)
        if not condition_success:
            print_blue(
                Messages.CONDITION_FALSE.format(
                    action=backup_or_reinstall.lower(), condition=condition
                )
            )
            return False
        else:
            print_blue(
                Messages.CONDITION_TRUE.format(
                    action=backup_or_reinstall.lower(), condition=condition
                )
            )
            return True
    else:
        return True


def check_if_path_is_valid_dir(abs_path):
    """Returns False is the path leads to a file, True otherwise."""
    if os.path.isfile(abs_path):
        print_path_red(Messages.PATH_IS_A_FILE, abs_path)
        print_red_bold(Messages.ENTER_A_DIRECTORY)
        return False
    return True


def safe_mkdir(directory):
    """Makes dir if it doesn't already exist, creating all intermediate directories."""
    os.makedirs(directory, exist_ok=True)


def remove_path(path: str | Path) -> None:
    """Delete a file, symlink or directory, if it exists."""
    if os.path.isdir(path) and not os.path.islink(path):
        # Nothing can be deleted from a read-only directory
        for directory, _, _ in os.walk(path):
            os.chmod(directory, 0o700)
        rmtree(path)
    elif os.path.lexists(path):
        os.remove(path)


def replace_path(source: str | Path, dest: str | Path) -> None:
    """Move source to dest, replacing anything that's there."""
    if os.path.isdir(source) and not os.path.islink(source):
        # A read-only directory can't be moved
        os.chmod(source, os.stat(source).st_mode | 0o700)
    remove_path(dest)
    safe_mkdir(Path(dest).parent)
    move(source, dest)


def mkdir_overwrite(path, keep: str | None = None):
    """
    Makes a new directory, destroying the contents of the dir at path, if it exits.
    Ensures .git and .gitignore files inside of directory are not delected.
    :param keep: Absolute path of something else in the directory that isn't deleted
    """
    if os.path.isdir(path):
        dirs = []
        files = []
        for file in os.listdir(path):
            full_path = os.path.join(path, file)
            if os.path.abspath(full_path) == keep:
                continue
            # Allow dotfiles to be a sub-repo, and protect img folder.
            if full_path.endswith(
                (".git", ".gitignore", "README.md", "img", ".pre-commit-config.yaml")
            ):
                continue

            if os.path.isdir(full_path):
                dirs.append(full_path)
            else:
                files.append(full_path)

        for file in files:
            os.remove(file)

        for directory in dirs:
            remove_path(directory)
    else:
        os.makedirs(path)


def confirm_erase_dir(path: str) -> None:
    """Exit unless the user agrees to erase the directory."""
    print_path_red(Messages.DIRECTORY_EXISTS, path)
    if not prompt_yes_no(Messages.CONFIRM_ERASE_DIR, Fore.RED):
        print_red_bold(Messages.NOT_DELETING_DATA)
        sys.exit()


def mkdir_warn_overwrite(path):
    """
    Make destination dir if path doesn't exist, confirm before overwriting if it does.
    """
    subdirs = ["dotfiles", "packages", "fonts", "configs"]
    if os.path.exists(path) and path.split("/")[-1] in subdirs:
        confirm_erase_dir(path)
        mkdir_overwrite(path)
    elif not os.path.exists(path):
        os.makedirs(path)
        print_path_blue(Messages.CREATED_DIRECTORY, path)


def overwrite_dir_prompt_if_needed(path: str, no_confirm: bool):
    """
    Prompts the user before deleting the directory if needed.
    This function lets the CLI args silence the prompts.
    :param path: absolute path
    :param no_confirm: Flag that determines if user confirmation is needed.
    """
    if no_confirm:
        mkdir_overwrite(path)
    else:
        mkdir_warn_overwrite(path)


def exit_if_dir_is_empty(backup_path: str, backup_type: str):
    """Exit if the backup_path is not a directory or contains no files."""
    if not os.path.isdir(backup_path) or not os.listdir(backup_path):
        print_red_bold(Messages.NO_BACKUP_FOUND.format(backup_type=backup_type))
        sys.exit(1)


def destroy_backup_dir(backup_path):
    """Deletes the backup directory and its content"""
    try:
        print_path_red(Messages.DELETING_BACKUP_DIR, backup_path)
        rmtree(backup_path)
    except OSError as e:
        print_red_bold(Messages.DELETE_ERROR.format(path=e.filename, error=e.strerror))


def get_abs_path_subfiles(directory: str) -> list:
    """Returns list of absolute paths of files and folders contained in a directory,
    :param directory: Absolute path to directory to search
    """
    file_paths = []
    for path, _, files in os.walk(directory):
        for name in files:
            full_path = os.path.join(path, name)
            file_paths.append(full_path)
    return file_paths


# Paths that couldn't be copied during this run, and if the backup still has an older copy
copy_errors: dict[str, bool] = {}


@contextmanager
def copy_error_summary():
    """
    List everything that couldn't be copied when the run ends, however it ends, because the
    errors printed while copying are easy to miss. The exit code is never 0 if there are any.
    """
    copy_errors.clear()
    try:
        yield
    except SystemExit as e:
        if copy_errors:
            sys.exit(e.code or 1)
        raise
    finally:
        if copy_errors:
            print_red_bold(Messages.BACKUP_INCOMPLETE.format(count=len(copy_errors)))
            for path, has_old_copy in sorted(copy_errors.items()):
                note = Messages.KEPT_OLD_COPY if has_old_copy else ""
                print_red(f" - {contract_home(path)}{note}")
            print_red_bold(Messages.BACKUP_INCOMPLETE_FIX)


def report_copy_error(src: str, error) -> None:
    copy_errors[str(src)] = False
    print_path_red(Messages.COPY_ERROR, src)
    print_red(Messages.COPY_ERROR_REASON.format(error=error))


def copyfile_with_exception_handler(src, dst):
    try:
        copyfile(src, dst)
    except OSError as e:
        report_copy_error(src, e)


def is_excluded_dir(path) -> bool:
    """Returns True for directories that should never be backed up."""
    return Path(path).name in {".Trash", ".npm", ".cache", ".rvm"}


def copy_dir_if_valid(source_dir, backup_path):
    """
    Copy dir from source_dir to backup_path, unless source_dir is an excluded directory.
    If source_dir is a git repo, its .git isn't copied: git would only commit a reference to
    the repo, without any of the files. Sockets and pipes, like the ones ssh creates in
    ~/.ssh, have no contents to copy, so they're skipped too.
    """
    if is_excluded_dir(source_dir):
        return

    def ignore(folder, names):
        paths = [Path(folder, name) for name in names]
        return [
            path.name
            for path in paths
            if (path.name == ".git" and folder == source_dir)
            or path.is_socket()
            or path.is_fifo()
        ]

    try:
        copytree(
            source_dir,
            backup_path,
            symlinks=False,
            ignore=ignore,
        )
    except CopytreeError as e:
        # copytree() copies everything it can, then raises all of the errors at once
        for src, _, error in e.args[0]:
            report_copy_error(src, error)
    except OSError as e:
        report_copy_error(source_dir, e)


def home_prefix(path):
    """
    Appends the path to the user's home path.
    :param path: Path to be appended.
    :return: (str) ~/path
    """
    home_path = os.path.expanduser("~")
    return os.path.join(home_path, path)


def expand_to_abs_path(path):
    """
    Expands relative and user's home paths to the respective absolute path. Environment
    variables found on the input path will also be expanded.
    :param path: Path to be expanded.
    :return: (str) The absolute path.
    """
    expanded_path = os.path.expanduser(path)
    expanded_path = os.path.expandvars(expanded_path)
    return os.path.abspath(expanded_path)


def contract_home(abs_path: str) -> str:
    """Replace the home directory at the start of the path with ~."""
    home = os.path.expanduser("~")
    if abs_path.startswith(home + os.sep):
        return "~" + abs_path[len(home) :]
    return abs_path


def is_inside(path: str, directory: str) -> bool:
    """Whether a path is the directory or in it. Follows symlinks."""
    return Path(path).resolve().is_relative_to(Path(directory).resolve())


def move_directory(source: str, dest: str) -> None:
    """
    Move a whole directory to a path that doesn't exist, or to an empty directory. On another
    disk, the original is only deleted once everything is copied.
    """
    # Moving a symlink would leave the files behind
    real_source, real_dest = os.path.realpath(source), os.path.realpath(dest)
    os.makedirs(os.path.dirname(real_dest), exist_ok=True)
    if os.path.isdir(real_dest):
        os.rmdir(real_dest)
    move(real_source, real_dest)
    if os.path.islink(source):
        os.unlink(source)


def find_local_repo(url_or_path: str) -> str | None:
    """Absolute path of a git repo on disk that has its files checked out, or None for a URL."""
    path = expand_to_abs_path(url_or_path)
    return path if os.path.exists(os.path.join(path, ".git")) else None


def strip_home(full_path):
    """Removes the path to $HOME from the front of the absolute path, if it's there"""
    home_path = os.path.expanduser("~")
    if full_path.startswith(home_path):
        return full_path.replace(home_path + "/", "")
    else:
        return full_path


def to_repo_path(config_path: str) -> str:
    """
    Where a dotfile is stored, relative to the dotfiles directory.
    `/etc/zshenv` -> `:etc/zshenv`. Paths relative to $HOME stay as they are.
    """
    if config_path.startswith("/"):
        return ":" + config_path[1:].rstrip("/")
    return config_path.rstrip("/")


def installed_path(repo_path: str, home: str) -> str:
    """Where a stored dotfile is installed. The reverse of to_repo_path()."""
    if repo_path.startswith(":"):
        return "/" + repo_path[1:]
    return os.path.join(home, repo_path)


def find_path_for_permission_error_reporting(path_maybe_containing_git_dir: str):
    """Given a path containing a git directory, return the path to the git dir.
     This will be used to create a set of git dirs we ran into errors while reinstalling.
     ~/.config/zsh/.zinit/plugins/changyuheng---zsh-interactive-cd/.git/objects/62/5373abf600839f2fdcd5c6d13184a1fe6dc708
    will turn into
    ~/.config/zsh/.zinit/plugins/changyuheng---zsh-interactive-cd/.git"""

    if not fullmatch(".*/.git/(.*/)?objects/.*", path_maybe_containing_git_dir):
        return path_maybe_containing_git_dir

    candidate_for_git_repo_home = Path(path_maybe_containing_git_dir).parent
    while candidate_for_git_repo_home.name != ".git":
        candidate_for_git_repo_home = candidate_for_git_repo_home.parent

    return str(candidate_for_git_repo_home)
