import json
import os
import shutil
import stat

import pytest

from shallow_backup import ai
from shallow_backup.config import add_config_value
from shallow_backup.sync import ai_review, command

from .test_sync import CONFIG, LINES, answers, config_text, env, write  # noqa: F401

CONFLICT_BASE = "1\n"


@pytest.fixture(autouse=True)
def cache(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setattr(ai, "find_secrets", lambda directory, files: set())


@pytest.fixture
def claude(tmp_path, monkeypatch):
    """Puts a fake `claude` on $PATH, that runs a shell script in the review directory."""

    def install(script):
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir(exist_ok=True)
        tool = bin_dir / "claude"
        tool.write_text(f"#!/bin/sh\ncp -R . {tmp_path}/seen\n{script}\n")
        tool.chmod(0o755)
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
        return tmp_path / "seen"

    return install


def with_tool(tool, entries=(".a", ".dir")):
    config = json.loads(config_text(entries))
    if tool is None:
        del config["ai_tool"]
    else:
        config["ai_tool"] = tool
    return json.dumps(config, indent=2) + "\n"


def conflicted(env, tool="claude", path=".a"):  # noqa: F811
    files = {CONFIG: with_tool(tool, [path, ".dir"]), path: CONFLICT_BASE}
    env.commit(files)
    env.install(files)
    env.record()
    env.commit({path: "repo\n"}, message="why the repo changed")
    env.install({path: "machine\n"})


RESOLVE = """
echo resolved > 1/merged
echo '{".a": "Kept both,\\u001b[31m because."}' > decisions.json
"""


def test_ai_resolves_a_conflict(env, answers, claude, capsys):  # noqa: F811
    conflicted(env)
    seen = claude(RESOLVE)
    answers.update(yes_no=[True], choose=["apply"])
    assert env.sync() == 0
    assert env.committed(".a") == env.installed(".a") == "resolved\n"
    output = capsys.readouterr().out
    assert "conflict: both sides changed the same lines" in output
    assert "Kept both, [31m because." in output

    assert "<<<<<<< repo" in (seen / "1/merged").read_text()
    versions = {f.name: f.read_text() for f in (seen / "1").iterdir()}
    del versions["merged"]
    assert versions == {
        "repo": "repo\n",
        "this-machine": "machine\n",
        "last-sync": CONFLICT_BASE,
    }
    assert "why the repo changed" in (seen / "BRIEF.md").read_text()
    # Only the files to review.
    assert sorted(f.name for f in seen.iterdir()) == ["1", "BRIEF.md"]
    assert stat.S_IMODE(seen.stat().st_mode) == 0o700
    assert not ai.review_dir().exists()


def test_ai_resolves_a_conflict_between_commits(env, answers, claude, tmp_path):  # noqa: F811
    """The remote and this computer both have new commits."""
    files = {CONFIG: with_tool("claude"), ".a": CONFLICT_BASE}
    env.commit(files)
    env.install(files)
    remote = tmp_path / "remote.git"
    env.git("clone", "-q", "--bare", ".", str(remote))
    env.git("remote", "add", "origin", str(remote))
    env.git("push", "-q", "-u", "origin", "main")
    env.commit({".a": "repo\n"}, message="why the remote changed")
    env.git("push", "-q")
    env.git("reset", "-q", "--hard", "HEAD~1")
    env.install({".a": "machine\n"})
    env.commit({".a": "machine\n"}, message="why this computer changed")
    env.record()
    seen = claude(RESOLVE)
    answers.update(yes_no=[True, True, True], choose=["apply"])
    assert env.sync() == 0
    assert env.committed(".a") == env.installed(".a") == "resolved\n"
    assert (seen / "1/last-sync").read_text() == CONFLICT_BASE
    brief = (seen / "BRIEF.md").read_text()
    assert "why the remote changed" in brief
    assert "why this computer changed" in brief


def test_ai_resolves_a_conflict_in_a_file_that_is_not_installed(
    env,  # noqa: F811
    answers,  # noqa: F811
    claude,
    tmp_path,
):
    """Like a README in the dotfiles repo, that was changed on two computers."""
    files = {CONFIG: with_tool("claude")}
    env.install(files)
    env.commit({**files, "README.md": CONFLICT_BASE})
    remote = tmp_path / "remote.git"
    env.git("clone", "-q", "--bare", ".", str(remote))
    env.git("remote", "add", "origin", str(remote))
    env.git("push", "-q", "-u", "origin", "main")
    env.commit({"README.md": "repo\n"}, message="why the remote changed")
    env.git("push", "-q")
    env.git("reset", "-q", "--hard", "HEAD~1")
    env.commit({"README.md": "machine\n"}, message="why this computer changed")
    env.record()
    seen = claude(RESOLVE.replace(".a", "README.md"))
    answers.update(yes_no=[True, True, True], choose=["apply"])
    assert env.sync() == 0
    assert env.committed("README.md") == "resolved\n"
    assert env.installed("README.md") is None
    brief = (seen / "BRIEF.md").read_text()
    assert "why the remote changed" in brief
    assert "why this computer changed" in brief


def test_discarding_ai_changes_asks_about_the_conflict(env, answers, claude):  # noqa: F811
    conflicted(env)
    claude(RESOLVE)
    answers.update(yes_no=[True], choose=["discard-ai", "machine", "apply"])
    assert env.sync() == 0
    assert env.committed(".a") == "machine\n"


@pytest.mark.parametrize(
    "script",
    [
        "exit 1",
        "exit 0",
        "echo '[broken' > decisions.json",
        "echo x > unrelated; echo x > 1/repo",
        # Still has conflict markers.
        "echo more >> 1/merged",
        "rm 1/merged; ln -s /etc/passwd 1/merged",
    ],
)
def test_conflict_is_asked_about_if_the_ai_did_not_resolve_it(
    env,  # noqa: F811
    answers,  # noqa: F811
    claude,
    script,
):
    conflicted(env)
    claude(script)
    answers.update(yes_no=[True], choose=["repo", "apply"])
    assert env.sync() == 0
    assert env.installed(".a") == "repo\n"
    assert env.git("ls-files") == f"{'.a'}\n{CONFIG}"


def test_declining_to_start_the_tool(env, answers, claude):  # noqa: F811
    conflicted(env)
    seen = claude(RESOLVE)
    answers.update(yes_no=[False], choose=["repo", "apply"])
    assert env.sync() == 0
    assert not seen.exists()


def test_tool_that_is_not_installed(env, answers, monkeypatch, capsys):  # noqa: F811
    conflicted(env, "codex")
    monkeypatch.setattr(ai_review.shutil, "which", lambda name: None)
    answers["choose"] = ["repo", "apply"]
    assert env.sync() == 0
    assert "Codex isn't installed here" in capsys.readouterr().out
    assert json.loads(env.committed(CONFIG))["ai_tool"] == "codex"


def test_no_ai_if_the_secret_scan_fails(env, answers, claude, monkeypatch):  # noqa: F811
    conflicted(env)
    seen = claude(RESOLVE)
    monkeypatch.setattr(ai, "find_secrets", lambda directory, files: None)
    answers["choose"] = ["repo", "apply"]
    assert env.sync() == 0
    assert not seen.exists()


def test_files_with_secrets_are_left_out(env, answers, claude, monkeypatch, capsys):  # noqa: F811
    conflicted(env)
    env.commit({".dir/b": LINES})
    env.install({".dir/b": LINES})
    env.record()
    env.commit({".dir/b": "repo\n" + LINES})
    env.install({".dir/b": LINES + "machine\n"})
    seen = claude("true")
    monkeypatch.setattr(ai, "find_secrets", lambda directory, files: {".a"})
    answers.update(yes_no=[True], choose=["repo", "apply"])
    assert env.sync() == 0
    assert "may contain a secret" in capsys.readouterr().out
    brief = (seen / "BRIEF.md").read_text()
    assert "`.a`" not in brief and "`1/`: `.dir/b`" in brief
    assert "machine\n" in (seen / "1/merged").read_text()
    assert not (seen / "2").exists()


def test_commit_messages_with_secrets_are_left_out(
    env,  # noqa: F811
    answers,  # noqa: F811
    claude,
    monkeypatch,
    capsys,
):
    conflicted(env)
    seen = claude(RESOLVE)
    monkeypatch.setattr(ai, "find_secrets", lambda directory, files: {ai.BRIEF_NAME})
    answers.update(yes_no=[True], choose=["apply"])
    assert env.sync() == 0
    assert "commit messages may contain a secret" in capsys.readouterr().out
    brief = (seen / "BRIEF.md").read_text()
    assert "`1/`: `.a`" in brief
    assert "why the repo changed" not in brief
    assert env.committed(".a") == "resolved\n"


def test_private_files_are_left_out(env, answers, claude):  # noqa: F811
    conflicted(env, path=".pypirc")
    seen = claude(RESOLVE)
    answers["choose"] = ["repo", "apply"]
    assert env.sync() == 0
    assert not seen.exists()


@pytest.mark.parametrize(
    ("path", "private"),
    [
        (".ssh/config", True),
        (".config/.secrets", True),
        (".zsh_history", True),
        (".zshrc", False),
        (":etc/zshenv", False),
        (".config/nvim/lazy-lock.json", False),
    ],
)
def test_is_private(path, private):
    assert ai.is_private(path) == private


def test_simple_changes_do_not_use_ai(env, answers, claude):  # noqa: F811
    conflicted(env)
    env.install({".a": CONFLICT_BASE})
    seen = claude(RESOLVE)
    answers["choose"] = ["apply"]
    assert env.sync() == 0
    assert not seen.exists()


def test_asks_for_the_tool_once_and_saves_it(env, answers):  # noqa: F811
    config = with_tool(None)
    files = {CONFIG: config, ".a": "1\n"}
    env.commit(files)
    env.install(files)
    env.record()
    answers["choose"] = ["claude", "apply"]
    assert env.sync() == 0
    # The only change to the config is the new line.
    expected = config.replace("  ]\n}\n", '  ],\n  "ai_tool": "claude"\n}\n').replace(
        '"dotfiles-gitignore": []\n}\n',
        '"dotfiles-gitignore": [],\n  "ai_tool": "claude"\n}\n',
    )
    assert expected != config
    assert env.committed(CONFIG) == env.installed(CONFIG) == expected
    # No questions the next time.
    assert env.sync() == 0


def test_quitting_does_not_save_the_tool(env, answers):  # noqa: F811
    files = {CONFIG: with_tool(None), ".a": "1\n"}
    env.commit(files)
    env.install(files)
    answers["choose"] = [False, "quit"]
    assert env.sync() == 1
    assert env.installed(CONFIG) == with_tool(None)


def test_uses_the_tool_from_the_pulled_config(env, answers):  # noqa: F811
    files = {CONFIG: with_tool(None), ".a": "1\n"}
    env.commit(files)
    env.install(files)
    env.record()
    env.commit({CONFIG: with_tool("claude")})
    answers["choose"] = ["apply"]
    assert env.sync() == 0
    assert env.installed(CONFIG) == with_tool("claude")


def test_saves_the_tool_if_the_config_is_not_synced(env, answers, monkeypatch):  # noqa: F811
    config = {"dotfiles": {".a": {}}}
    env.commit({".a": "1\n"})
    env.install({".a": "1\n", CONFIG: json.dumps(config)})
    env.record()
    saved = []
    monkeypatch.setattr(command, "write_config", saved.append)
    answers["choose"] = [False]
    assert env.sync() == 0
    assert saved == [{**config, "ai_tool": False}]


def test_unknown_tool_is_not_run(env, answers, capsys):  # noqa: F811
    conflicted(env, "rm -rf /")
    answers["choose"] = ["repo", "apply"]
    assert env.sync() == 0
    assert "Unknown ai_tool" in capsys.readouterr().out


def test_command_line_overrides_the_config(env, answers, claude):  # noqa: F811
    conflicted(env, None)
    seen = claude(RESOLVE)
    answers["choose"] = ["repo", "quit"]
    assert env.sync(ai_tool=False) == 1
    assert not seen.exists()
    answers.update(yes_no=[True], choose=["apply"])
    assert env.sync(ai_tool="claude") == 0
    assert seen.exists()
    assert "ai_tool" not in json.loads(env.committed(CONFIG))


def test_dry_run_does_not_ask_or_use_ai(env, answers, claude):  # noqa: F811
    conflicted(env, None)
    seen = claude(RESOLVE)
    assert env.sync(dry_run=True) == 0
    assert not seen.exists()


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ('{\n  "a": [1, 2]\n}\n', '{\n  "a": [1, 2],\n  "ai_tool": "muse"\n}\n'),
        ('{\n\t"a": {}\n}', '{\n\t"a": {},\n\t"ai_tool": "muse"\n}'),
        ('{"a": "}"}', '{"a": "}", "ai_tool": "muse"}'),
        ('{"ai_tool": null, "a": 1}', '{"ai_tool": "muse", "a": 1}'),
        ("{}", '{ "ai_tool": "muse"}'),
    ],
)
def test_add_config_value_keeps_the_formatting(before, after):
    assert add_config_value(before, "ai_tool", "muse") == after


@pytest.mark.skipif(not shutil.which("trufflehog"), reason="needs trufflehog")
def test_find_secrets(tmp_path, monkeypatch):
    monkeypatch.undo()
    key = "AKIA" + "QYLPMN5HHHFPZAM2"
    secret = f"aws_access_key_id={key}\naws_secret_access_key={'1tUm636uS1yOEcfP5pvfqJ/ml36mF7AkyHsEU0IU'}\n"
    files = [
        ai.ReviewFile(".dir/old", "", b"clean\n", {"last-sync": secret.encode()}),
        ai.ReviewFile(".clean", "", b"clean\n", {}),
    ]
    ai.write_review(tmp_path / "review", files)
    assert ai.find_secrets(tmp_path / "review", files) == {".dir/old"}
