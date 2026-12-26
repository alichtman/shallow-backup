# shallow-backup

[![Downloads](http://pepy.tech/badge/shallow-backup)](https://pepy.tech/projects/shallow-backup)
[![CI](https://github.com/alichtman/shallow-backup/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/alichtman/shallow-backup/actions/workflows/ci.yml?query=branch%3Amain)
[![Codacy Badge](https://api.codacy.com/project/badge/Grade/1719da4d7df5455d8dbb4340c428f851)](https://www.codacy.com/app/alichtman/shallow-backup?utm_source=github.com&utm_medium=referral&utm_content=alichtman/shallow-backup&utm_campaign=Badge_Grade)

<!-- [![Coverage Status](https://coveralls.io/repos/github/alichtman/shallow-backup/badge.svg?branch=master)](https://coveralls.io/github/alichtman/shallow-backup?branch=master) -->

`shallow-backup` lets you easily create lightweight backups of installed packages, applications, fonts and dotfiles, and automatically push them to a remote Git repository.

I use it to manage [my dotfiles](https://github.com/alichtman/dotfiles).

![Shallow Backup GIF Demo](img/shallow-backup-demo.gif)

# Contents

- [Why?](#why)
- [Installation](#installation)
  - [Method 1: <a href="https://pypi.org/project/shallow-backup/" rel="nofollow">pipx</a>](#method-1-pipx)
  - [Method 2: `uv`](#method-2-uv)
  - [Method 3: Install From Source](#method-3-install-from-source)
- [Dependencies](#dependencies)
- [Getting Started](#getting-started)
  - [Back up your dotfiles](#back-up-your-dotfiles)
  - [Set up another computer](#set-up-another-computer)
  - [Day to day](#day-to-day)
  - [Back up everything](#back-up-everything)
- [Usage](#usage)
- [Recipes](#recipes)
  - [Switch to only backing up dotfiles](#switch-to-only-backing-up-dotfiles)
  - [Maintain a separate repo for your dotfiles](#maintain-a-separate-repo-for-your-dotfiles)
  - [Synchronize dotfiles on multiple computers](#synchronize-dotfiles-on-multiple-computers)
  - [Reinstall dotfiles from a backup](#reinstall-dotfiles-from-a-backup)
- [What can I back up?](#what-can-i-back-up)
- [Configuration](#configuration)
  - [Conditional Backup and Reinstallation](#conditional-backup-and-reinstallation)
- [Git Integration](#git-integration)
  - [A Word of Caution](#a-word-of-caution)
  - [.gitignore](#gitignore)
- [Output Structure](#output-structure)
- [Want to Contribute?](#want-to-contribute)

### Why?

I wanted a tool that allows you to:

- Back up dotfiles _from where they live on the system_.
- Back up files from _any_ path on the system, not just `$HOME`.
- Reinstall them from the backup directory idempotently.
- Backup and reinstall files conditionally, so you can easily manage dotfiles across multiple systems.
- Copy files on installation and backup, as opposed to symlinking them.
- Backup package installations in a highly compressed manner.
- Not worry about accidentally doing something dangerous / destructive (is user-protective).

`shallow-backup` checks all of those boxes.

### Installation

---

> **Warning**
> Be careful running this with elevated privileges. Code execution can be achieved with write permissions on the config file.

#### Method 1: [`pipx`](https://pypi.org/project/shallow-backup/)

```bash
$ pipx install shallow-backup
```

#### Method 2: [`uv`](https://docs.astral.sh/uv/)

```bash
$ uv tool install shallow-backup
```

#### Method 3: Install From Source

```bash
$ git clone https://www.github.com/alichtman/shallow-backup.git
$ cd shallow-backup
$ uv tool install .
```

### Dependencies

---

- `pre-commit`
- `trufflehog`

Install both before your first backup. `shallow-backup` uses them to scan every commit for secrets, and stops before committing if they're missing. With Homebrew, run `$ brew install pre-commit trufflehog`.

### Getting Started

---

`shallow-backup` copies your dotfiles into a git repo, and copies them back when you need them. The originals stay where they are, and nothing is symlinked.

#### Back up your dotfiles

1. Create an empty repo on GitHub, or wherever you host git repos. Make it private if you aren't sure what's in your dotfiles.

2. The usual shell, git, tmux and Vim files are [backed up by default](#what-can-i-back-up). Add any others you care about:

   ```bash
   $ shallow-backup --add-dot ~/.config/kitty
   ```

   Run it once for each file or folder. To see or change the whole list, run `$ shallow-backup --edit`.

3. Back up:

   ```bash
   $ shallow-backup --backup-dots
   ```

   The first time, it asks what to manage. Choose **Just my dotfiles**, and press Enter to keep the repo in the default location, or type another path. Then it asks for a remote: enter the URL of your empty repo.

   It copies your dotfiles, shows what changed, and offers to commit and push. Read the list of files before you say yes.

   Dotfiles in the list that don't exist on this computer are skipped.

#### Set up another computer

Once your dotfiles are pushed, install `shallow-backup` on the other computer and run:

```bash
$ shallow-backup --bootstrap-dots <url of your dotfiles repo>
```

Or run `$ shallow-backup` and choose **Set up this computer from a dotfiles repo I already have**.

This clones the repo, uses the `shallow-backup` config in it, and installs your dotfiles. If any files on the computer are different from the ones in the repo, it lists them and asks before replacing them.

Files outside your home directory, like `/etc/zshenv`, usually need root to install. They're listed at the end so that you can copy them yourself. In the repo, they're in a folder that starts with `:`, like `:etc/zshenv`.

> **Warning**
> Don't choose **Just my dotfiles** on a second computer. The backup would copy that computer's dotfiles over the ones in the repo.

#### Day to day

| You want to | Run |
| --- | --- |
| Save changes, if you use one computer | `shallow-backup --backup-dots` |
| Share changes between computers | `shallow-backup --sync-dots` |
| Put the repo's version back on this computer | `shallow-backup --reinstall-dots` |
| Start backing up another file or folder | `shallow-backup --add-dot <path>` |
| See what a command would do | Add `--dry-run` |

If you use more than one computer, use `--sync-dots` instead of `--backup-dots`. It [merges changes from both sides](#synchronize-dotfiles-on-multiple-computers).

#### Back up everything

To also back up packages, fonts and app configs, choose **Everything** when you're asked what to manage, or run `$ shallow-backup --backup-all`. These backups go in `~/shallow-backup`, with [one folder for each type](#output-structure).

### Usage

---

- To start the interactive program, run `$ shallow-backup`.
- To backup your dotfiles, run `$ shallow-backup --backup-dots`.

`shallow-backup` was built with scripting in mind. Every feature that's supported in the interactive program is supported with command line arguments.

```shell
Usage: shallow-backup [OPTIONS]

  Easily back up installed packages, dotfiles, and more.
  Use --edit to change which files are backed up.

  Written by Aaron Lichtman (@alichtman).

Options:

  --add-dot TEXT               Add a dotfile or dotfolder to config by path.
  --backup-all                 Full back up.
  --backup-configs             Back up app config files.
  --backup-dots                Back up dotfiles.
  --backup-fonts               Back up installed fonts.
  --backup-packages            Back up package libraries.
  --bootstrap-dots URL         Set up a new machine: clone your dotfiles repo
                               (to --dots-repo, if given) and install it.
  --delete-config              Delete config file.
  --destroy-backup             Delete backup directory.
  --dots-repo TEXT             Only manage the dotfiles repo in this directory,
                               from now on. With --remote, clones it if needed.
  --dry-run                    Don't change anything, just give verbose output.
  --new-path TEXT              Input a new back up directory path.
  --no-new-backup-path-prompt  Skip setting new back up directory path prompt.
  --no-splash                  Don't display splash screen.
  --reinstall-all              Full reinstallation.
  --reinstall-configs          Reinstall configs.
  --reinstall-dots             Reinstall dotfiles and dotfolders.
  --reinstall-fonts            Reinstall fonts.
  --reinstall-packages         Reinstall packages.
  --sync-dots                  Merge this machine's dotfiles with the repo, then
                               install the result.
  --ai-tool [claude|codex|muse]
                               AI tool to help with --sync-dots, instead of
                               ai_tool in the config.
  --no-ai                      Don't use AI for --sync-dots.
  --remote TEXT                Set remote URL for the git repo.

  --edit                       Open config file in $EDITOR.
  -v, --version                Display version and author info.
  -h, -help, --help            Show this message and exit.
```

### Recipes

---

#### Switch to only backing up dotfiles

If you're new to `shallow-backup`, see [Getting Started](#getting-started) instead.

Point `shallow-backup` at your dotfiles repo once:

```bash
$ shallow-backup --dots-repo ~/dotfiles
```

From then on, `--backup-dots`, `--reinstall-dots`, `--sync-dots` and the interactive menu work directly on that git repo. There is no parent `~/shallow-backup` directory, and packages, fonts and app configs are left alone.

- Backing up only replaces the paths in your config, so other files in the repo are safe. Files you delete from a backed up folder are also deleted from the repo, but a dotfile that doesn't exist on this computer stays in it.
- Rules in the repo's `.gitignore` are added to `dotfiles-gitignore` in the config. Make later changes there.
- The path is saved as `dotfiles_path` in the config. If your computers share the config, keep the repo in the same place on all of them.

If your dotfiles are already in their own repo in `~/shallow-backup/dotfiles`, move it first. This is the default location, but any other works too:

```bash
$ mkdir -p ~/.local/share/shallow-backup
$ mv ~/shallow-backup/dotfiles ~/.local/share/shallow-backup/dotfiles
$ shallow-backup --dots-repo ~/.local/share/shallow-backup/dotfiles
```

The default is `$XDG_DATA_HOME/shallow-backup/dotfiles` if you set `$XDG_DATA_HOME`.

To go back to full backups, remove `dotfiles_path` from the config with `$ shallow-backup --edit`.

#### Maintain a separate repo for your dotfiles

If you only back up dotfiles, [they already have their own repo](#back-up-your-dotfiles). This is for full backups. After making your first backup, `cd` into the `dotfiles/` directory and run `$ git init`. Create a `.gitignore`, and a create / set up (link the upstream remote, etc) a new repo on your favorite version control platform. With operations involving the parent `shallow-backup` repo, `shallow-backup` will prompt you interactively to update the nested submodule. After that is taken care of, `shallow-backup` will move on to updating the parent. The `dotfiles` repo will be tracked as a submodule.

#### Synchronize dotfiles on multiple computers

Run `shallow-backup --sync-dots` on each computer. It:

1. Pulls the latest changes from the remote.
2. Merges the dotfiles on this computer with the ones in the repo. It remembers which version of each file it last synced, so it can tell a change you made here from a change that this computer never got.
3. Shows you what will change, and asks about conflicts, new files and deletions. Nothing is changed until you choose to commit and install.
4. Commits the result, installs it on this computer, and offers to push it.

Add `--dry-run` to only see what would change.

If the repo's config has a new [`backup_condition` or `reinstall_condition`](#conditional-backup-and-reinstallation), you're asked before that command runs. `--dry-run` never runs new ones.

![Syncing dotfiles with help from Claude](img/sync-dots-demo.gif)

> **Warning**
> Don't use `--backup-dots` on a computer that is behind the repo. It copies this computer's files over the repo, which undoes every newer change without reporting a conflict.

The first time you sync a computer, there is no record of the last sync, so `shallow-backup` guesses it from the repo's history. Check those changes carefully.

The record is stored in the dotfiles repo as `refs/shallow-backup/synced`, and isn't pushed. The dotfiles from before the last sync are kept in `refs/shallow-backup/pre-sync`. To see an old version of a file, run `$ git show refs/shallow-backup/pre-sync:.config/zsh/.zshrc` in the dotfiles repo.

##### AI help with merging

`--sync-dots` can start Claude Code, Codex or Muse to resolve conflicts and check files that changed on both sides. It explains what it did and why before you approve anything. The first sync asks which tool you want, and saves your choice in the config for all of your machines:

```json
"ai_tool": "claude"
```

Use `"claude"`, `"codex"`, `"muse"`, or `false` to never use AI. `--ai-tool` and `--no-ai` override it for one sync.

The tool runs in a temporary directory with copies of only the files that need a review. Those copies are sent to the tool's provider. Files that look private (like `.ssh`) or where `trufflehog` finds a possible secret are left out, but no scan finds everything, so check the list before you start the tool. It isn't used if only one side changed.

If your dotfiles are in a separate repo, `--sync-dots` doesn't commit the updated submodule to the parent repo. The next backup will offer to do that.

#### Reinstall dotfiles from a backup

If you only back up dotfiles, use [`--bootstrap-dots`](#set-up-another-computer) on a new computer.

If they're part of a full backup:

1. Clone the backup repo to `~/shallow-backup`. If your dotfiles have [their own repo](#maintain-a-separate-repo-for-your-dotfiles) inside it, you can clone just that one, to `~/shallow-backup/dotfiles`.
2. Copy your config from `dotfiles/.config/shallow-backup.json` in the backup to `~/.config/shallow-backup.json`, or to `$XDG_CONFIG_HOME` if you set it. Check that `backup_path` in it is the directory you cloned to, not the `dotfiles` folder inside it.
3. Run `$ shallow-backup --reinstall-dots`.

Only the paths in your config are installed, so files like the repo's `README.md` and `.gitignore` are ignored.

### `zsh` Completions

Available in [`zsh-users/zsh-completions`](https://github.com/zsh-users/zsh-completions/blob/master/src/_shallow-backup). Follow the [installation instructions here](https://github.com/zsh-users/zsh-completions/tree/master#using-zsh-frameworks).

### What can I back up?

---

By default, `shallow-backup` backs these up.

1. Dotfiles and dotfolders

   - `~/.bash_profile`
   - `~/.bashrc`
   - `~/.config/git/`
   - `~/.config/nvim/`
   - `~/.config/shallow-backup.json`
   - `~/.config/tmux/`
   - `~/.config/zsh/`
   - `~/.gitconfig`
   - `~/.profile`
   - `~/.pypirc`
   - `~/.ssh/`
   - `~/.tmux.conf`
   - `~/.vimrc`
   - `~/.zprofile`
   - `~/.zshenv`
   - `~/.zshrc`

   Any that don't exist on your computer are skipped. New defaults aren't added to a config you already have.

   If a folder in the list is a git repo itself, its files are backed up, but not its history.

   `~/.ssh/` and `~/.pypirc` are copied, but `.gitignore` keeps them out of commits. Use `--add-dot` to add more.

2. App Config Files

   - VSCode
   - Sublime Text 2/3
   - Terminal.app

3. Installed Packages

   - `brew` and `cask`
   - `cargo`
   - `gem`
   - `pip`
   - `pip3`
   - `npm`
   - `macports`
   - `VSCode` Extensions
   - System Applications

4. User installed `fonts`.

### Configuration

If you'd like to modify which files are backed up, you can edit the `JSON` config file. This file is looked for in the following locations, in this order:

1. `$SHALLOW_BACKUP_CONFIG_DIR/shallow-backup.json`
2. `$XDG_CONFIG_HOME/shallow-backup.json`
3. `~/.config/shallow-backup.json`

#### Conditional Backup and Reinstallation

> **Warning**
> This feature allows code execution (by design). If untrusted users can write to your config, they can achieve code execution next time you invoke `shallow-backup` _backup_ or _reinstall_ functions. Starting in `v5.2`, the config file will have default permissions of `644`, and a warning will be printed if others can write to the config.

Every key under dotfiles has two optional subkeys: `backup_condition` and `reinstall_condition`. Both of these accept expressions that will be evaluated with `bash`. An empty string (`""`) is the default value, and is considered to be `True`. If the return value of the expression is `0`, this is considered `True`. Otherwise, it is `False`. This lets you do simple things like preventing backup with:

```javascript
// Because `$ false` returns 1
"backup_condition": "false"
```

And also more complicated things like only backing up certain files if an environment variable is set:

```javascript
"backup_condition": "[[ -n \"$ENV_VAR\" ]]"
```

Here's a short example config. This one only backs up and installs `kitty`'s config on macOS:

```json
{
	"backup_path": "~/shallow-backup",
	"lowest_supported_version": "5.0.0a",
	"dotfiles": {
		".config/kitty": {
			"backup_condition": "uname | grep Darwin",
			"reinstall_condition": "uname | grep Darwin"
		},
		".config/nvim": {},
		"/etc/zshenv": {}
	},
	"root-gitignore": [".DS_Store", "dotfiles/.ssh", "dotfiles/.pypirc"],
	"dotfiles-gitignore": [".DS_Store", ".ssh", ".pypirc"],
	"config_mapping": {
		"/Users/me/Library/Preferences/com.apple.Terminal.plist": "terminal_plist"
	}
}
```

For a full config, see the one in [my dotfiles](https://github.com/alichtman/dotfiles/blob/main/.config/shallow-backup.json).

### Git Integration

---

#### A Word of Caution

This backup tool is git-integrated, meaning that you can easily store your backups remotely (on GitHub, for example.) Dotfiles and configuration files may contain sensitive information like API keys and ssh keys, and you don't want to make those public. To make sure no sensitive files are uploaded accidentally, `shallow-backup` writes a `.gitignore` file that excludes `.ssh/` and `.pypirc` by default. To commit them anyway, for example if you only back up locally, remove them from [`root-gitignore` and `dotfiles-gitignore` in the config](#gitignore). Don't edit the `.gitignore` file itself, because each backup writes it again from the config.

_If you choose to back up to a public repository, look at every file you're backing up to make sure you want it to be public._

> [!NOTE]
> As of `v6.2`, `trufflehog` is run as a required precommit hook and will detect secrets.

#### .gitignore

As of `v4.0`, any `.gitignore` changes should be made in the `shallow-backup` config file. `.gitignore` changes that are meant to apply to all directories should be under the `root-gitignore` key. Dotfile specific gitignores should be placed under the `dotfiles-gitignore` key. The original `default-gitignore` key in the config is still supported for backwards compatibility, however, converting to the new config format is strongly encouraged.

### Output Structure

---

This is the layout of a full backup. If you only back up dotfiles, the repo has just what's in the `dotfiles` folder here.

```shell
shallow-backup/
├── configs
│   ├── sublime2/
│   ├── sublime3/
│   ├── terminal_plist
│   └── vscode/
├── dotfiles
│   ├── .bash_profile
│   ├── .bashrc
│   ├── .config
│   │   ├── git/
│   │   ├── shallow-backup.json
│   │   └── ...
│   ├── .pypirc
│   ├── .ssh/
│   └── ...
├── fonts
│   ├── AllerDisplay.ttf
│   ├── Aller_Bd.ttf
│   └── ...
└── packages
    ├── brew_list.txt
    ├── cargo_list.txt
    ├── gem_list.txt
    ├── macports_list.txt
    ├── npm_list.txt
    ├── pip3_list.txt
    ├── pip_list.txt
    ├── system_apps_list.txt
    └── vscode_list.txt
```

### Want to Contribute?

---

Check out `CONTRIBUTING.md` and the `docs` directory.
