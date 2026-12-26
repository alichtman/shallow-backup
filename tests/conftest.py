import json
import os
from types import SimpleNamespace

import inquirer
import pytest

from shallow_backup.config import get_config_path, get_default_config


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """
    Isolated $HOME, config file, working directory, git identity and $PATH.
    Tests using this never see the real home directory or package managers.
    """
    home = tmp_path / "home"
    backup = tmp_path / "backup"
    bin_dir = tmp_path / "bin"
    cwd = tmp_path / "cwd"
    for directory in (home, backup, bin_dir, cwd):
        directory.mkdir()
    config_path = tmp_path / "shallow-backup.json"
    calls_path = tmp_path / "calls.log"

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    monkeypatch.setenv("SHALLOW_BACKUP_TEST_CONFIG_PATH", str(config_path))
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "test@example.com")
    # Mishandled paths can become relative ones. Keep those out of the project.
    monkeypatch.chdir(cwd)
    get_config_path.cache_clear()

    def stub(name, stdout="", exit_code=0, stderr=""):
        """Put a fake executable on $PATH that logs its arguments."""
        output = tmp_path / f"{name}.stdout"
        output.write_text(stdout)
        errors = tmp_path / f"{name}.stderr"
        errors.write_text(stderr)
        script = bin_dir / name
        script.write_text(
            f'#!/bin/sh\necho "{name} $*" >> "{calls_path}"\n'
            f'/bin/cat "{output}"\n/bin/cat "{errors}" >&2\nexit {exit_code}\n'
        )
        script.chmod(0o755)

    def calls():
        return calls_path.read_text().splitlines() if calls_path.exists() else []

    def write_config(**overrides):
        config = {**get_default_config(), "backup_path": str(backup), **overrides}
        config_path.write_text(json.dumps(config))
        config_path.chmod(0o644)

    write_config(dotfiles={}, config_mapping={})
    yield SimpleNamespace(
        root=tmp_path,
        home=home,
        backup=backup,
        bin=bin_dir,
        config_path=config_path,
        read_config=lambda: json.loads(config_path.read_text()),
        write_config=write_config,
        stub=stub,
        calls=calls,
    )
    get_config_path.cache_clear()


@pytest.fixture
def answer(monkeypatch):
    """Script the answers to inquirer menus and input() prompts, in order."""

    def script(*choices, inputs=()):
        remaining_choices, remaining_inputs = list(choices), list(inputs)

        def fake_prompt(questions):
            assert remaining_choices, f"Unexpected menu: {questions[0].message}"
            choice = remaining_choices.pop(0)
            return None if choice is None else {"choice": choice}

        def fake_input(*_):
            assert remaining_inputs, "Unexpected input() prompt"
            return remaining_inputs.pop(0)

        monkeypatch.setattr(inquirer, "prompt", fake_prompt)
        monkeypatch.setattr("builtins.input", fake_input)

    return script
