from unittest.mock import patch

import git
import pytest

from shallow_backup.printing import prompt_yes_no
from shallow_backup.prompts import (
    add_to_config_prompt,
    git_url_prompt,
    main_menu_prompt,
    path_update_prompt,
    remove_from_config_prompt,
)

YES, NO = " Yes", " No"


def test_prompt_yes_no(answer):
    answer(YES, NO, None)
    assert prompt_yes_no("?", "") is True
    assert prompt_yes_no("?", "", invert=True) is False
    with pytest.raises(SystemExit):  # Ctrl-C
        prompt_yes_no("?", "")


def test_main_menu(answer):
    answer(" Back up all", None)
    assert main_menu_prompt() == "back up all"
    with pytest.raises(Exception, match="Invalid choice"):
        main_menu_prompt()


def test_path_update_declined(sandbox, answer):
    before = sandbox.read_config()
    answer(NO)
    path_update_prompt(sandbox.read_config())
    assert sandbox.read_config() == before


def test_path_update_moves_repo_and_retries_on_a_file(sandbox, answer):
    git.Repo.init(sandbox.backup)
    (sandbox.backup / ".gitignore").write_text("ignored")
    a_file = sandbox.root / "file"
    a_file.write_text("")
    dest = sandbox.root / "moved"
    answer(YES, inputs=[str(a_file), str(dest)])

    path_update_prompt(sandbox.read_config())

    assert sandbox.read_config()["backup_path"] == str(dest)
    assert (dest / ".git").is_dir()
    assert (dest / ".gitignore").read_text() == "ignored"


def test_path_update_moves_repo_from_home_relative_path(sandbox, answer):
    git.Repo.init(sandbox.home / "shallow-backup")
    sandbox.write_config(backup_path="~/shallow-backup")
    dest = sandbox.root / "moved"
    answer(YES, inputs=[str(dest)])
    path_update_prompt(sandbox.read_config())
    assert (dest / ".git").is_dir()


def test_git_url_prompt(answer):
    with patch("shallow_backup.prompts.git_set_remote") as set_remote:
        answer(NO)
        git_url_prompt("repo")
        set_remote.assert_not_called()

        answer(YES, inputs=["git@example.com:me/dots"])
        git_url_prompt("repo")
        set_remote.assert_called_once_with("repo", "git@example.com:me/dots")


def test_add_dot_retries_on_bad_paths(sandbox, answer, capsys):
    not_a_dot = sandbox.home / "plain"
    not_a_dot.write_text("")
    answer(" Dots", inputs=["~/.missing", str(not_a_dot)])
    with pytest.raises(AssertionError, match="Unexpected input"):
        add_to_config_prompt()
    output = capsys.readouterr().out
    assert "doesn't exist" in output
    assert "Not a dotfile" in output


@pytest.mark.parametrize("is_folder", [False, True])
def test_add_dot(sandbox, answer, is_folder):
    dot = sandbox.home / ".mydot"
    if is_folder:
        dot.mkdir()
    else:
        dot.write_text("")
    answer(" Dots", inputs=[str(dot)])
    add_to_config_prompt()
    assert sandbox.read_config()["dotfiles"] == {".mydot": {}}


def test_adding_a_dot_twice_keeps_its_conditions(sandbox, answer):
    (sandbox.home / ".mydot").write_text("")
    dotfiles = {".mydot": {"backup_condition": "true"}}
    sandbox.write_config(dotfiles=dotfiles)
    answer(" Dots", inputs=["~/.mydot"])
    add_to_config_prompt()
    assert sandbox.read_config()["dotfiles"] == dotfiles


@pytest.mark.xfail(
    strict=True, reason="BUG: adding a config from the menu asks for a path forever"
)
def test_add_config(sandbox, answer):
    settings = sandbox.home / "settings"
    settings.write_text("")
    answer(" Configs", inputs=[str(settings), "app"])
    add_to_config_prompt()
    assert sandbox.read_config()["config_mapping"] == {str(settings): "app"}


@pytest.mark.xfail(
    strict=True,
    reason="BUG: removing a path turns the section into a list, which breaks "
    "every later backup",
)
@pytest.mark.parametrize(
    ("menu", "section"), [(" Dotfiles", "dotfiles"), (" Configs", "config_mapping")]
)
def test_remove_from_config(sandbox, answer, menu, section):
    sandbox.write_config(**{section: {"a": {}, "b": {}}})
    answer(menu, "a")
    remove_from_config_prompt()
    assert sandbox.read_config()[section] == {"b": {}}
