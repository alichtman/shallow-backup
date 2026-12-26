"""
End-to-end tests that install and uninstall real packages.

They change the system they run on, so they only run on GitHub Actions, for the package
managers listed in $SHALLOW_BACKUP_E2E. They are always skipped on your own computer.
"""

import os
import re
import subprocess
import sys
from importlib import import_module
from pathlib import Path

import pytest
from click.testing import CliRunner

main = import_module("shallow_backup.__main__")

MANAGERS = os.environ.get("SHALLOW_BACKUP_E2E", "").split()

pytestmark = pytest.mark.skipif(
    os.environ.get("GITHUB_ACTIONS") != "true" or not MANAGERS,
    reason="Installs real packages, so it only runs in CI",
)

# Old versions, where the backup includes versions, to check that they are restored.
# Format: {manager: (install, uninstall, list, line expected in the backup)}
PACKAGES = {
    "brew": (
        "brew install hello",
        "brew uninstall hello",
        "brew list --formula --versions hello",
        'brew "hello"',
    ),
    "gem": (
        "gem install paint --version 2.2.0",
        "gem uninstall paint --all --executables",
        "gem list --installed --exact paint --version 2.2.0",
        "paint --version 2.2.0",
    ),
    "cargo": (
        "cargo install b3sum --version 1.5.0",
        "cargo uninstall b3sum",
        "b3sum --version",
        "b3sum --version 1.5.0",
    ),
    "npm": (
        "npm install --global semver",
        "npm uninstall --global semver",
        "npm ls --global semver",
        "semver",
    ),
    "pip": (
        "pip install iniconfig==2.0.0",
        "pip uninstall --yes iniconfig",
        "pip show iniconfig",
        "iniconfig==2.0.0",
    ),
    # Shares an environment with pip, so it needs a different package
    "pip3": (
        "pip3 install toml==0.10.1",
        "pip3 uninstall --yes toml",
        "pip3 show toml",
        "toml==0.10.1",
    ),
    "snap": (
        "sudo snap install hello-world",
        "sudo snap remove --purge hello-world",
        "snap list hello-world",
        "hello-world --channel=latest/stable",
    ),
}

# Versions and packages that don't exist
BROKEN = {
    "brew": 'brew "shallow-backup-no-such-formula"',
    "gem": "paint --version 999.0.0",
    "cargo": "b3sum --version 999.0.0",
    "npm": "semver@999.0.0",
    "pip": "iniconfig==999.0.0",
    "pip3": "toml==999.0.0",
    "snap": "shallow-backup-no-such-snap",
}


def sh(command):
    return subprocess.run(
        command.split(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )


def shallow_backup(*args):
    result = CliRunner().invoke(main.cli, ["--no-splash", *args])
    output = re.sub(r"\x1b\[\d+m", "", result.output)
    print(output)
    assert result.exit_code == 0, result.exception
    return output


@pytest.fixture
def package_managers(monkeypatch, request):
    """Point every package manager but brew and snap at a temporary directory."""
    # sandbox changes $HOME, which is where rustup looks for toolchains
    rustup_home = os.environ.get("RUSTUP_HOME", str(Path.home() / ".rustup"))
    sandbox = request.getfixturevalue("sandbox")
    root = sandbox.root
    subprocess.run([sys.executable, "-m", "venv", root / "venv"], check=True)
    for name, value in {
        "RUSTUP_HOME": rustup_home,
        "CARGO_HOME": root / "cargo",
        "GEM_HOME": root / "gems",
        "npm_config_prefix": root / "npm",
        "HOMEBREW_NO_AUTO_UPDATE": "1",
    }.items():
        monkeypatch.setenv(name, str(value))
    path = [root / "venv" / "bin", root / "cargo" / "bin", os.environ["PATH"]]
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, path)))
    return sandbox


def test_package_round_trip(package_managers, answer):
    sandbox = package_managers
    # Only needed to commit the backup
    sandbox.stub("trufflehog")
    sandbox.stub("pre-commit")
    answer(" No", " No")  # Don't set a remote, and don't commit

    for manager in MANAGERS:
        result = sh(PACKAGES[manager][0])
        assert result.returncode == 0, result.stdout

    shallow_backup("--backup-packages")

    packages = sandbox.backup / "packages"
    for file in packages.glob("*_list.txt"):
        manager = file.name.removesuffix("_list.txt")
        if manager not in MANAGERS:
            file.unlink()
            continue
        expected = PACKAGES[manager][3]
        assert expected in file.read_text().splitlines()
        # Don't reinstall everything else that is on the machine
        file.write_text(f"{expected}\n")

    for manager in MANAGERS:
        _, uninstall, show, _ = PACKAGES[manager]
        result = sh(uninstall)
        assert result.returncode == 0, result.stdout
        try:
            assert sh(show).returncode != 0, f"{manager} package is still installed"
        except FileNotFoundError:
            pass  # The package was the command itself

    output = shallow_backup("--reinstall-packages")

    assert "may not have been reinstalled" not in output
    for manager in MANAGERS:
        result = sh(PACKAGES[manager][2])
        assert result.returncode == 0, f"{manager}: {result.stdout}"
    versions = {"cargo": "1.5.0", "pip": "2.0.0", "pip3": "0.10.1"}
    for manager in versions.keys() & set(MANAGERS):
        assert versions[manager] in sh(PACKAGES[manager][2]).stdout


def test_failed_reinstall_prints_real_errors(package_managers, answer):
    answer(" No")  # Don't set a remote
    packages = package_managers.backup / "packages"
    packages.mkdir()
    for manager in MANAGERS:
        (packages / f"{manager}_list.txt").write_text(f"{BROKEN[manager]}\n")

    output = shallow_backup("--reinstall-packages")

    summary = output.split("may not have been reinstalled:\n")[1]
    for manager in MANAGERS:
        # The manager's name, the command, and at least one line of its error
        assert re.search(rf"^{manager}\n  \$ .+\n    \S", summary, re.MULTILINE), (
            manager
        )
