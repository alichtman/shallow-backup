"""
End-to-end test of --sync-dots: two computers with their own $HOME and clone sync through a
shared remote. It runs the real command in a real terminal and answers the real prompts.
Only trufflehog, pre-commit and the AI tool are stand-ins.

If Claude Code is installed and logged in, the test also runs with the real one, except in
CI. That uses your account. To watch it work:
    uv run pytest tests/test_sync_e2e.py -k live -s

To run all the tests without it:
    uv run pytest -k "not live"
"""

import fcntl
import json
import os
import pty
import re
import select
import shlex
import shutil
import struct
import subprocess
import sys
import termios
import time
from pathlib import Path

import pytest

import shallow_backup
from shallow_backup.constants import ProjInfo

DOWN, UP, ENTER = "\x1b[B", "\x1b[A", "\r"
CONFIG = ".config/shallow-backup.json"
# A complete escape sequence. The first kind is a query with a text argument.
ESCAPE = re.compile(
    rb"\x1bP.*?\x1b\\|\x1b\[[0-9;?>]*[@-~]|\x1b[()].|\x1b[^P\[()]", re.DOTALL
)
# The ones that are safe to show in another terminal: colors, moving up and erasing.
# Others would make it type an answer, or move the cursor to the wrong place.
VISIBLE = re.compile(rb"\x1b\[[0-9;]*[mAKJ]")
# The selected line of a menu, with or without a checkbox.
CURSOR = r"> +(?:\[.\] +)?(\S[^\r\n]*?) *\r?\n"

# Keeps the settings of both sides, and the repo's value if both have the same setting.
FAKE_CLAUDE = """\
import json, pathlib, re, sys
assert sys.stdin.isatty()
brief = pathlib.Path(re.fullmatch("Read (/.*) and follow it\\\\.", sys.argv[-1])[1])
paths = re.findall(r"^### `(\\d+)/`: `(.*)`$", brief.read_text(), re.MULTILINE)
reasons = {}
for number, path in paths:
    merged = pathlib.Path(number, "merged")
    def keep_both(match):
        repo, machine = match[1].splitlines(True), match[2].splitlines(True)
        names = [line.split("=")[0] for line in repo]
        return "".join(repo + [x for x in machine if x.split("=")[0] not in names])
    conflict = r"<<<<<<< [^\\n]*\\n(.*?)(?:\\|{7} .*?)?=======\\n(.*?)>>>>>>> [^\\n]*\\n"
    merged.write_text(re.sub(conflict, keep_both, merged.read_text(), flags=re.DOTALL))
    reasons[path] = f"Kept both sides of {path}."
json.dump(reasons, open("decisions.json", "w"))
"""


class Terminal:
    """Runs a command in a terminal, and answers its prompts like a person would."""

    # Show the output while it runs.
    show = False

    def __init__(self, command, env, cwd, timeout):
        self.timeout = timeout
        self.unshown = b""
        if self.show:
            print(
                f"\n\n======== {cwd.name}: shallow-backup --sync-dots ========",
                flush=True,
            )
        self.master, slave = pty.openpty()
        # Wide enough that prompts and paths aren't cut off.
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 60, 250, 0, 0))
        self.process = subprocess.Popen(
            command,
            env=env,
            cwd=cwd,
            stdin=slave,
            stdout=slave,
            stderr=slave,
            start_new_session=True,
        )
        os.close(slave)
        self.raw = b""
        self.seen = 0

    @property
    def text(self):
        text = self.raw.decode(errors="replace")
        return re.sub(r"\x1b(\[[0-9;?]*[ -/]*[@-~]|[()][A-Z0-9]|[=>78])", "", text)

    def read(self, timeout):
        """Returns False if the command has exited."""
        if select.select([self.master], [], [], timeout)[0]:
            try:
                data = os.read(self.master, 65536)
            except OSError:
                # How Linux reports that the other end is closed.
                data = b""
            # Programs wait for the terminal to answer when they ask for the cursor position.
            queries = (self.raw + data).count(b"\x1b[6n") - self.raw.count(b"\x1b[6n")
            self.raw += data
            if self.show:
                self.show_output(data)
            if queries:
                os.write(self.master, b"\x1b[1;1R" * queries)
            return bool(data)
        return True

    def show_output(self, data):
        output = ESCAPE.sub(
            lambda match: match[0] if VISIBLE.fullmatch(match[0]) else b"",
            self.unshown + data,
        )
        # Keep a sequence that isn't complete yet for the next time.
        start = output.rfind(b"\x1b")
        if start == -1 or VISIBLE.match(output, start):
            start = len(output)
        self.unshown = output[start:]
        sys.stdout.buffer.write(output[:start])
        sys.stdout.buffer.flush()

    def fail(self, message):
        self.process.kill()
        pytest.fail(f"{message}. Output:\n{self.text[-4000:]}")

    def wait_for(self, pattern, timeout=None):
        """Wait for new output. Returns None if there's a timeout and it passed."""
        deadline = time.monotonic() + (timeout or self.timeout)
        running = True
        while True:
            match = re.compile(pattern).search(self.text, self.seen)
            if match:
                self.seen = match.end()
                return match
            if not running:
                self.fail(f"Exited while waiting for {pattern!r}")
            if time.monotonic() > deadline:
                if timeout:
                    return None
                self.fail(f"Timed out waiting for {pattern!r}")
            running = self.read(0.1)

    def answer(self, prompt, choice, select_it=False):
        """Move the cursor of a menu to a choice, and press enter."""
        self.wait_for(re.escape(prompt))
        cursor = self.wait_for(CURSOR)[1]
        self.settle()
        key = DOWN
        for _ in range(50):
            if cursor.startswith(choice):
                self.press((" " if select_it else "") + ENTER)
                return
            self.press(key)
            moved = self.wait_for(CURSOR, timeout=2)
            if moved and moved[1] == cursor:
                key = UP
            elif moved:
                cursor = moved[1]
            self.settle()
        self.fail(f"Couldn't choose {choice!r} for {prompt!r}")

    def press(self, keys):
        self.seen = len(self.text)
        os.write(self.master, keys.encode())

    def settle(self):
        """Wait until the menu is drawn and listening. Keys pressed earlier are lost."""
        size = None
        while size != len(self.raw):
            size = len(self.raw)
            self.read(0.2)

    def exit_code(self):
        deadline = time.monotonic() + self.timeout
        while self.read(0.1):
            if time.monotonic() > deadline:
                self.fail("Didn't exit")
        os.close(self.master)
        return self.process.wait(timeout=10)


class Computer:
    def __init__(self, root, name, remote, bin_dir):
        self.home = root / name
        self.dots = self.home / "shallow-backup" / "dotfiles"
        self.dots.parent.mkdir(parents=True)
        (self.home / ".gitconfig-test").write_text(
            f"[user]\nname = {name}\nemail = {name}@example.com\n"
        )
        self.env = {
            "HOME": str(self.home),
            # The real Claude Code needs this to find its login on macOS.
            "USER": os.environ.get("USER", "test"),
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            # Test this checkout, not an installed version.
            "PYTHONPATH": str(Path(shallow_backup.__file__).parents[1]),
            "TERM": "xterm-256color",
            "LANG": "C.UTF-8",
            "GIT_CONFIG_GLOBAL": str(self.home / ".gitconfig-test"),
            "GIT_CONFIG_NOSYSTEM": "1",
            # Accept the commit message, and don't open a pager.
            "GIT_EDITOR": "true",
            "GIT_PAGER": "cat",
        }
        subprocess.run(
            ["git", "clone", "-q", str(remote), str(self.dots)],
            env=self.env,
            check=True,
            capture_output=True,
        )

    def git(self, *args):
        return subprocess.run(
            ["git", *args],
            cwd=self.dots,
            env=self.env,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def install(self, files):
        for path, contents in files.items():
            file = self.home / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(contents)

    def installed(self, path):
        file = self.home / path
        return file.read_text() if file.exists() else None

    def sync(self, timeout=30):
        command = [sys.executable, "-m", "shallow_backup", "--no-splash", "--sync-dots"]
        return Terminal(command, self.env, self.home, timeout)


@pytest.fixture(autouse=True)
def show_output_with_s(request, monkeypatch):
    monkeypatch.setattr(Terminal, "show", request.config.getoption("capture") == "no")


@pytest.fixture
def bin_dir(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("trufflehog", "pre-commit"):
        (bin_dir / name).write_text("#!/bin/sh\nexit 0\n")
        (bin_dir / name).chmod(0o755)
    return bin_dir


def add_claude(bin_dir, script):
    (bin_dir / "claude").write_text(f"#!/bin/sh\n{script}\n")
    (bin_dir / "claude").chmod(0o755)


def config_text(*entries):
    config = {
        "backup_path": "~/shallow-backup",
        "lowest_supported_version": ProjInfo.VERSION,
        "dotfiles": {entry: {} for entry in [*entries, CONFIG]},
        "root-gitignore": [],
        "dotfiles-gitignore": [],
        "config_mapping": {},
    }
    return json.dumps(config, indent=2) + "\n"


ZSHRC = "".join(f"alias a{i}='echo {i}'\n" for i in range(20))
OLD = {
    CONFIG: config_text(".zshrc", ".tool", ".old-app"),
    ".zshrc": ZSHRC,
    ".tool/settings": "[core]\neditor = vim\n",
    ".tool/unchanged": "same\n",
    ".old-app/config": "old\n",
}


def check_sync_between_two_computers(tmp_path, bin_dir, timeout=30):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", remote], check=True)
    laptop = Computer(tmp_path, "laptop", remote, bin_dir)
    laptop.git("checkout", "-q", "-B", "main")

    # Both computers start with the same dotfiles.
    for path, contents in OLD.items():
        file = laptop.dots / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(contents)
    laptop.git("add", "-A")
    laptop.git("commit", "-q", "-m", "Old dotfiles")
    laptop.git("push", "-q", "-u", "origin", "main")
    desktop = Computer(tmp_path, "desktop", remote, bin_dir)
    laptop.install(OLD)
    desktop.install(OLD)

    # 1. The laptop gets ahead. Its first sync asks which AI tool to use.
    new_config = config_text(".zshrc", ".tool", ".new-app")
    laptop.git("rm", "-q", "-r", ".old-app")
    laptop.git("commit", "-q", "-m", "Remove old-app")
    laptop.install(
        {
            CONFIG: new_config,
            ".zshrc": ZSHRC + "# laptop\n",
            ".tool/settings": "[core]\neditor = nvim\n",
            ".new-app": "new\n",
        }
    )
    sync = laptop.sync()
    sync.answer("Which tool do you want to use?", "Claude")
    # The history is only a guess the first time, so the AI is offered. Not needed here.
    sync.answer("Start Claude?", "No")
    sync.answer("Which new files should be added", ".new-app", select_it=True)
    sync.answer("What do you want to do?", "Commit and install")
    sync.answer("Delete them from this machine too?", "Yes")
    sync.answer("Push commit to remote?", "Yes")
    assert sync.exit_code() == 0, sync.text
    # Saving the choice only added a line.
    config = new_config.replace(
        '"config_mapping": {}\n', '"config_mapping": {},\n  "ai_tool": "claude"\n'
    )
    assert laptop.installed(CONFIG) == config
    assert laptop.installed(".old-app/config") is None

    # 2. The desktop is behind, and has its own changes. It knows which AI tool to use.
    desktop.install(
        {
            ".zshrc": "# desktop\n" + ZSHRC,
            ".tool/settings": "[core]\neditor = vim\npager = bat\n",
            ".tool/session": "private\n",
        }
    )
    sync = desktop.sync(timeout)
    sync.answer("Pull them first?", "Yes")
    assert "Which tool do you want to use?" not in sync.text
    # It explains what happens to the changes that don't need a review.
    sync.wait_for("Claude can review 2 of 6 changes")
    sync.wait_for("No review needed for the other 4")
    sync.wait_for("3 only changed in the repo")
    sync.wait_for("1 new on this machine")
    # And what Claude is going to do.
    sync.wait_for("Claude will be asked to:")
    sync.wait_for(r"1\. Resolve the conflicts in \.tool/settings")
    sync.wait_for(r"2\. Check that .* in \.zshrc")
    sync.answer("Start Claude?", "Yes")
    sync.wait_for("CLAUDE'S REVIEW")
    result = sync.wait_for("What Claude did, and why:|Continuing without")
    assert result[0].startswith("What"), sync.text
    sync.wait_for(r"\.tool/settings: resolved the conflict")
    # Don't add the new file.
    sync.answer("Which new files should be added", ".tool/session")
    sync.answer("What do you want to do?", "Commit and install")
    sync.answer("Delete them from this machine too?", "Yes")
    sync.answer("Push commit to remote?", "Yes")
    assert sync.exit_code() == 0, sync.text
    assert "git -C ~/shallow-backup/dotfiles show" in sync.text
    settings = desktop.installed(".tool/settings")
    assert settings == "[core]\neditor = nvim\npager = bat\n"
    assert desktop.installed(".zshrc") == f"# desktop\n{ZSHRC}# laptop\n"
    assert desktop.installed(".new-app") == "new\n"
    assert desktop.installed(".old-app/config") is None
    assert desktop.installed(".tool/session") == "private\n"

    # 3. The laptop gets the merged version. No AI needed.
    sync = laptop.sync()
    sync.answer("Pull them first?", "Yes")
    sync.answer("What do you want to do?", "Commit and install")
    assert sync.exit_code() == 0, sync.text
    assert "Start Claude?" not in sync.text

    # 4. Everything is the same everywhere, and the next sync has nothing to do.
    files = [CONFIG, ".zshrc", ".tool/settings", ".tool/unchanged", ".new-app"]
    for path in files:
        assert laptop.installed(path) == desktop.installed(path), path
        assert laptop.installed(path).strip() == laptop.git("show", f"HEAD:{path}")
    assert laptop.git("rev-parse", "HEAD") == desktop.git("rev-parse", "origin/main")
    tracked = laptop.git("ls-files").splitlines()
    assert sorted(tracked) == sorted([*files, ".pre-commit-config.yaml"])
    for computer in (laptop, desktop):
        assert computer.git("status", "--porcelain") == ""
        assert not (computer.home / ".cache/shallow-backup/ai-review").exists()
    sync = laptop.sync()
    sync.wait_for("already in sync")
    assert sync.exit_code() == 0
    # The records of the last sync stay on each computer.
    assert "shallow-backup" not in laptop.git("ls-remote", "origin")


def test_sync_between_two_computers(tmp_path, bin_dir):
    script = tmp_path / "claude.py"
    script.write_text(FAKE_CLAUDE)
    add_claude(bin_dir, f'exec {shlex.quote(sys.executable)} {script} "$@"')
    check_sync_between_two_computers(tmp_path, bin_dir)


def claude_is_ready():
    """Whether Claude Code is installed and logged in."""
    claude = shutil.which("claude")
    if not claude:
        return False
    status = [claude, "auth", "status"]
    return subprocess.run(status, capture_output=True, check=False).returncode == 0


@pytest.mark.skipif(bool(os.environ.get("CI")), reason="CI can't log in to Claude Code")
def test_live_sync_between_two_computers(tmp_path, bin_dir):
    if not claude_is_ready():
        pytest.skip("Claude Code isn't installed and logged in")
    # Non-interactive, so it exits by itself. It needs the real $HOME for the login.
    claude, home = shutil.which("claude"), os.path.expanduser("~")
    add_claude(bin_dir, f'HOME={shlex.quote(home)} exec {shlex.quote(claude)} -p "$@"')
    check_sync_between_two_computers(tmp_path, bin_dir, timeout=100)
