import json
import re
import shlex
import threading

import pytest
from colorama import Fore

from shallow_backup.backup import backup_packages
from shallow_backup.reinstall import reinstall_packages_sb

MANAGERS = ["brew", "gem", "cargo", "pip", "pip3", "npm", "code", "port"]


@pytest.fixture
def packages(sandbox):
    """Stub every package manager, and return the packages backup directory."""
    for manager in MANAGERS:
        sandbox.stub(manager)
    sandbox.stub("npm", json.dumps({"dependencies": {}}))
    path = sandbox.backup / "packages"
    path.mkdir()
    return path


def test_backup_writes_package_lists(sandbox, packages):
    sandbox.stub("gem", "rake (default: 13.0.6)\nrspec (3.12.0)\n")
    sandbox.stub("cargo", "ripgrep v13.0.0:\n    rg\n")
    sandbox.stub("pip", "click==8.0\n")
    sandbox.stub("pip3", "colorama==0.4\n")
    sandbox.stub("npm", json.dumps({"dependencies": {"eslint": {}, "npm": {}}}))
    sandbox.stub("code", "ms-python.python@1.0\n")
    sandbox.stub("port", "git @2.0\n")

    backup_packages(str(packages), skip=True)

    def contents(name):
        return (packages / f"{name}_list.txt").read_text()

    assert contents("gem") == "rake --version 13.0.6\nrspec --version 3.12.0\n"
    assert contents("cargo") == "ripgrep --version 13.0.0\n"
    assert contents("pip") == "click==8.0\n"
    assert contents("pip3") == "colorama==0.4\n"
    assert contents("npm") == "eslint\nnpm\n"
    assert contents("vscode") == "ms-python.python@1.0\n"
    assert contents("macports") == "git @2.0\n"
    assert f"brew bundle dump --file {packages}/brew_list.txt" in sandbox.calls()
    assert not (packages / "npm_temp_list.json").exists()


def test_backup_runs_package_managers_in_parallel(packages, monkeypatch, capsys):
    """Each command waits for all the others to start, so running serially would fail."""
    barrier = threading.Barrier(9, timeout=5)

    def wait_for_the_others(_):
        barrier.wait()

    monkeypatch.setattr("shallow_backup.backup.run_cmd", wait_for_the_others)

    backup_packages(str(packages), skip=True)

    # Output stays in a fixed order, whichever command finishes first
    output = capsys.readouterr().out
    names = ["brew", "gem", "cargo", "pip", "pip3", "npm", "VSCode", "macports"]
    positions = [output.index(f"{Fore.YELLOW}{name}{Fore.BLUE}") for name in names]
    assert positions == sorted(positions)


def test_backup_survives_missing_package_managers(
    sandbox, packages, monkeypatch, capsys
):
    empty = sandbox.root / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))

    backup_packages(str(packages), skip=True)

    assert "brew package manager not found." in capsys.readouterr().out
    assert list(packages.iterdir()) == []


def test_backup_with_no_global_npm_packages(sandbox, packages):
    sandbox.stub("npm", json.dumps({"name": "lib"}))
    backup_packages(str(packages), skip=True)
    assert not (packages / "npm_list.txt").exists()


def test_backup_dry_run_runs_nothing(sandbox, packages, capsys):
    (packages / "old.txt").write_text("keep me")

    backup_packages(str(packages), dry_run=True, verbose=True)

    assert sandbox.calls() == []
    assert [path.name for path in packages.iterdir()] == ["old.txt"]
    assert "pip3 list" in capsys.readouterr().out


@pytest.fixture
def saved_packages(packages):
    for name, contents in {
        "brew": 'brew "git"\n',
        "gem": "rake --version 13.0.6\nrspec --version 3.12.0\n",
        "cargo": "ripgrep --version 13.0.0\n",
        "pip": "click==8.0\n",
        "pip3": "colorama==0.4\n",
        "npm": "eslint\nprettier\n",
        "vscode": "ext.one@1.0\next.two@2.0\n",
        "macports": "git @2.0\n",
        "system_apps": "Safari.app\n",
    }.items():
        (packages / f"{name}_list.txt").write_text(contents)
    return packages


def test_reinstall_runs_each_package_manager(sandbox, saved_packages, capsys):
    reinstall_packages_sb(str(saved_packages))

    assert sorted(sandbox.calls()) == sorted(
        [
            f"brew bundle install --file {saved_packages}/brew_list.txt",
            "gem install rake --version 13.0.6",
            "gem install rspec --version 3.12.0",
            "cargo install ripgrep --version 13.0.0",
            f"pip install -r {saved_packages}/pip_list.txt",
            f"pip3 install -r {saved_packages}/pip3_list.txt",
            "npm install -g eslint prettier",
            "code --install-extension ext.one@1.0",
            "code --install-extension ext.two@2.0",
        ]
    )
    output = capsys.readouterr().out
    assert "Macports reinstallation is not supported" in output
    assert "may not have been reinstalled" not in output


def failure_summary(capsys):
    """Everything after the summary's title, without colors."""
    output = re.sub(r"\x1b\[\d+m", "", capsys.readouterr().out)
    return output.split("may not have been reinstalled:\n")[1].split("\n\n####")[0]


def test_reinstall_prints_errors_per_package_manager(sandbox, saved_packages, capsys):
    sandbox.stub("brew", stdout="only on stdout\n", exit_code=1)
    sandbox.stub("gem", stderr="just a warning\n")
    sandbox.stub("code", stdout="progress\n", stderr="bad\nextension\n", exit_code=1)

    reinstall_packages_sb(str(saved_packages))

    assert failure_summary(capsys).strip() == (
        f"""brew
  $ brew bundle install --file {saved_packages}/brew_list.txt
    only on stdout

vscode
  $ code --install-extension ext.one@1.0
    bad
    extension
  $ code --install-extension ext.two@2.0
    bad
    extension"""
    )
    # A failure doesn't stop the other package managers
    assert "npm install -g eslint prettier" in sandbox.calls()


def test_reinstall_shortens_long_errors(sandbox, saved_packages, capsys):
    sandbox.stub("cargo", stderr="".join(f"line {i}\n" for i in range(50)), exit_code=1)
    reinstall_packages_sb(str(saved_packages))
    summary = failure_summary(capsys)
    assert "(30 earlier lines hidden)" in summary
    assert "line 29\n" not in summary
    assert "line 30\n" in summary
    assert "line 49" in summary


def test_reinstall_reports_missing_package_managers(
    saved_packages, monkeypatch, capsys
):
    monkeypatch.setattr("shallow_backup.reinstall.run_cmd", lambda _: None)
    reinstall_packages_sb(str(saved_packages))
    summary = failure_summary(capsys)
    # Reported once per package manager, not once per package
    assert summary.count("Command not found") == 7
    assert "ext.one" in summary
    assert "ext.two" not in summary


def test_reinstall_order(saved_packages, monkeypatch):
    """brew runs first and alone, pip and pip3 take turns, and the rest overlap."""
    barrier = threading.Barrier(5, timeout=5)
    events = []

    def fake_run_cmd(command):
        words = shlex.split(command)
        manager = next(word for word in words if word in MANAGERS)
        events.append(("start", manager))
        # Only passes if one command from each of the five groups is running
        if manager in ("gem", "cargo", "npm", "pip") or "ext.one@1.0" in words:
            barrier.wait()
        events.append(("end", manager))

    monkeypatch.setattr("shallow_backup.reinstall.run_cmd", fake_run_cmd)
    reinstall_packages_sb(str(saved_packages))

    assert events[:2] == [("start", "brew"), ("end", "brew")]
    assert events.index(("end", "pip")) < events.index(("start", "pip3"))
    assert {manager for _, manager in events} == set(MANAGERS) - {"port"}


def test_reinstall_dry_run_runs_nothing(sandbox, saved_packages, capsys):
    reinstall_packages_sb(str(saved_packages), dry_run=True, verbose=True)

    assert sandbox.calls() == []
    assert "xargs npm install -g" in capsys.readouterr().out


def test_reinstall_exits_without_a_backup(packages):
    with pytest.raises(SystemExit) as error:
        reinstall_packages_sb(str(packages))
    assert error.value.code == 1


def test_commands_quote_paths_with_spaces(sandbox, saved_packages, monkeypatch):
    path = saved_packages.rename(sandbox.backup / "my packages")
    arguments = []

    def record(command):
        arguments.extend(shlex.split(command))

    monkeypatch.setattr("shallow_backup.reinstall.run_cmd", record)
    reinstall_packages_sb(str(path))
    for manager in ("brew", "pip", "pip3", "npm"):
        assert f"{path}/{manager}_list.txt" in arguments

    arguments.clear()
    monkeypatch.setattr("shallow_backup.backup.run_cmd", record)
    backup_packages(str(path), skip=True)
    assert f"{path}/brew_list.txt" in arguments
