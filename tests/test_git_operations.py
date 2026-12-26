from hashlib import sha256
from unittest.mock import patch

import git
import pytest

from shallow_backup.git_wrapper import (
    HOOK_CONFIG,
    OLD_HOOK_CONFIGS,
    color_diff,
    create_gitignore,
    git_add_all_commit_push,
    git_set_remote,
    handle_separate_git_dir_in_dotfiles,
    install_trufflehog_git_hook,
    move_git_repo,
    safe_git_init,
)

YES, NO = " Yes", " No"


@pytest.fixture
def repo(sandbox, monkeypatch):
    """A real git repo with one commit, and stubbed hook tools."""
    sandbox.stub("trufflehog")
    sandbox.stub("pre-commit")
    editor = sandbox.bin / "fake-editor"
    editor.write_text('#!/bin/sh\necho "backup commit" > "$1"\n')
    editor.chmod(0o755)
    monkeypatch.setenv("GIT_EDITOR", str(editor))

    repo = git.Repo.init(sandbox.backup)
    (sandbox.backup / "tracked").write_text("one")
    repo.git.add(all=True)
    repo.git.commit("-m", "initial")
    return repo


@pytest.fixture
def remote(sandbox):
    return git.Repo.init(sandbox.root / "remote.git", bare=True)


def commit_count(repo):
    return int(repo.git.rev_list("--count", "HEAD"))


def test_commit_and_push(sandbox, repo, remote, answer):
    repo.create_remote("origin", remote.git_dir)
    (sandbox.backup / "tracked").write_text("two")
    (sandbox.backup / "new").write_text("new")
    answer(YES, YES)

    git_add_all_commit_push(repo)

    assert repo.head.commit.message.strip() == "backup commit"
    assert not repo.is_dirty(untracked_files=True)
    assert remote.git.rev_parse(repo.active_branch.name) == repo.head.commit.hexsha


def test_commit_without_pushing(sandbox, repo, remote, answer):
    repo.create_remote("origin", remote.git_dir)
    (sandbox.backup / "tracked").write_text("two")
    answer(YES, NO)
    git_add_all_commit_push(repo)
    assert commit_count(repo) == 2
    assert not remote.branches


def test_push_without_a_remote_is_skipped(sandbox, repo, answer):
    (sandbox.backup / "tracked").write_text("two")
    answer(YES, YES)
    git_add_all_commit_push(repo)
    assert commit_count(repo) == 2


def test_no_commit_when_declined(sandbox, repo, answer):
    (sandbox.backup / "tracked").write_text("two")
    answer(NO)
    git_add_all_commit_push(repo)
    assert commit_count(repo) == 1


def test_dry_run_does_not_commit_stage_or_install_the_hook(sandbox, repo, answer):
    (sandbox.backup / "tracked").write_text("two")
    answer()
    git_add_all_commit_push(repo, dry_run=True)
    assert commit_count(repo) == 1
    assert repo.git.diff("--cached", "--name-only") == ""
    assert not (sandbox.backup / ".pre-commit-config.yaml").exists()
    assert sandbox.calls() == []


def test_failed_commit_exits(sandbox, repo, answer, monkeypatch):
    monkeypatch.setenv("GIT_EDITOR", "false")
    (sandbox.backup / "tracked").write_text("two")
    answer(YES)
    with pytest.raises(SystemExit) as error:
        git_add_all_commit_push(repo)
    assert error.value.code == 1


def test_clean_repo_is_left_alone(repo, capsys):
    install_trufflehog_git_hook(repo)
    repo.git.add(all=True)
    repo.git.commit("-m", "hook config")
    git_add_all_commit_push(repo)
    assert "No changes to commit" in capsys.readouterr().out


def test_only_new_files_are_committed(sandbox, repo, answer):
    (sandbox.backup / "new").write_text("new")
    answer(YES, NO)
    git_add_all_commit_push(repo)
    assert commit_count(repo) == 2


def test_first_backup_is_committed(sandbox, repo, answer):
    new_repo = git.Repo.init(sandbox.root / "new-backup")
    (sandbox.root / "new-backup" / "new").write_text("new")
    answer(YES, NO)
    git_add_all_commit_push(new_repo)
    assert commit_count(new_repo) == 1


@pytest.mark.parametrize("missing", ["trufflehog", "pre-commit"])
def test_hook_requires_tools(repo, capsys, missing):
    with (
        patch(
            "shallow_backup.git_wrapper.which",
            side_effect=lambda name: None if name == missing else name,
        ),
        pytest.raises(SystemExit),
    ):
        install_trufflehog_git_hook(repo)
    assert f"{missing} (https://" in capsys.readouterr().out


def test_hook_is_installed(sandbox, repo):
    install_trufflehog_git_hook(repo)
    config = (sandbox.backup / ".pre-commit-config.yaml").read_text()
    assert "id: trufflehog" in config
    assert "pre-commit install" in sandbox.calls()

    # A second run has nothing to update, so it must not prompt.
    install_trufflehog_git_hook(repo)
    assert (sandbox.backup / ".pre-commit-config.yaml").read_text() == config


@pytest.mark.parametrize(("choice", "updated"), [(YES, True), (NO, False)])
def test_outdated_hook_prompts_before_updating(sandbox, repo, answer, choice, updated):
    config = sandbox.backup / ".pre-commit-config.yaml"
    config.write_text("repos: []\n")
    answer(choice)
    install_trufflehog_git_hook(repo)
    assert ("id: trufflehog" in config.read_text()) is updated


def test_hook_whitespace_change_updates_without_prompting(sandbox, repo):
    config = sandbox.backup / ".pre-commit-config.yaml"
    install_trufflehog_git_hook(repo)
    expected = config.read_text()
    config.write_text(expected.rstrip("\n"))
    install_trufflehog_git_hook(repo)
    assert config.read_text() == expected


def test_color_diff_keeps_text():
    lines = ["+added", "-removed", "^changed", " same"]
    colored = list(color_diff(lines))
    assert all(line in result for line, result in zip(lines, colored))
    assert colored[-1] == " same"
    assert len({result[:5] for result in colored[:3]}) == 3


def test_set_remote_adds_then_replaces(sandbox, repo, remote):
    other = git.Repo.init(sandbox.root / "other.git", bare=True)
    git_set_remote(repo, remote.git_dir)
    assert repo.remotes.origin.url == str(remote.git_dir)
    git_set_remote(repo, other.git_dir)
    assert repo.remotes.origin.url == str(other.git_dir)


def test_safe_git_init(sandbox):
    path = str(sandbox.root / "new-repo")
    assert safe_git_init(path)[1] is True
    assert safe_git_init(path)[1] is False


def test_safe_git_init_failure_exits(sandbox):
    with (
        patch("git.Repo.init", side_effect=git.GitCommandError("git init", 1)),
        pytest.raises(SystemExit) as error,
    ):
        safe_git_init(str(sandbox.root / "new-repo"))
    assert error.value.code == 1


def test_create_gitignore(sandbox):
    sandbox.write_config(**{"root-gitignore": ["secret", ".DS_Store"]})
    create_gitignore(str(sandbox.backup), "root-gitignore")
    assert (sandbox.backup / ".gitignore").read_text() == "secret\n.DS_Store\n"


def test_create_gitignore_with_legacy_config(sandbox):
    sandbox.config_path.write_text('{"default-gitignore": ["old"]}')
    create_gitignore(str(sandbox.backup), "root-gitignore")
    assert (sandbox.backup / ".gitignore").read_text() == "old\n"
    create_gitignore(str(sandbox.backup), "dotfiles-gitignore")
    assert (sandbox.backup / ".gitignore").read_text() == ""
    with pytest.raises(SystemExit):
        create_gitignore(str(sandbox.backup), "unknown-key")


def test_no_nested_dotfiles_repo(sandbox, capsys):
    handle_separate_git_dir_in_dotfiles(sandbox.backup)
    assert "No nested dotfiles repo" in capsys.readouterr().out


def test_clean_nested_dotfiles_repo(sandbox, repo, capsys):
    handle_separate_git_dir_in_dotfiles(sandbox.backup)
    assert "repo that is clean" in capsys.readouterr().out


@pytest.mark.parametrize(("choices", "commits"), [((YES, YES, NO), 2), ((NO,), 1)])
def test_dirty_nested_dotfiles_repo(sandbox, repo, answer, choices, commits):
    (sandbox.backup / "tracked").write_text("two")
    answer(*choices)
    handle_separate_git_dir_in_dotfiles(sandbox.backup)
    assert commit_count(repo) == commits


@pytest.mark.parametrize("existing", [".git", ".gitignore"])
def test_move_git_repo_refuses_to_overwrite(sandbox, repo, existing):
    dest = sandbox.root / "dest"
    dest.mkdir()
    (dest / existing).write_text("existing")
    with pytest.raises(SystemExit) as error:
        move_git_repo(str(sandbox.backup), str(dest))
    assert error.value.code == 1
    assert (dest / existing).read_text() == "existing"
    assert (sandbox.backup / ".git").is_dir()


def test_move_git_repo_without_a_repo(sandbox):
    move_git_repo(str(sandbox.home), str(sandbox.backup))
    assert list(sandbox.backup.iterdir()) == []


OLD_HOOK_CONFIG = """repos:
  - repo: local
    hooks:
      - id: trufflehog
        name: TruffleHog
        description: Detect secrets in your data.
        entry: bash -c 'trufflehog git file://. --since-commit HEAD --fail --only-verified --no-update'
        language: system
        stages: ["pre-commit", "pre-push"]
"""


@pytest.mark.parametrize("ask", [True, False])
def test_old_hook_is_updated_without_asking(sandbox, repo, answer, ask):
    config = sandbox.backup / ".pre-commit-config.yaml"
    config.write_text(OLD_HOOK_CONFIG)
    answer()
    install_trufflehog_git_hook(repo, ask=ask)
    assert config.read_text() == HOOK_CONFIG


def test_hook_that_the_user_changed_is_not_updated_without_asking(
    sandbox, repo, answer
):
    config = sandbox.backup / ".pre-commit-config.yaml"
    changed = OLD_HOOK_CONFIG + "  - repo: mine\n"
    config.write_text(changed)
    answer()
    install_trufflehog_git_hook(repo, ask=False)
    assert config.read_text() == changed
    answer(NO)
    install_trufflehog_git_hook(repo)
    assert config.read_text() == changed


def test_current_hook_is_not_an_old_one():
    """It would be rewritten every time."""
    assert sha256(HOOK_CONFIG.strip().encode()).hexdigest() not in OLD_HOOK_CONFIGS
