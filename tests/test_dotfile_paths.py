import threading

import pytest

from shallow_backup import backup, reinstall, utils
from shallow_backup.backup import backup_all, backup_dotfiles
from shallow_backup.reinstall import reinstall_all, reinstall_dotfiles


@pytest.fixture
def dots(sandbox):
    path = sandbox.backup / "dotfiles"
    path.mkdir()
    return path


def reinstall_dots(sandbox, dots, **kwargs):
    # home_path defaults to the real home directory, so it must always be passed.
    reinstall_dotfiles(str(dots) + "/", home_path=str(sandbox.home), **kwargs)


def test_absolute_path_round_trip(sandbox, dots):
    """Absolute paths are stored with a ':' prefix, then restored in place."""
    source = sandbox.root / "etc" / "tool.conf"
    source.parent.mkdir()
    source.write_text("original")
    sandbox.write_config(dotfiles={str(source): {}})

    backup_dotfiles(str(dots), skip=True)
    assert (dots / f":{str(source)[1:]}").read_text() == "original"

    source.write_text("changed")
    reinstall_dots(sandbox, dots)
    assert source.read_text() == "original"


def test_backup_defaults_to_home(sandbox, dots):
    (sandbox.home / ".zshenv").write_text("zsh")
    sandbox.write_config(dotfiles={".zshenv": {}})
    backup_dotfiles(str(dots), skip=True)
    assert (dots / ".zshenv").read_text() == "zsh"


def test_backup_path_with_spaces(sandbox, dots):
    (sandbox.home / ".my config").write_text("data")
    sandbox.write_config(dotfiles={".my config": {}})
    backup_dotfiles(str(dots), home_path=str(sandbox.home), skip=True)
    assert (dots / ".my config").exists()


@pytest.mark.parametrize(
    ("copy_function", "is_folder"),
    [("copy_dir_if_valid", True), ("copyfile_with_exception_handler", False)],
)
def test_backup_copies_in_parallel(
    sandbox, dots, monkeypatch, copy_function, is_folder
):
    """Each copy waits for the other to start, so copying serially would time out."""
    barrier = threading.Barrier(2, timeout=5)
    real_copy = getattr(backup, copy_function)

    def copy_after_both_start(src, dst):
        barrier.wait()
        real_copy(src, dst)

    names = (".one", ".two")
    for name in names:
        path = sandbox.home / name
        if is_folder:
            path.mkdir()
            path = path / "file"
        path.write_text(name)
    sandbox.write_config(dotfiles={name: {} for name in names})
    monkeypatch.setattr(backup, copy_function, copy_after_both_start)

    backup_dotfiles(str(dots), home_path=str(sandbox.home), skip=True)

    for name in names:
        path = dots / name / "file" if is_folder else dots / name
        assert path.read_text() == name


def test_backup_continues_after_a_folder_fails(sandbox, dots, monkeypatch, capsys):
    def fail(*_, **__):
        raise PermissionError(13, "denied")

    (sandbox.home / ".ssh").mkdir()
    (sandbox.home / ".zshenv").write_text("zsh")
    sandbox.write_config(dotfiles={".ssh": {}, ".zshenv": {}})
    monkeypatch.setattr("shallow_backup.utils.copytree", fail)

    backup_dotfiles(str(dots), home_path=str(sandbox.home), skip=True)

    assert "Error copying:" in capsys.readouterr().out
    assert (dots / ".zshenv").read_text() == "zsh"


@pytest.mark.parametrize(
    "paths",
    [
        [".config", ".config/tool", ".config/tool/file", ".config/other"],
        [".config/tool/file", ".config/tool", ".config"],
        [".config/"],
    ],
)
def test_backup_folder_and_paths_inside_it(sandbox, dots, capsys, paths):
    tool = sandbox.home / ".config" / "tool"
    tool.mkdir(parents=True)
    (tool / "file").write_text("tool")
    (sandbox.home / ".config" / "other").write_text("other")
    sandbox.write_config(dotfiles={path: {} for path in paths})

    backup_dotfiles(str(dots), home_path=str(sandbox.home), skip=True)

    assert "Error copying:" not in capsys.readouterr().out
    assert (dots / ".config" / "tool" / "file").read_text() == "tool"
    assert (dots / ".config" / "other").read_text() == "other"


def test_backup_path_inside_an_excluded_folder(sandbox, dots):
    """.cache is never copied, but a path inside it can still be asked for."""
    (sandbox.home / ".cache" / "tool").mkdir(parents=True)
    (sandbox.home / ".cache" / "tool" / "file").write_text("tool")
    (sandbox.home / ".cache" / "junk").write_text("junk")
    sandbox.write_config(dotfiles={".cache": {}, ".cache/tool": {}})

    backup_dotfiles(str(dots), home_path=str(sandbox.home), skip=True)

    assert (dots / ".cache" / "tool" / "file").read_text() == "tool"
    assert not (dots / ".cache" / "junk").exists()


def test_backup_dry_run(sandbox, dots, capsys):
    (dots / "old").write_text("keep me")
    (sandbox.home / ".zshenv").write_text("zsh")
    (sandbox.home / ".ssh").mkdir()
    sandbox.write_config(dotfiles={".zshenv": {}, ".ssh": {}})

    backup_dotfiles(str(dots), dry_run=True, verbose=True, home_path=str(sandbox.home))

    assert [path.name for path in dots.iterdir()] == ["old"]
    output = capsys.readouterr().out
    assert ".zshenv" in output
    assert ".ssh" in output


def test_reinstall_respects_conditions(sandbox, dots):
    for name in (".yes", ".no"):
        (dots / name).write_text(name)
    sandbox.write_config(
        dotfiles={
            ".yes": {"reinstall_condition": "true"},
            ".no": {"reinstall_condition": "false"},
        }
    )
    reinstall_dots(sandbox, dots)
    assert (sandbox.home / ".yes").exists()
    assert not (sandbox.home / ".no").exists()


def test_reinstall_dry_run(sandbox, dots, capsys):
    (dots / ".zshenv").write_text("zsh")
    sandbox.write_config(dotfiles={".zshenv": {}})
    reinstall_dots(sandbox, dots, dry_run=True, verbose=True)
    assert not (sandbox.home / ".zshenv").exists()
    assert ".zshenv" in capsys.readouterr().out


def test_reinstall_reports_a_file_where_a_folder_is_needed(sandbox, dots, capsys):
    (dots / ".config").mkdir()
    (dots / ".config" / "tool").write_text("new")
    (sandbox.home / ".config").write_text("I am a file")
    sandbox.write_config(dotfiles={".config": {}})

    reinstall_dots(sandbox, dots)

    assert (sandbox.home / ".config").read_text() == "I am a file"
    assert "require manual resolution" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (PermissionError(13, "denied", "/x/.git/objects/ab/cd"), " - /x/.git\n"),
        (FileNotFoundError(2, "missing", "/x/gone"), "ERROR: "),
    ],
)
def test_reinstall_reports_copy_errors(
    sandbox, dots, monkeypatch, capsys, error, message
):
    def fail(*_):
        raise error

    (dots / ".zshenv").write_text("zsh")
    sandbox.write_config(dotfiles={".zshenv": {}})
    monkeypatch.setattr(reinstall, "copy", fail)

    reinstall_dots(sandbox, dots)
    assert message in capsys.readouterr().out


def test_all_functions_call_every_section(monkeypatch):
    calls = []

    def record(module, name):
        monkeypatch.setattr(
            f"shallow_backup.{module}.{name}",
            lambda path, **kwargs: calls.append((name, path, kwargs["dry_run"])),
        )

    for name in ("dotfiles", "packages", "fonts", "configs"):
        record("backup", f"backup_{name}")
    for name in ("dotfiles", "packages", "fonts", "configs"):
        record("reinstall", f"reinstall_{name}")

    backup_all("d", "p", "f", "c", dry_run=True)
    reinstall_all("d", "p", "f", "c", dry_run=True)

    assert calls == [
        ("backup_dotfiles", "d", True),
        ("backup_packages", "p", True),
        ("backup_fonts", "f", True),
        ("backup_configs", "c", True),
        ("reinstall_dotfiles", "d", True),
        ("reinstall_packages", "p", True),
        ("reinstall_fonts", "f", True),
        ("reinstall_configs", "c", True),
    ]


def test_missing_dotfiles_are_skipped_quietly(sandbox, dots, capsys):
    (sandbox.home / ".zshrc").write_text("zsh")
    sandbox.write_config(dotfiles={".zshrc": {}, ".vimrc": {}, "/no/such/file": {}})

    backup_dotfiles(str(dots), home_path=str(sandbox.home), skip=True)

    output = capsys.readouterr().out
    assert "Error copying:" not in output
    assert "Not on this computer, skipped:" in output
    assert "~/.vimrc, /no/such/file" in output
    assert [path.name for path in dots.iterdir()] == [".zshrc"]


def test_broken_symlink_is_an_error(sandbox, dots, capsys):
    (sandbox.home / ".zshrc").symlink_to(sandbox.home / "gone")
    sandbox.write_config(dotfiles={".zshrc": {}})

    backup_dotfiles(str(dots), home_path=str(sandbox.home), skip=True)

    output = capsys.readouterr().out
    assert "Error copying:" in output
    assert "Not on this computer" not in output


def test_backup_of_a_folder_that_is_a_git_repo(sandbox, dots):
    """git would only commit a reference to the folder's own repo, not its files."""
    nvim = sandbox.home / ".config" / "nvim"
    for repo in (nvim, nvim / "plugin"):
        (repo / ".git").mkdir(parents=True)
        (repo / ".git" / "HEAD").write_text("ref: refs/heads/main")
        (repo / "init.lua").write_text("nvim")
    sandbox.write_config(dotfiles={".config/nvim": {}})

    backup_dotfiles(str(dots), home_path=str(sandbox.home), skip=True)

    backup = dots / ".config" / "nvim"
    assert (backup / "init.lua").read_text() == "nvim"
    assert not (backup / ".git").exists()
    assert (backup / "plugin" / ".git").is_dir()


@pytest.fixture
def old_backup(sandbox, dots):
    """.ssh and .zshrc were backed up, and changed since. .ssh/key can't be read anymore."""
    ssh = sandbox.home / ".ssh"
    ssh.mkdir()
    sandbox.write_config(dotfiles={".ssh": {}, ".zshrc": {}})
    for version in ("old", "new"):
        for path in (ssh / "key", ssh / "config", sandbox.home / ".zshrc"):
            path.write_text(version)
        if version == "old":
            (ssh / "removed").write_text("old")
            backup_dotfiles(str(dots), home_path=str(sandbox.home), skip=True)
            (ssh / "removed").unlink()
    (ssh / "key").unlink()
    (ssh / "key").symlink_to(sandbox.home / "gone")
    return ssh


@pytest.mark.parametrize("replace_all", [True, False])
def test_failed_file_in_a_folder_keeps_its_old_copy(
    sandbox, dots, old_backup, replace_all
):
    backup_dotfiles(
        str(dots), home_path=str(sandbox.home), skip=True, replace_all=replace_all
    )

    assert (dots / ".ssh" / "key").read_text() == "old"
    assert (dots / ".ssh" / "config").read_text() == "new"
    assert (dots / ".zshrc").read_text() == "new"
    assert not (dots / ".ssh" / "removed").exists()
    assert utils.copy_errors[str(old_backup / "key")] is True
    assert sorted(path.name for path in dots.iterdir()) == [".ssh", ".zshrc"]


def test_failed_folder_keeps_its_old_copy(sandbox, dots, old_backup, monkeypatch):
    def fail(*_, **__):
        raise PermissionError(13, "denied")

    monkeypatch.setattr(utils, "copytree", fail)
    backup_dotfiles(str(dots), home_path=str(sandbox.home), skip=True)
    assert (dots / ".ssh" / "key").read_text() == "old"
    assert (dots / ".ssh" / "removed").read_text() == "old"
    assert (dots / ".zshrc").read_text() == "new"


def test_interrupted_backup_keeps_the_old_one(sandbox, dots, old_backup, monkeypatch):
    def interrupt(*_):
        raise KeyboardInterrupt

    monkeypatch.setattr(backup, "copyfile_with_exception_handler", interrupt)
    with pytest.raises(KeyboardInterrupt):
        backup_dotfiles(str(dots), home_path=str(sandbox.home), skip=True)
    assert (dots / ".ssh" / "config").read_text() == "old"
    assert (dots / ".zshrc").read_text() == "old"
    assert sorted(path.name for path in dots.iterdir()) == [".ssh", ".zshrc"]


def test_backup_deletes_removed_dotfiles(sandbox, dots, old_backup):
    """Only copies of files that failed are kept."""
    sandbox.write_config(dotfiles={".ssh": {}})
    backup_dotfiles(str(dots), home_path=str(sandbox.home), skip=True)
    assert not (dots / ".zshrc").exists()


@pytest.mark.parametrize("replace_all", [True, False])
def test_skipped_condition_keeps_old_copy(sandbox, dots, monkeypatch, replace_all):
    (sandbox.home / ".zshrc").write_text("old")
    sandbox.write_config(dotfiles={".zshrc": {}})
    backup_dotfiles(
        str(dots), home_path=str(sandbox.home), skip=True, replace_all=replace_all
    )

    (sandbox.home / ".zshrc").write_text("new")
    sandbox.write_config(dotfiles={".zshrc": {"backup_condition": "false"}})
    monkeypatch.setattr(utils, "run_cmd_return_bool", lambda command: False)
    backup_dotfiles(
        str(dots), home_path=str(sandbox.home), skip=True, replace_all=replace_all
    )

    assert (dots / ".zshrc").read_text() == "old"


def test_skipped_absolute_path_keeps_old_copy(sandbox, dots, monkeypatch):
    source = sandbox.root / "etc" / "zsh" / "zshrc"
    source.parent.mkdir(parents=True)
    source.write_text("linux")
    sandbox.write_config(dotfiles={str(source): {}})
    backup_dotfiles(str(dots), home_path=str(sandbox.home), skip=True)

    sandbox.write_config(dotfiles={str(source): {"backup_condition": "false"}})
    monkeypatch.setattr(utils, "run_cmd_return_bool", lambda command: False)
    backup_dotfiles(str(dots), home_path=str(sandbox.home), skip=True)

    assert (dots / f":{str(source)[1:]}").read_text() == "linux"


def test_missing_dotfile_keeps_old_copy(sandbox, dots):
    (sandbox.home / ".zshrc").write_text("zsh")
    sandbox.write_config(dotfiles={".zshrc": {}})
    backup_dotfiles(str(dots), home_path=str(sandbox.home), skip=True)

    (sandbox.home / ".zshrc").unlink()
    backup_dotfiles(str(dots), home_path=str(sandbox.home), skip=True)

    assert (dots / ".zshrc").read_text() == "zsh"


def test_skipped_folder_merges_with_older_backup(sandbox, dots, monkeypatch):
    folder = sandbox.home / ".config"
    folder.mkdir()
    (folder / "old-only").write_text("old")
    (folder / "tool").write_text("old tool")
    sandbox.write_config(dotfiles={".config": {}})
    backup_dotfiles(str(dots), home_path=str(sandbox.home), skip=True)

    (folder / "old-only").unlink()
    (folder / "tool").write_text("new tool")
    (folder / "new-only").write_text("new")
    sandbox.write_config(
        dotfiles={
            ".config": {"backup_condition": "false"},
            ".config/tool": {},
        }
    )
    monkeypatch.setattr(utils, "run_cmd_return_bool", lambda command: False)
    backup_dotfiles(str(dots), home_path=str(sandbox.home), skip=True)

    assert (dots / ".config" / "old-only").read_text() == "old"
    assert (dots / ".config" / "tool").read_text() == "new tool"
    assert not (dots / ".config" / "new-only").exists()


def test_backup_of_read_only_folders_twice(sandbox, dots):
    folder = sandbox.home / ".plugins"
    (folder / "nested").mkdir(parents=True)
    (folder / "nested" / "file").write_text("data")
    sandbox.write_config(dotfiles={".plugins": {}})
    for path in (folder / "nested", folder):
        path.chmod(0o555)
    try:
        for _ in range(2):
            backup_dotfiles(str(dots), home_path=str(sandbox.home), skip=True)
        assert (dots / ".plugins" / "nested" / "file").read_text() == "data"
    finally:
        for path in (folder, folder / "nested"):
            path.chmod(0o755)
        utils.remove_path(dots)


def test_backup_never_replaces_its_own_git_dir(sandbox, dots):
    (dots / ".git").mkdir()
    (dots / ".git" / "HEAD").write_text("backup")
    (sandbox.home / ".git").mkdir()
    (sandbox.home / ".git" / "HEAD").write_text("home")
    sandbox.write_config(dotfiles={".git": {}})
    backup_dotfiles(str(dots), home_path=str(sandbox.home), skip=True)
    assert (dots / ".git" / "HEAD").read_text() == "backup"


def test_backup_to_a_relative_path(sandbox, dots, monkeypatch):
    (sandbox.home / ".zshrc").write_text("zsh")
    sandbox.write_config(dotfiles={".zshrc": {}})
    monkeypatch.chdir(dots.parent)
    backup_dotfiles("dotfiles/", home_path=str(sandbox.home), skip=True)
    assert (dots / ".zshrc").read_text() == "zsh"


@pytest.mark.parametrize("entry", ["tool", "tool/"])
def test_reinstall_does_not_copy_a_file_into_a_directory(sandbox, dots, capsys, entry):
    sandbox.write_config(dotfiles={entry: {}, ".zshrc": {}})
    (dots / "tool").write_text("repo")
    (dots / ".zshrc").write_text("repo")
    installed = sandbox.home / "tool"
    installed.mkdir()
    (installed / "tool").write_text("mine")

    reinstall_dotfiles(str(dots) + "/", home_path=str(sandbox.home))
    assert [file.name for file in installed.iterdir()] == ["tool"]
    assert (installed / "tool").read_text() == "mine"
    output = capsys.readouterr().out
    assert "is a directory" in output
    assert "require manual resolution" in output
    # The other files are still reinstalled
    assert (sandbox.home / ".zshrc").read_text() == "repo"
