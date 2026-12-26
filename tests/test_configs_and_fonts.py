import shutil

import pytest

from shallow_backup.backup import backup_configs, backup_fonts
from shallow_backup.reinstall import reinstall_configs, reinstall_fonts


@pytest.fixture
def configs(sandbox):
    """Map one config file and one config folder, and create both."""
    app = sandbox.home / "app"
    (app / "folder").mkdir(parents=True)
    (app / "settings.json").write_text("settings")
    (app / "folder" / "snippet").write_text("snippet")
    sandbox.write_config(
        config_mapping={
            str(app / "settings.json"): "app/settings",
            str(app / "folder"): "app/folder",
            str(app / "missing"): "app/missing",
        }
    )
    return app


def test_backup_configs(sandbox, configs):
    dest = sandbox.backup / "configs"
    backup_configs(str(dest), skip=True)

    assert (dest / "app/settings").read_text() == "settings"
    assert (dest / "app/folder/snippet").read_text() == "snippet"
    assert not (dest / "app/missing").exists()


def test_backup_configs_dry_run(sandbox, configs, capsys):
    dest = sandbox.backup / "configs"
    backup_configs(str(dest), dry_run=True, verbose=True)

    assert not dest.exists()
    assert "settings.json" in capsys.readouterr().out


@pytest.fixture
def saved_configs(sandbox, configs):
    saved = sandbox.backup / "configs"
    (saved / "app/folder").mkdir(parents=True)
    (saved / "app/settings").write_text("saved settings")
    (saved / "app/folder/snippet").write_text("saved snippet")
    return saved


def test_reinstall_configs(configs, saved_configs):
    (configs / "folder" / "snippet").unlink()
    (configs / "folder").rmdir()

    reinstall_configs(str(saved_configs))

    assert (configs / "settings.json").read_text() == "saved settings"
    assert (configs / "folder/snippet").read_text() == "saved snippet"


def test_reinstall_configs_dry_run(configs, saved_configs):
    reinstall_configs(str(saved_configs), dry_run=True, verbose=True)
    assert (configs / "settings.json").read_text() == "settings"


def test_reinstall_configs_merges_into_existing_folder(configs, saved_configs):
    (configs / "folder/local-only").write_text("keep me")
    reinstall_configs(str(saved_configs))
    assert (configs / "folder/local-only").read_text() == "keep me"
    assert (configs / "folder/snippet").read_text() == "saved snippet"


def test_reinstall_configs_to_path_with_spaces(sandbox):
    support = sandbox.home / "Application Support"
    support.mkdir()
    sandbox.write_config(config_mapping={str(support / "settings.json"): "settings"})
    saved = sandbox.backup / "configs"
    saved.mkdir()
    (saved / "settings").write_text("saved")

    reinstall_configs(str(saved))
    assert (support / "settings.json").read_text() == "saved"


def test_reinstall_config_creates_missing_parent_folder(configs, saved_configs):
    shutil.rmtree(configs)
    reinstall_configs(str(saved_configs))
    assert (configs / "settings.json").read_text() == "saved settings"


@pytest.mark.parametrize("prefix", ["~", "$HOME", "${HOME}"])
def test_configs_expand_home_and_variables(sandbox, monkeypatch, prefix):
    """The same config works for users with different home directories."""
    monkeypatch.setenv("APP_NAME", "my app")
    sandbox.write_config(
        config_mapping={
            f"{prefix}/app/settings.json": "$APP_NAME/settings",
            f"{prefix}/app/folder": "$APP_NAME/folder",
        }
    )
    app = sandbox.home / "app"
    (app / "folder").mkdir(parents=True)
    (app / "settings.json").write_text("settings")
    (app / "folder/snippet").write_text("snippet")
    dest = sandbox.backup / "configs"

    backup_configs(str(dest), skip=True)
    assert (dest / "my app/settings").read_text() == "settings"
    assert (dest / "my app/folder/snippet").read_text() == "snippet"

    other_home = sandbox.root / "other-home"
    other_home.mkdir()
    monkeypatch.setenv("HOME", str(other_home))
    reinstall_configs(str(dest))
    assert (other_home / "app/settings.json").read_text() == "settings"
    assert (other_home / "app/folder/snippet").read_text() == "snippet"


@pytest.fixture
def fonts_dir(sandbox, monkeypatch):
    fonts = sandbox.root / "system-fonts"
    fonts.mkdir()
    monkeypatch.setattr("shallow_backup.backup.get_fonts_dir", lambda: str(fonts))
    monkeypatch.setattr("shallow_backup.reinstall.get_fonts_dir", lambda: str(fonts))
    return fonts


def test_backup_fonts_only_copies_fonts(sandbox, fonts_dir):
    for name in ("a.ttf", "b.otf", "notes.txt"):
        (fonts_dir / name).write_text(name)
    dest = sandbox.backup / "fonts"

    backup_fonts(str(dest), skip=True)

    assert sorted(path.name for path in dest.iterdir()) == ["a.ttf", "b.otf"]


def test_backup_fonts_dry_run(sandbox, fonts_dir, capsys):
    (fonts_dir / "a.ttf").write_text("font")
    dest = sandbox.backup / "fonts"

    backup_fonts(str(dest), dry_run=True, verbose=True)

    assert not dest.exists()
    assert "a.ttf" in capsys.readouterr().out


def test_backup_fonts_without_a_fonts_dir(sandbox, fonts_dir, capsys):
    fonts_dir.rmdir()
    backup_fonts(str(sandbox.backup / "fonts"), skip=True)
    assert "No fonts directory found" in capsys.readouterr().out


def test_backup_fonts_with_spaces(sandbox, fonts_dir):
    (fonts_dir / "Fira Code.ttf").write_text("font")
    dest = sandbox.backup / "fonts"
    backup_fonts(str(dest), skip=True)
    assert (dest / "Fira Code.ttf").exists()


def test_reinstall_fonts(sandbox, fonts_dir):
    saved = sandbox.backup / "fonts"
    saved.mkdir()
    (saved / "a.ttf").write_text("font")

    reinstall_fonts(str(saved), dry_run=True, verbose=True)
    assert list(fonts_dir.iterdir()) == []

    reinstall_fonts(str(saved))
    assert (fonts_dir / "a.ttf").read_text() == "font"


def test_reinstall_fonts_with_spaces(sandbox, fonts_dir):
    saved = sandbox.backup / "fonts"
    saved.mkdir()
    (saved / "Fira Code.ttf").write_text("font")
    reinstall_fonts(str(saved))
    assert (fonts_dir / "Fira Code.ttf").exists()
