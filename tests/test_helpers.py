import os

import pytest

from shallow_backup import compatibility, config, utils
from shallow_backup.printing import print_dry_run_copy_info


@pytest.fixture
def no_test_config(sandbox, monkeypatch):
    """Resolve the config path the way a real run does."""
    monkeypatch.delenv("SHALLOW_BACKUP_TEST_CONFIG_PATH")
    monkeypatch.delenv("SHALLOW_BACKUP_CONFIG_DIR", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    config.get_config_path.cache_clear()
    return sandbox


def test_config_path_defaults_to_home(no_test_config):
    expected = no_test_config.home / ".config/shallow-backup.json"
    assert config.get_config_path() == str(expected)


def test_config_dir_env_vars(no_test_config, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", "/xdg")
    assert config.get_xdg_config_path() == "/xdg"
    monkeypatch.setenv("SHALLOW_BACKUP_CONFIG_DIR", "/custom")
    assert config.get_xdg_config_path() == "/custom"


def test_legacy_config_path_is_preferred(no_test_config):
    legacy = no_test_config.home / ".config/shallow-backup.conf"
    legacy.parent.mkdir()
    legacy.write_text("{}")
    assert config.get_config_path() == str(legacy)


def test_delete_missing_config(sandbox, capsys):
    sandbox.config_path.unlink()
    config.delete_config_file()
    assert "No config file found" in capsys.readouterr().out


def test_edit_config_uses_editor(sandbox, monkeypatch):
    sandbox.stub("my-editor")
    monkeypatch.setenv("EDITOR", "my-editor")
    config.edit_config()
    assert sandbox.calls() == [f"my-editor {sandbox.config_path}"]


@pytest.mark.parametrize(
    ("system", "fonts", "applications"),
    [
        ("Darwin", "~/Library/Fonts", "/Applications"),
        ("Linux", "/usr/local/share/fonts", "/usr/share/applications"),
    ],
)
def test_platform_directories(sandbox, monkeypatch, system, fonts, applications):
    monkeypatch.setattr("platform.system", lambda: system)
    assert compatibility.get_fonts_dir() == os.path.expanduser(fonts)
    assert compatibility.get_applications_dir() == applications
    assert "vscode/settings" in compatibility.get_config_paths().values()


@pytest.mark.parametrize("system", ["Darwin", "Linux"])
def test_config_paths_are_in_home(sandbox, monkeypatch, system):
    monkeypatch.setattr("platform.system", lambda: system)
    for path in compatibility.get_config_paths():
        assert path.startswith(str(sandbox.home))


def test_dry_run_copy_info(sandbox, capsys):
    print_dry_run_copy_info(sandbox.home / "a", "/dest")
    output = capsys.readouterr().out
    assert "~/a" in output
    assert "/dest" in output

    print_dry_run_copy_info("/" + "x" * 200, "/dest")
    output = capsys.readouterr().out
    assert "..." in output
    assert "x" * 100 not in output


def test_run_cmd():
    assert utils.run_cmd("echo hello | tr h j | tr o y").stdout == b"jelly\n"
    assert utils.run_cmd(["echo", "a b"]).stdout == b"a b\n"
    assert utils.run_cmd("definitely-not-a-command") is None
    assert b"/gone" in utils.run_cmd("ls /gone").stderr


def test_run_cmd_does_not_wait_for_input():
    """Commands get an empty stdin, instead of sharing ours."""
    read_end, write_end = os.pipe()
    original = os.dup(0)
    os.dup2(read_end, 0)
    try:
        os.write(write_end, b"from the terminal")
        os.close(write_end)
        assert utils.run_cmd("cat").stdout == b""
    finally:
        os.dup2(original, 0)
        os.close(original)
        os.close(read_end)


def test_write_cmd_stdout(tmp_path):
    output = tmp_path / "out"
    assert utils.write_cmd_stdout(utils.run_cmd("false"), "false", str(output)) == -1
    assert not output.exists()
    assert utils.write_cmd_stdout(utils.run_cmd("echo hi"), "echo hi", str(output)) == 0
    assert output.read_text() == "hi\n"


def test_mkdir_overwrite_protects_repo_files(tmp_path):
    protected = [".git", ".gitignore", ".pre-commit-config.yaml", "README.md", "img"]
    for name in ("img", ".git", "old-folder"):
        (tmp_path / name).mkdir()
    for name in (".gitignore", ".pre-commit-config.yaml", "README.md", "old-file"):
        (tmp_path / name).write_text("")
    utils.mkdir_overwrite(str(tmp_path))
    assert sorted(path.name for path in tmp_path.iterdir()) == protected


def test_overwrite_prompt(tmp_path, answer):
    folder = tmp_path / "dotfiles"
    utils.overwrite_dir_prompt_if_needed(str(folder), no_confirm=False)
    assert folder.is_dir()

    (folder / "old").write_text("")
    answer(" No", " Yes")
    with pytest.raises(SystemExit):
        utils.overwrite_dir_prompt_if_needed(str(folder), no_confirm=False)
    assert (folder / "old").exists()
    utils.overwrite_dir_prompt_if_needed(str(folder), no_confirm=False)
    assert not (folder / "old").exists()


def test_copy_errors_are_reported(tmp_path, capsys):
    assert not utils.copyfile_with_exception_handler(
        str(tmp_path / "gone"), str(tmp_path / "x")
    )
    assert "Error copying:" in capsys.readouterr().out

    source = tmp_path / "source"
    source.mkdir()
    (source / "broken-link").symlink_to(tmp_path / "gone")
    (source / "good").write_text("good")
    assert not utils.copy_dir_if_valid(str(source), str(tmp_path / "dest"))
    output = capsys.readouterr().out
    assert "Error copying:" in output
    assert str(source / "broken-link") in output
    assert (tmp_path / "dest" / "good").exists()


def test_copy_dir_skips_pipes(tmp_path, capsys):
    source = tmp_path / "source"
    source.mkdir()
    os.mkfifo(source / "pipe")
    (source / "good").write_text("good")
    assert utils.copy_dir_if_valid(str(source), str(tmp_path / "dest"))
    assert "Error copying:" not in capsys.readouterr().out
    assert [path.name for path in (tmp_path / "dest").iterdir()] == ["good"]


def test_path_helpers(sandbox, monkeypatch):
    home = str(sandbox.home)
    monkeypatch.setenv("SOME_DIR", "/some/dir")
    assert utils.home_prefix(".zshenv") == f"{home}/.zshenv"
    assert utils.expand_to_abs_path("~/a/../b") == f"{home}/b"
    assert utils.expand_to_abs_path("$SOME_DIR/x") == "/some/dir/x"
    assert utils.strip_home(f"{home}/.zshenv") == ".zshenv"
    assert utils.strip_home("/etc/hosts") == "/etc/hosts"


def test_permission_errors_are_grouped_by_git_dir():
    find = utils.find_path_for_permission_error_reporting
    assert find("/a/plugin/.git/objects/62/53") == "/a/plugin/.git"
    assert find("/a/plugin/file") == "/a/plugin/file"
