from unittest.mock import patch

import git
import pytest

from shallow_backup.printing import prompt_yes_no
from shallow_backup.prompts import (
    add_to_config_prompt,
    dotfiles_menu_prompt,
    git_url_prompt,
    main_menu_prompt,
    move_backup_prompt,
    remove_from_config_prompt,
)

YES, NO = " Yes", " No"


def test_prompt_yes_no(answer):
    answer(YES, NO, None)
    assert prompt_yes_no("?", "") is True
    assert prompt_yes_no("?", "", invert=True) is False
    with pytest.raises(SystemExit):  # Ctrl-C
        prompt_yes_no("?", "")


def test_main_menu(sandbox, answer):
    answer(" Back up all", None)
    assert main_menu_prompt() == "back up all"


@pytest.mark.parametrize("menu", [main_menu_prompt, dotfiles_menu_prompt])
def test_menus_explain_the_directions(sandbox, monkeypatch, menu):
    shown = {}

    def prompt(questions):
        shown.update((choice.value, str(choice)) for choice in questions[0].choices)
        return {"choice": " Sync dotfiles"}

    monkeypatch.setattr("inquirer.prompt", prompt)
    assert menu() == "sync dotfiles"
    assert "computer -> repo" in shown[" Back up dotfiles"]
    assert "computer <-> repo" in shown[" Sync dotfiles"]
    assert "repo -> computer" in shown[" Reinstall dotfiles"]
    # For a terminal with 80 columns
    assert all(len(label) <= 75 for label in shown.values())


@pytest.mark.parametrize(
    ("prompt", "answers"),
    [
        (main_menu_prompt, [None]),
        (dotfiles_menu_prompt, [None]),
        (add_to_config_prompt, [None]),
        (remove_from_config_prompt, [None]),
        (remove_from_config_prompt, [" Dotfiles", None]),
    ],
)
def test_ctrl_c_exits_without_a_traceback(sandbox, answer, prompt, answers):
    """inquirer returns None, after printing that it was cancelled."""
    before = sandbox.config_path.read_text()
    answer(*answers)
    with pytest.raises(SystemExit) as error:
        prompt()
    assert error.value.code == 1
    assert sandbox.config_path.read_text() == before


@pytest.fixture
def backup_with_repos(sandbox):
    """A full backup with its own repo, and a separate dotfiles repo in it."""
    for path in (sandbox.backup, sandbox.backup / "dotfiles"):
        repo = git.Repo.init(path)
        (path / "tracked").write_text("one")
        repo.git.add("tracked")
        repo.git.commit("-m", "one", "--no-gpg-sign")
        (path / "tracked").write_text("not committed")
        (path / "untracked").write_text("")
    (sandbox.backup / "link").symlink_to("tracked")
    return sandbox.backup


def contents(root):
    return {
        path.relative_to(root): path.read_bytes() if path.is_file() else None
        for path in root.rglob("*")
    }


@pytest.mark.parametrize("dest_exists", [False, True])
def test_move_backup_moves_everything(sandbox, backup_with_repos, answer, dest_exists):
    dest = sandbox.home / "new" / "backup"
    if dest_exists:
        dest.mkdir(parents=True)
    before = contents(backup_with_repos)
    answer(YES, inputs=["~/new/backup"])
    move_backup_prompt(sandbox.read_config())

    assert contents(dest) == before
    assert (dest / "link").is_symlink()
    assert not backup_with_repos.exists()
    assert sandbox.read_config()["backup_path"] == "~/new/backup"
    for path in (dest, dest / "dotfiles"):
        assert git.Repo(path).git.log("--format=%s") == "one"
        assert " M tracked" in git.Repo(path).git.status("--porcelain").splitlines()


def test_move_backup_asks_again_for_an_unusable_path(
    sandbox, backup_with_repos, answer, capsys
):
    a_file = sandbox.root / "file"
    a_file.write_text("")
    full = sandbox.root / "full"
    full.mkdir()
    (full / "keep").write_text("")
    broken_link = sandbox.root / "broken"
    broken_link.symlink_to("missing")
    inside = backup_with_repos / "inside"
    before = contents(backup_with_repos)
    paths = [a_file, full, broken_link, inside, backup_with_repos, ""]
    answer(inputs=[str(path) for path in paths])
    config = sandbox.read_config()
    move_backup_prompt(sandbox.read_config())

    assert contents(backup_with_repos) == before
    assert list(full.iterdir()) == [full / "keep"]
    assert sandbox.read_config() == config
    output = capsys.readouterr().out
    assert output.count("There are already files in") == 2
    assert output.count("can't be moved into itself") == 2


def test_move_backup_declined(sandbox, backup_with_repos, answer):
    config, before = sandbox.read_config(), contents(backup_with_repos)
    answer(NO, inputs=[str(sandbox.root / "new")])
    move_backup_prompt(sandbox.read_config())
    assert contents(backup_with_repos) == before
    assert sandbox.read_config() == config
    assert not (sandbox.root / "new").exists()


def test_move_backup_updates_a_dotfiles_path_inside_it(
    sandbox, backup_with_repos, answer
):
    sandbox.write_config(
        manage="all", dotfiles_path=str(backup_with_repos / "dotfiles")
    )
    answer(YES, inputs=["~/new"])
    move_backup_prompt(sandbox.read_config())
    assert sandbox.read_config()["dotfiles_path"] == "~/new/dotfiles"
    assert (sandbox.home / "new" / "dotfiles" / ".git").is_dir()


def test_move_backup_keeps_a_dotfiles_path_elsewhere(
    sandbox, backup_with_repos, answer
):
    sandbox.write_config(manage="all", dotfiles_path="~/dotfiles")
    answer(YES, inputs=["~/new"])
    move_backup_prompt(sandbox.read_config())
    assert sandbox.read_config()["dotfiles_path"] == "~/dotfiles"


def test_move_backup_behind_a_symlink(sandbox, backup_with_repos, answer):
    link = sandbox.root / "link"
    link.symlink_to(backup_with_repos.name)
    sandbox.write_config(backup_path=str(link))
    before = contents(backup_with_repos)
    answer(YES, inputs=["~/new"])
    move_backup_prompt(sandbox.read_config())
    assert contents(sandbox.home / "new") == before
    assert not (sandbox.home / "new").is_symlink()
    assert not link.is_symlink() and not backup_with_repos.exists()


@pytest.mark.parametrize("path", ["~", "/", "missing"])
def test_move_backup_refuses_a_bad_source(sandbox, answer, path):
    answer()
    sandbox.write_config(backup_path=path)
    with pytest.raises(SystemExit) as error:
        move_backup_prompt(sandbox.read_config())
    assert error.value.code == 1


def test_failed_move_changes_nothing(sandbox, backup_with_repos, answer, monkeypatch):
    """On another disk, where the backup is copied first."""

    def fail(*_, **__):
        raise OSError("No space left on device")

    monkeypatch.setattr("os.rename", fail)
    monkeypatch.setattr("shutil.copytree", fail)
    config, before = sandbox.read_config(), contents(backup_with_repos)
    answer(YES, inputs=[str(sandbox.root / "new")])
    with pytest.raises(SystemExit):
        move_backup_prompt(sandbox.read_config())
    assert contents(backup_with_repos) == before
    assert sandbox.read_config() == config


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


def test_add_config(sandbox, answer):
    settings = sandbox.home / "settings"
    settings.write_text("")
    answer(" Configs", inputs=[str(settings), "app"])
    add_to_config_prompt()
    assert sandbox.read_config()["config_mapping"] == {str(settings): "app"}


@pytest.mark.parametrize(
    ("menu", "section"), [(" Dotfiles", "dotfiles"), (" Configs", "config_mapping")]
)
def test_remove_from_config(sandbox, answer, menu, section):
    sandbox.write_config(**{section: {"a": {}, "b": {}}})
    answer(menu, "a")
    remove_from_config_prompt()
    assert sandbox.read_config()[section] == {"b": {}}
