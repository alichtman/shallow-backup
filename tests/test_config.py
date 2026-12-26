import os
import sys

from .testing_utility_functions import (
    FAKE_HOME_DIR,
    clean_up_dirs_and_env_vars,
    setup_dirs_and_env_vars_and_create_config,
)

sys.path.insert(0, "../shallow_backup")
from shallow_backup.config import (
    add_dot_path_to_config,
    check_insecure_config_permissions,
    get_config,
    get_config_path,
    write_config,
)
from shallow_backup.utils import strip_home


class TestConfigMethods:
    """Test the config methods."""

    @staticmethod
    def setup_method():
        setup_dirs_and_env_vars_and_create_config()

    @staticmethod
    def teardown_method():
        clean_up_dirs_and_env_vars()

    def test_add_path(self):
        config = get_config()
        home_path = os.path.expanduser("~")
        invalid_path = "some_random_nonexistent_path"
        path_to_add = os.path.join(home_path, invalid_path)
        new_config = add_dot_path_to_config(config, path_to_add)
        assert strip_home(invalid_path) not in new_config["dotfiles"]

        valid_path = "valid"
        path_to_add = os.path.join(FAKE_HOME_DIR, valid_path)
        os.mkdir(path_to_add)
        new_config = add_dot_path_to_config(config, path_to_add)
        from pprint import pprint

        pprint(new_config)
        stripped_home_path = strip_home(path_to_add)
        assert stripped_home_path in new_config["dotfiles"]
        assert isinstance(new_config["dotfiles"][stripped_home_path], dict)

    def test_detect_insecure_config_permissions(self):
        print(f"Testing config path: {get_config_path()}")
        os.chmod(get_config_path(), 0o777)
        assert check_insecure_config_permissions()

    def test_secure_config_created_by_default(self):
        print(f"Testing config path: {get_config_path()}")
        assert not check_insecure_config_permissions()


def test_write_config_keeps_the_formatting(tmp_path, monkeypatch):
    config = tmp_path / "config.json"
    monkeypatch.setattr("shallow_backup.config.get_config_path", lambda: str(config))
    config.write_text('{\n  "a": 1\n}\n')
    write_config({"a": 1, "b": 2})
    assert config.read_text() == '{\n  "a": 1,\n  "b": 2\n}\n'


def test_vscode_snippets_default_path_uses_lowercase(monkeypatch):
    from shallow_backup.compatibility import get_config_paths

    monkeypatch.setattr("shallow_backup.compatibility.get_home", lambda: "/home/user")
    for os_name, expected in (
        ("darwin", "/home/user/Library/Application Support/Code/User/snippets"),
        ("linux", "/home/user/.config/Code/User/snippets"),
    ):
        monkeypatch.setattr(
            "shallow_backup.compatibility.get_os_name", lambda name=os_name: name
        )
        paths = get_config_paths()
        assert paths[expected] == "vscode/Snippets"
