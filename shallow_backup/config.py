import json
import os
import re
import stat
import sys
from functools import lru_cache
from os import chmod, environ, path

from .compatibility import get_config_paths
from .constants import ProjInfo
from .messages import Messages
from .printing import (
    print_path_blue,
    print_path_red,
    print_red_bold,
)
from .utils import (
    contract_home,
    expand_to_abs_path,
    safe_mkdir,
    strip_home,
    to_repo_path,
)


class ConfigKeys:
    """Names of the keys in the config file."""

    # MANAGE_DOTFILES or MANAGE_EVERYTHING. Only needed to choose if both paths are set.
    MANAGE = "manage"
    BACKUP_PATH = "backup_path"
    # Turns on dotfiles-only mode, unless MANAGE says otherwise
    DOTFILES_PATH = "dotfiles_path"
    DOTFILES = "dotfiles"
    # Options of each path in DOTFILES
    BACKUP_CONDITION = "backup_condition"
    REINSTALL_CONDITION = "reinstall_condition"
    CONFIG_MAPPING = "config_mapping"
    ROOT_GITIGNORE = "root-gitignore"
    DOTFILES_GITIGNORE = "dotfiles-gitignore"
    # Replaced by ROOT_GITIGNORE in v4.0
    DEFAULT_GITIGNORE = "default-gitignore"
    AI_TOOL = "ai_tool"
    AUTO_BACKUPS = "auto-backups"
    # Options of AUTO_BACKUPS
    AUTO_BACKUPS_INTERVAL = "interval"
    AUTO_BACKUPS_PUSH = "auto-push-to-remote"
    LOWEST_SUPPORTED_VERSION = "lowest_supported_version"


# Values of ConfigKeys.MANAGE
MANAGE_DOTFILES = "dotfiles"
MANAGE_EVERYTHING = "everything"

PATH_KEYS = (ConfigKeys.DOTFILES_PATH, ConfigKeys.BACKUP_PATH)
# They go first in the config, in this order
FIRST_KEYS = (ConfigKeys.MANAGE, *PATH_KEYS)


def get_xdg_config_path() -> str:
    """Returns path to $SHALLOW_BACKUP_CONFIG_DIR (if set), $XDG_CONFIG_HOME, or ~/.config if none of those exist."""
    return (
        environ.get("SHALLOW_BACKUP_CONFIG_DIR")
        or environ.get("XDG_CONFIG_HOME")
        or path.join(path.expanduser("~"), ".config")
    )


def get_default_backup_path() -> str:
    """Where a full backup goes by default: in $XDG_DATA_HOME, or ~/.local/share if it isn't set."""
    data_home = environ.get("XDG_DATA_HOME") or path.join(
        path.expanduser("~"), ".local", "share"
    )
    return path.join(data_home, "shallow-backup")


def get_default_dotfiles_path() -> str:
    """Where a dotfiles repo goes by default. It's where a full backup has its dotfiles, too."""
    return path.join(get_default_backup_path(), "dotfiles")


def get_backup_path(config: dict) -> str:
    """Absolute path of the full backup. The key is optional, and unused in dotfiles-only mode."""
    return expand_to_abs_path(
        config.get(ConfigKeys.BACKUP_PATH) or get_default_backup_path()
    )


def managed_dotfiles_path(config: dict) -> str | None:
    """The dotfiles repo, if it's the only thing to manage. None for a full backup."""
    if config.get(ConfigKeys.MANAGE) == MANAGE_EVERYTHING:
        return None
    return config.get(ConfigKeys.DOTFILES_PATH)


def check_managed(config: dict) -> None:
    """Exit if it isn't clear what to manage. A wrong guess could back up too much."""
    value = config.get(ConfigKeys.MANAGE)
    if value not in (None, MANAGE_DOTFILES, MANAGE_EVERYTHING):
        print_red_bold(Messages.INVALID_MANAGE.format(value=json.dumps(value)))
        sys.exit(1)
    if value == MANAGE_DOTFILES and not config.get(ConfigKeys.DOTFILES_PATH):
        print_red_bold(Messages.MANAGE_WITHOUT_DOTFILES_PATH)
        sys.exit(1)


@lru_cache(maxsize=1)
def get_config_path() -> str:
    """
    Detects if in testing or prod env, and returns the right config path.
    :return: Path to config.
    """
    test_config_path = environ.get("SHALLOW_BACKUP_TEST_CONFIG_PATH", None)
    legacy_config_path = path.join(get_xdg_config_path(), "shallow-backup.conf")
    new_config_path = path.join(get_xdg_config_path(), "shallow-backup.json")
    if test_config_path:
        return test_config_path
    elif path.exists(legacy_config_path):
        return legacy_config_path
    else:
        return new_config_path


def config_repo_path() -> str:
    """Where the config is stored, relative to the dotfiles directory."""
    return to_repo_path(strip_home(get_config_path()))


def get_config() -> dict:
    """
    :return Config.
    """
    config_path = get_config_path()
    with open(config_path) as file:
        try:
            config = json.load(file)
        except json.decoder.JSONDecodeError:
            print_red_bold(Messages.INVALID_CONFIG_SYNTAX.format(path=config_path))
            sys.exit(1)
    return config


def write_config(config, formatting_from: str | None = None) -> None:
    """
    Write to config file, keeping the formatting of the existing one. The paths go first, next
    to each other, because one of them can make the other one unused.
    :param formatting_from: Use the formatting of this file instead.
    """
    config_path = get_config_path()
    formatting_from = formatting_from or config_path
    existing = ""
    if path.exists(formatting_from):
        with open(formatting_from) as file:
            existing = file.read()
    indent = re.search(r"^([ \t]+)\S", existing, re.MULTILINE)
    first = {key: config[key] for key in FIRST_KEYS if key in config}
    text = json.dumps(
        {**first, **config},
        indent=indent.group(1) if indent else 4,
        ensure_ascii=existing.isascii(),
    )
    with open(config_path, "w") as file:
        file.write(text + ("\n" if existing.endswith("\n") else ""))


def parse_config(contents: bytes) -> dict:
    try:
        config = json.loads(contents)
    except ValueError:
        return {}
    return config if isinstance(config, dict) else {}


def move_paths_to_top() -> None:
    """If the config has both paths, make sure that they're next to each other at the top."""
    config = get_config()
    first = [key for key in FIRST_KEYS if key in config]
    both_paths = all(key in config for key in PATH_KEYS)
    if both_paths and list(config)[: len(first)] != first:
        try:
            write_config(config)
        except PermissionError:
            return  # It's only cosmetic
        print_path_blue(Messages.MOVED_CONFIG_PATHS, get_config_path())


def add_config_value(text: str, key: str, value) -> str:
    """
    Set a top level key that is missing or null, without changing anything else in the file.
    :param text: Contents of a config file.
    """
    expected = {**json.loads(text), key: value}
    name, new_value = json.dumps(key), json.dumps(value)
    if key in json.loads(text):
        result = re.sub(
            rf"({re.escape(name)}\s*:\s*)null", rf"\g<1>{new_value}", text, count=1
        )
    else:
        before, _, after = text.rpartition("}")
        body = before.rstrip()
        indent = re.search(r"^([ \t]+)\S", text, re.MULTILINE)
        separator = "\n" + indent.group(1) if indent else " "
        comma = "" if body.endswith("{") else ","
        end = before[len(body) :]
        result = f"{body}{comma}{separator}{name}: {new_value}{end}}}{after}"
    if json.loads(result) != expected:
        raise ValueError(Messages.CANNOT_ADD_CONFIG_KEY.format(key=key))
    return result


def get_default_config() -> dict:
    """Returns a default, platform specific config."""
    return {
        ConfigKeys.BACKUP_PATH: contract_home(get_default_backup_path()),
        ConfigKeys.DOTFILES: {
            ".bash_profile": {
                ConfigKeys.BACKUP_CONDITION: "",
                ConfigKeys.REINSTALL_CONDITION: "",
            },
            ".bashrc": {},
            ".config/git": {},
            ".config/nvim": {},
            ".config/tmux": {},
            ".config/zsh": {},
            ".gitconfig": {},
            ".profile": {},
            ".pypirc": {},
            ".ssh": {},
            ".tmux.conf": {},
            ".vimrc": {},
            ".zprofile": {},
            ".zshenv": {},
            ".zshrc": {},
            f"{strip_home(get_config_path())}": {},
        },
        ConfigKeys.ROOT_GITIGNORE: ["dotfiles/.ssh", "dotfiles/.pypirc", ".DS_Store"],
        ConfigKeys.DOTFILES_GITIGNORE: [
            ".ssh",
            ".pypirc",
            ".DS_Store",
        ],
        ConfigKeys.CONFIG_MAPPING: get_config_paths(),
        ConfigKeys.LOWEST_SUPPORTED_VERSION: ProjInfo.VERSION,
    }


def safe_create_config() -> None:
    """
    Creates config file (with 644 permissions) if it doesn't exist already. Prompts to update
    it if an outdated version is detected.
    """
    backup_config_path = get_config_path()
    # If it doesn't exist, create it.
    if not os.path.exists(backup_config_path):
        print_path_blue(Messages.CREATING_CONFIG, backup_config_path)
        backup_config = get_default_config()
        safe_mkdir(os.path.split(backup_config_path)[0])
        write_config(backup_config)
        # $ chmod 644 config_file
        chmod(
            get_config_path(), stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH
        )


def check_insecure_config_permissions() -> bool:
    """Checks to see if group/others can write to config file.
    Returns: True if they can, False otherwise."""
    config_path = get_config_path()
    mode = os.stat(config_path).st_mode
    if mode & stat.S_IWOTH or mode & stat.S_IWGRP:
        print_red_bold(Messages.INSECURE_CONFIG_PERMISSIONS.format(path=config_path))
        return True
    else:
        return False


def delete_config_file() -> None:
    """Delete config file."""
    config_path = get_config_path()
    if os.path.isfile(config_path):
        print_red_bold(Messages.DELETING_CONFIG)
        os.remove(config_path)
    else:
        print_red_bold(Messages.NO_CONFIG_FOUND)


def add_dot_path_to_config(backup_config: dict, file_path: str) -> dict:
    """
    Add dotfile to config with default reinstall and backup conditions.
    Exit if the file_path parameter is invalid.
    :backup_config: dict representing current config
    :file_path:		str  relative or absolute path of file to add to config
    :return new backup config
    """
    abs_path = path.abspath(file_path)
    if not path.exists(abs_path):
        print_path_red(Messages.INVALID_FILE_PATH, abs_path)
        return backup_config
    else:
        stripped_home_path = strip_home(abs_path)
        print_path_blue(Messages.ADDED_PATH, contract_home(abs_path))
        backup_config[ConfigKeys.DOTFILES].setdefault(stripped_home_path, {})
    return backup_config


def edit_config():
    """
    Open the config in the default editor
    """
    config_path = get_config_path()
    editor = os.environ.get("EDITOR", "vim")
    os.system(f"{editor} {config_path}")
