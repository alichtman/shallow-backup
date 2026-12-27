# CLAUDE.md — shallow-backup

## Project Overview

**shallow-backup** is a CLI backup tool for macOS and Linux that backs up dotfiles, app configs, installed packages, and fonts — with git integration and secret detection. Written in Python 3, developed with 3.15.

## Quick Reference

Commands sourced from `docs/development-guide.md` and verified against `pyproject.toml`. Dependencies are managed with `uv` and locked in `uv.lock`.

```bash
# Dev environment setup (docs/development-guide.md)
uv sync

# Run from source
uv run python -m shallow_backup

# Run tests
uv run pytest

# Lint and format
uv run ruff check --fix
uv run ruff format

# Run tests with coverage (note: some tests may fail with coverage — see docs/development-guide.md)
uv run pytest --cov --cov-report html:code_coverage

# Interactive mode
uv run shallow-backup

# Full backup
uv run shallow-backup --backup-all

# Dry run
uv run shallow-backup --dry-run
```

## Architecture

### Entry Point

`shallow_backup/__main__.py` — Click-based CLI. All flags map to backup/reinstall operations or config management. Entry point registered in `pyproject.toml` as `shallow-backup=shallow_backup.__main__:cli`.

### Module Map

```
shallow_backup/
├── __main__.py        # CLI entry point (Click command)
├── backup.py          # backup_dotfiles(), backup_configs(), backup_packages(), backup_fonts()
├── reinstall.py       # reinstall_dotfiles(), reinstall_configs(), reinstall_packages(), reinstall_fonts()
├── config.py          # JSON config file (load, write, defaults), ConfigKeys
├── dotfiles_only.py   # Dotfiles-only mode (dotfiles_path in the config): no parent backup directory
├── sync/              # --sync-dots: three-way merge of installed dotfiles and the repo
│   ├── command.py     # sync_dotfiles(): runs the steps in order
│   ├── machine.py     # Reads the installed dotfiles
│   ├── merge.py       # Three-way merge of one file
│   ├── plan.py        # make_plan(): what a sync would do
│   ├── prompts.py     # Shows the plan, asks the user to choose and resolve conflicts
│   ├── ai_review.py   # Lets the tools in ai.py review the plan
│   ├── diverged.py    # Merges the remote's commits with this computer's, if both have new ones
│   ├── apply.py       # Commits the result and installs it
│   └── record.py      # The last synced version of each file
├── ai.py              # Optional AI review for --sync-dots (claude, codex, muse)
├── auto_backup.py     # --auto-backup checks and result, and the flags for the schedule
├── auto_backup_menu.py # "Automatic backups" in the menu
├── schedule/          # Runs --auto-backup with the system's scheduler
│   ├── job.py         # Scheduler: the interface that every scheduler has
│   ├── interval.py    # Reads crontab syntax
│   ├── launchd.py     # macOS
│   └── systemd.py     # Linux
├── state.py           # Log, result of the last automatic backup, and the lock
├── git_wrapper.py     # Git init, commit, push, trufflehog hook installation, DotfilesRepo (git objects and refs for sync)
├── utils.py           # Shell commands, file ops, path helpers, condition evaluation
├── prompts.py         # Interactive menus (inquirer-based)
├── printing.py        # Colored terminal output helpers
├── messages.py        # Messages class: text shown to the user
├── constants.py       # ProjInfo class (version, author, URLs, ASCII logo)
├── compatibility.py   # OS-specific paths (macOS vs Linux)
└── upgrade.py         # Config version compatibility checking
```

### Key Flows

**Backup:** CLI args or interactive menu → create/verify backup dir → run selected backup functions → git add/commit/push with trufflehog pre-commit hook.

**Reinstall:** Read backup dir → evaluate per-file reinstall conditions → copy files back to original locations. Absolute paths stored with `:` prefix in config.

**Dotfile backup** copies files in parallel with a thread pool. Supports conditional backup/reinstall via bash expressions in config (`backup_condition` / `reinstall_condition`).

**Multi-system sync** (`sync/`, README → "Synchronize dotfiles on multiple computers"): `--sync-dots` does a per-file three-way merge between the installed dotfiles, `HEAD` of the dotfiles repo, and the last synced version of each file, which is recorded in the local ref `refs/shallow-backup/synced`. `make_plan()` only reads; nothing changes until the user approves. `--backup-dots` and `--reinstall-dots` update the record for files that are identical on both sides. Don't tell users to run `--backup-dots` on a machine that is behind the repo: it silently reverts newer changes.

For a fresh machine, use `--restore-dots-from-repo <url or path>` if the dotfiles have their own repo. Otherwise (README → "Restore a full backup"): clone the backup repo, set `backup_path` in the config to point at it, then run `shallow-backup --reinstall-dots`.

**Automatic backups** (`auto_backup.py`, `schedule/`, README → "Back up automatically"): `--auto-backup-on` makes the schedule on this computer match `auto-backups` in the config. It's never done implicitly, because computers can share a config. The scheduler runs `--auto-backup`, which must never prompt, and refuses to run if it would revert newer changes in the repo. Only use schedulers through the interface in `schedule/job.py`. An interval that can't be translated exactly is an error. In launchd, days and weekdays need separate entries: one with both only runs on the weekday, although its man page says otherwise. systemd needs separate ones too, because it only runs if both match. `SHALLOW_BACKUP_SCHEDULE` is only set in scheduled runs.

**Lock** (`state.py`): anything that changes the backup calls `acquire_lock()` first, but only after a menu choice, so that an open menu doesn't block automatic backups.

**OS-conditional backup/reinstall** (README → "Conditional Backup and Reinstallation", implemented in `utils.py:evaluate_condition()`): Use `backup_condition` and `reinstall_condition` in the config to skip OS-specific files. Example: `"backup_condition": "uname -a | grep Darwin"` only backs up on macOS. Empty string or omitted = always run.

**OS-specific paths** (`compatibility.py`): Handles platform differences — config paths (Sublime, VSCode, Terminal.app plist), font directories (`~/Library/Fonts` vs `/usr/local/share/fonts`), and application directories (`/Applications` vs `/usr/share/applications`).

**Secret detection** (README → "Secrets and safety", `git_wrapper.py:install_trufflehog_git_hook()`): `trufflehog` pre-commit hook runs before every commit. `.gitignore` files (configured via `root-gitignore` and `dotfiles-gitignore` config keys) exclude `.ssh/` and `.pypirc` by default.

**Dotfiles-only mode** (`dotfiles_only.py`, README → "Getting Started"): `--dots-repo`, or the question on the first run (`first_run_prompt()`, only in a terminal, which also offers to restore from a repo), saves `dotfiles_path` in the config. `--restore-dots-from-repo <url or path>` clones the repo (or uses one on disk where it is), uses its config and installs it on a new machine. Every action then works directly on that repo, and `backup_path` is ignored. Backups only replace configured paths, never the whole directory.

**Nested dotfiles repo** (`git_wrapper.py:handle_separate_git_dir_in_dotfiles()`): If `dotfiles/` contains its own `.git`, it's treated as a submodule (README → "Keep your dotfiles in a separate repo"). `shallow-backup` prompts to commit/push the nested repo first before handling the parent.

### Config File

JSON config at `$SHALLOW_BACKUP_CONFIG_DIR/shallow-backup.json`, falling back to `$XDG_CONFIG_HOME/shallow-backup.json`, then `~/.config/shallow-backup.json`.

Key fields: `backup_path` (optional, defaults to `$XDG_DATA_HOME/shallow-backup`), `dotfiles_path` (optional), `dotfiles` (with optional conditions), `config_mapping`, `root-gitignore`, `dotfiles-gitignore`, `ai_tool`, `auto-backups`. `write_config()` keeps the formatting of the existing file.

### Dependencies

- `click` — CLI framework
- `inquirer` — interactive prompts
- `colorama` — colored output
- `gitpython` — git operations
- `cronsim` — reads the schedule of automatic backups
- `filelock` — keeps two runs from changing the backup at once
- `trufflehog` — secret detection (pre-commit hook, required)

## Code Style

- **Indentation:** Tabs (width 4). PRs with indentation changes will not be merged.
- **Linter/Formatter:** Ruff (enforced via GitHub Actions)
- **Style:** PEP8 generally, but readability > strict compliance
- **Files:** Must end with a newline

## Testing

Tests live in `tests/`. They use temp directories under `~/SHALLOW-BACKUP-TEST-DIRECTORY` and clean up after themselves. All existing tests must pass before PRs are opened.

## Output Directory Structure

```
<backup_path>/
├── dotfiles/       # Home-relative and absolute-path dotfiles
├── configs/        # App configs (VSCode, Sublime, Terminal.app)
├── packages/       # Package lists (brew, pip, npm, cargo, gem, snap, etc.)
└── fonts/          # .ttf and .otf files
```

## Color Conventions

- **Red:** Errors, dangerous actions
- **Green:** Prompts
- **Yellow:** Git operations
- **Blue:** Status messages
