# shallow-backup

[![Downloads](http://pepy.tech/badge/shallow-backup)](https://pepy.tech/projects/shallow-backup)
[![CI](https://github.com/alichtman/shallow-backup/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/alichtman/shallow-backup/actions/workflows/ci.yml?query=branch%3Amain)

<!-- [![Coverage Status](https://coveralls.io/repos/github/alichtman/shallow-backup/badge.svg?branch=master)](https://coveralls.io/github/alichtman/shallow-backup?branch=master) -->

`shallow-backup` backs up your dotfiles to a git repo, keeps them in sync between computers, and sets them up on a new one. It can also back up your installed packages, fonts and app configs.

```bash
$ shallow-backup --backup-dots                     # Back up your dotfiles
$ shallow-backup --restore-dots-from-repo <url>    # Set up another computer
$ shallow-backup --sync-dots                       # Merge changes from all of your computers
```

I use it to manage [my dotfiles](https://github.com/alichtman/dotfiles).

![Shallow Backup GIF Demo](img/shallow-backup-demo.gif)

# Contents

- [Why?](#why)
- [Installation](#installation)
  - [Method 1: `pipx`](#method-1-pipx)
  - [Method 2: `uv`](#method-2-uv)
  - [Method 3: Install From Source](#method-3-install-from-source)
  - [Dependencies](#dependencies)
  - [Supported Operating Systems](#supported-operating-systems)
- [Getting Started](#getting-started)
  - [Back up your dotfiles](#back-up-your-dotfiles)
  - [Set up another computer](#set-up-another-computer)
  - [Day to day](#day-to-day)
  - [Back up everything](#back-up-everything)
- [Recipes](#recipes)
  - [Synchronize dotfiles on multiple computers](#synchronize-dotfiles-on-multiple-computers)
  - [Different dotfiles on macOS and Linux](#different-dotfiles-on-macos-and-linux)
  - [Keep a file out of the repo](#keep-a-file-out-of-the-repo)
  - [Back up automatically](#back-up-automatically)
  - [Combine this computer's dotfiles with your repo](#combine-this-computers-dotfiles-with-your-repo)
  - [Move from a full backup to a dotfiles repo](#move-from-a-full-backup-to-a-dotfiles-repo)
- [Full backups](#full-backups)
  - [Keep your dotfiles in a separate repo](#keep-your-dotfiles-in-a-separate-repo)
  - [Restore a full backup](#restore-a-full-backup)
- [Configuration](#configuration)
  - [Where backups are stored](#where-backups-are-stored)
  - [Default dotfiles](#default-dotfiles)
  - [Conditional Backup and Reinstallation](#conditional-backup-and-reinstallation)
  - [Example config](#example-config)
  - [.gitignore](#gitignore)
- [Secrets and safety](#secrets-and-safety)
- [Command reference](#command-reference)
- [`zsh` Completions](#zsh-completions)
- [Want to Contribute?](#want-to-contribute)

### Why?

- Your dotfiles stay where they are. They're copied to the repo and back, not symlinked.
- It backs up files from _any_ path, not just `$HOME`.
- You can [use different dotfiles on different computers](#different-dotfiles-on-macos-and-linux).
- Package installations are saved as short lists.
- Every commit is scanned for secrets, and `--dry-run` shows what a command would do.

### Installation

---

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

#### Dependencies

`shallow-backup` uses `pre-commit` and `trufflehog` to scan every commit for secrets, and stops before committing if they're missing. Install both before your first backup. With Homebrew:

```bash
$ brew install pre-commit trufflehog
```

#### Supported Operating Systems

`shallow-backup` is fully supported on macOS and Linux, but not on Windows. On Windows, use it in [WSL](https://learn.microsoft.com/windows/wsl/install), and install it like on Linux. It backs up the dotfiles in your WSL home directory, not your Windows apps, fonts or settings.

### Getting Started

---

`shallow-backup` copies your dotfiles into a git repo, and copies them back when you need them. The originals stay where they are, and nothing is symlinked.

#### Back up your dotfiles

1. Create an empty repo on GitHub, or wherever you host git repos. Make it private if you aren't sure what's in your dotfiles.

2. The usual shell, git, tmux and Vim files are [backed up by default](#default-dotfiles). Add any others you care about:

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
$ shallow-backup --restore-dots-from-repo <url of your dotfiles repo>
```

Or run `$ shallow-backup` and choose **Set up this computer from a dotfiles repo I already have**.

If you've already cloned it, use its path instead of the URL, like `--restore-dots-from-repo ~/dotfiles`. `shallow-backup` keeps using the repo where it is, and doesn't pull first.

This clones the repo if needed, uses the `shallow-backup` config in it, and installs your dotfiles. If any files on the computer are different from the ones in the repo, it lists them and asks before replacing them.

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

To also back up packages, fonts and app configs, choose **All** when you're asked what to manage, or run `$ shallow-backup --backup-all`. These backups go in `~/.local/share/shallow-backup`, with one folder for each type. See [Full backups](#full-backups).

### Recipes

---

#### Synchronize dotfiles on multiple computers

Run `shallow-backup --sync-dots` on each computer. It:

1. Pulls the latest changes from the remote. If this computer has commits that aren't pushed yet, it merges both.
2. Merges the dotfiles on this computer with the ones in the repo. It remembers which version of each file it last synced, so it can tell a change you made here from a change that this computer never got.
3. Shows you what will change, and asks about conflicts, new files and deletions. Nothing is changed until you choose to commit and install.
4. Commits the result, installs it on this computer, and offers to push it.

If both sides changed the same lines, you can use the lines of one side and keep the other changes of both, edit the file yourself, or use one side's whole file.

Add `--dry-run` to only see what would change. It fetches from the remote, but doesn't merge anything.

If the repo's config has a new [`backup_condition` or `reinstall_condition`](#conditional-backup-and-reinstallation), you're asked before that command runs. `--dry-run` never runs new ones.

![Syncing dotfiles with help from Claude](img/sync-dots-demo.gif)

> **Warning**
> Don't use `--backup-dots` on a computer that is behind the repo. It copies this computer's files over the repo, which undoes every newer change without reporting a conflict.

The first time you sync a computer, there is no record of the last sync, so `shallow-backup` guesses it from the repo's history. Check those changes carefully.

##### AI help with merging

`--sync-dots` can start Claude Code, Codex or Muse to resolve conflicts and check files that changed on both sides. It explains what it did and why before you approve anything. The first sync asks which tool you want, and saves your choice in the config for all of your machines:

```json
"ai_tool": "claude"
```

To change it, pick "Change AI tool" in the menu. `ai_tool` can be `"claude"`, `"codex"`, `"muse"`, or `false` to never use AI. `--ai-tool` and `--no-ai` override it for one sync. Automatic backups also use this tool, to [write commit titles](#back-up-automatically).

The tool runs in a temporary directory with copies of only the files that need a review. Those copies are sent to the tool's provider. Files that look private (like `.ssh`) or where `trufflehog` finds a possible secret are left out, but no scan finds everything, so check the list before you start the tool. It isn't used if only one side changed.

If your dotfiles are in a separate repo, `--sync-dots` doesn't commit the updated submodule to the parent repo. The next backup will offer to do that.

##### Where the last sync is stored

The record is stored in the dotfiles repo as `refs/shallow-backup/synced`, and isn't pushed. The dotfiles from before the last sync are kept in `refs/shallow-backup/pre-sync`. To see an old version of a file, run `$ git show refs/shallow-backup/pre-sync:.config/zsh/.zshrc` in the dotfiles repo.

#### Different dotfiles on macOS and Linux

Give a dotfile a [condition](#conditional-backup-and-reinstallation) to only use it on some computers. This one is only backed up and installed on macOS:

```json
".config/karabiner": {
	"backup_condition": "uname | grep Darwin",
	"reinstall_condition": "uname | grep Darwin"
}
```

If you make a full backup, use `--sync-dots` instead of `--backup-dots` to share dotfiles like these. A full backup clears the `dotfiles` folder first, which removes the ones that were skipped on this computer.

#### Keep a file out of the repo

To back up a folder without everything in it, add a rule to `dotfiles-gitignore` in the config with `$ shallow-backup --edit`:

```json
"dotfiles-gitignore": [".DS_Store", ".ssh", ".pypirc", ".config/zsh/.zcompdump*"]
```

If the file was committed before, also run `$ git rm --cached <file>` in the dotfiles repo. It will still be in the repo's history.

#### Back up automatically

Run `$ shallow-backup` and choose **Automatic backups**. It asks how often to back up, and whether to push. If there's no backup yet, it helps you make the first one, so that you can check what's in it.

There are two separate things, and the menu says which of them each choice changes:

- The settings are in the config, which your computers can share.
- The schedule is installed on each computer that should back up automatically.

To do it without the menu, add this to the config with `$ shallow-backup --edit`:

```json
"auto-backups": {
	"schedule": "0 9 * * *",
	"auto-push-to-remote": false
}
```

`schedule` uses [crontab syntax](https://crontab.guru):

| `schedule` | Backs up |
|---|---|
| `0 * * * *` | Every hour |
| `0 9 * * *` | Every day at 9:00 |
| `0 9,18 * * *` | Every day at 9:00 and 18:00 |
| `0 9 * * mon-fri` | On weekdays at 9:00 |
| `0 20 * * sun` | On Sundays at 20:00 |

`@reboot` isn't supported, and neither are schedules that versions of cron don't agree on. To turn on automatic backups on this computer, run:

```bash
$ shallow-backup --auto-backup-on
```

This uses launchd on macOS. Linux isn't supported yet, but you can schedule `$ shallow-backup --auto-backup` yourself.

The schedule includes your `PATH` and variables like `GNUPGHOME`, because launchd doesn't have the ones from your shell. Run `--auto-backup-on` again whenever you change those or `schedule`, or move `shallow-backup`.

| To | Run |
|---|---|
| Show the logs of automatic backups | `--show-logs` |
| Turn off automatic backups on this computer | `--auto-backup-off` |
| Turn them off on all of your computers | Remove `auto-backups` from the config, and run `--auto-backup-off` on each one. Until you do, backups there fail once they have the new config. |

To test the schedule, choose **Back up now** in the menu. It runs the backup through the scheduler, and says whether it worked.

If the computer is asleep when it should back up, it backs up once when it wakes up. Backups are skipped while it's shut down or you're logged out.

An automatic backup includes everything that `--backup-all` does. It commits without asking, so nobody checks for secrets that `trufflehog` doesn't find. Think about that before you turn on `auto-push-to-remote`, especially if the repo is public.

- The commits are called "shallow-backup: automated backup". If [`ai_tool`](#ai-help-with-merging) is set, that tool writes the title instead. This sends the changes to its provider without asking first. Files that look private are left out, and nothing is sent if `trufflehog` finds a possible secret in the changes. If the tool fails or takes too long, the commit keeps the default title.
- If several computers share the repo, their commits can pile up on both sides. Run `--sync-dots` to merge them. Until then, pushes from this computer fail, but its backups are still committed.
- It doesn't back up if you pulled changes from another computer without installing them, because that would undo them. Use `--sync-dots` instead of `git pull`.
- Pushing has to work without a password or passphrase. Only the `ssh-agent` that comes with macOS is available, not one that your shell starts.
- If your commits are signed, signing has to work without a passphrase too.
- macOS may ask for permission when a backup reads folders like Desktop or Documents, and the backup waits for your answer, for up to 15 minutes. Other files need Full Disk Access. The permission belongs to the Python that runs `shallow-backup`, and `--auto-backup-on` prints its path. Add it in System Settings > Privacy & Security > Full Disk Access. This lets everything that runs with that Python read all of your files, and you may have to do it again after Python is updated.
- Only one `shallow-backup` can change the backup at a time. An automatic backup waits up to 10 minutes for another one to finish. If a scheduled backup takes over 15 minutes after that, it's stopped and counts as failed.
- The output is added to `$XDG_STATE_HOME/shallow-backup/auto-backup.log`, or `~/.local/state/shallow-backup/auto-backup.log`. Once it's bigger than 1 MB, only the newest half is kept. If a scheduled backup fails, you get a notification with the reason. For the details, run `$ shallow-backup --show-logs`, which opens the logs in your `$PAGER`. To check a backup yourself, run `$ shallow-backup --auto-backup`.

#### Combine this computer's dotfiles with your repo

If you already back up dotfiles on a computer, you can still set it up from your repo:

```bash
$ shallow-backup --restore-dots-from-repo <url of your dotfiles repo>
```

This uses the config in the repo. If this computer backs up dotfiles that aren't in it:

1. It lists them, and asks if you want to keep them. The old config is saved next to the new one, as `shallow-backup.json.bak`. Its `.gitignore` rules are always kept, so that files you were ignoring aren't committed.
2. It installs the dotfiles from the repo, and asks before replacing any files that are different.
3. It offers to add the ones you kept to the repo, so that your other computers get them too. This is a normal [sync](#synchronize-dotfiles-on-multiple-computers), so you see the changes before anything is committed. To do it later, run `$ shallow-backup --sync-dots`.

Restoring only changes this computer. Nothing is added to the repo unless you sync.

If you'd rather keep this computer's version of some files, say no to replacing them, and then run `--sync-dots`. The first sync has to guess which side is newer, so look at the changes before you commit them.

#### Move from a full backup to a dotfiles repo

If your dotfiles already have their own repo, point `shallow-backup` at it:

```bash
$ shallow-backup --dots-repo ~/dotfiles
```

If they don't, use the path of a new folder, and then run `$ shallow-backup --backup-dots`.

If the repo is in an old `~/shallow-backup/dotfiles`, move it first. This is the default location, but any other works too:

```bash
$ mkdir -p ~/.local/share/shallow-backup
$ mv ~/shallow-backup/dotfiles ~/.local/share/shallow-backup/dotfiles
$ shallow-backup --dots-repo ~/.local/share/shallow-backup/dotfiles
```

From then on, `--backup-dots`, `--reinstall-dots`, `--sync-dots` and the interactive menu work directly on that git repo. There is no parent backup directory, and packages, fonts and app configs are left alone.

- Backing up only replaces the paths in your config, so other files in the repo are safe. Files you delete from a backed up folder are also deleted from the repo, but a dotfile that doesn't exist on this computer stays in it.
- Rules in the repo's `.gitignore` are added to `dotfiles-gitignore` in the config. Make later changes there.
- The path is saved as `dotfiles_path` in the config. If your computers share the config, keep the repo in the same place on all of them.

To go back to full backups, run `$ shallow-backup --manage all`.

### Full backups

---

`$ shallow-backup --backup-all` backs up your [dotfiles](#default-dotfiles) and:

1. App Config Files

   - VSCode
   - Sublime Text 2/3
   - Terminal.app

2. Installed Packages

   - `brew` and `cask`
   - `cargo`
   - `gem`
   - `pip`
   - `pip3`
   - `npm`
   - `snap`, except for snaps installed from a local file. Reinstalling them uses `sudo`, and is skipped if you're not on Linux.
   - `macports`
   - `VSCode` Extensions
   - System Applications

3. User installed `fonts`.

It creates this in `$XDG_DATA_HOME/shallow-backup`, or `~/.local/share/shallow-backup` if you don't set `$XDG_DATA_HOME`. Use another directory with `--backup-path`, or move the backup with "Move backup" in the menu. That moves the whole directory, including your git repos. Backups from before this was the default stay where they are, usually in `~/shallow-backup`.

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
    ├── snap_list.txt
    ├── system_apps_list.txt
    └── vscode_list.txt
```

#### Keep your dotfiles in a separate repo

There are two ways to give your dotfiles their own repo:

- **If you only back up dotfiles**, they [already have one](#back-up-your-dotfiles).
- **If you make full backups**, you can nest a dotfiles repo in the backup. That way you can share your dotfiles without sharing the rest.

To set up a nested repo:

1. Make a full backup.
2. Create an empty repo for your dotfiles on GitHub, or wherever you host git repos.
3. Stop tracking the dotfiles in the parent repo, and turn the `dotfiles` folder into its own repo. No files are deleted:

   ```bash
   $ cd ~/.local/share/shallow-backup
   $ git rm -r --cached dotfiles
   $ cd dotfiles
   $ git init
   $ git remote add origin <url of your dotfiles repo>
   ```

From then on, backups offer to commit and push the dotfiles repo first, and then the parent repo. The parent only records which commit the dotfiles repo is on, so push both.

#### Restore a full backup

1. Clone the backup repo to `~/.local/share/shallow-backup`. If your dotfiles have [their own repo](#keep-your-dotfiles-in-a-separate-repo) inside it, also clone that one, to the `dotfiles` folder in it.
2. Copy your config from `dotfiles/.config/shallow-backup.json` in the backup to `~/.config/shallow-backup.json`, or to `$XDG_CONFIG_HOME` if you set it. Check that `backup_path` in it is the directory you cloned to, not the `dotfiles` folder inside it.
3. Run `$ shallow-backup --reinstall-all`, or `--reinstall-dots` for only the dotfiles.

Only the dotfiles in your config are installed, so files like the repo's `README.md` and `.gitignore` are ignored.

### Configuration

---

If you'd like to modify which files are backed up, you can edit the `JSON` config file. This file is looked for in the following locations, in this order:

1. `$SHALLOW_BACKUP_CONFIG_DIR/shallow-backup.json`
2. `$XDG_CONFIG_HOME/shallow-backup.json`
3. `~/.config/shallow-backup.json`

#### Where backups are stored

You only need one of these paths:

- `dotfiles_path` is the path of a dotfiles repo. If it's set, `shallow-backup` only manages that repo, unless `manage` is `"all"`.
- `backup_path` is the path of a full backup. The default is `$XDG_DATA_HOME/shallow-backup`, or `~/.local/share/shallow-backup`.

If you have both, `manage` chooses between them:

- `"dotfiles_only"` only manages the repo in `dotfiles_path`.
- `"all"` manages the full backup in `backup_path`.

Without `manage`, `dotfiles_path` is used, and `shallow-backup` asks you to choose the next time you run it without any flags. To change it later, pick "Change what to manage" in the menu, or run `$ shallow-backup --manage all` or `--manage dotfiles_only`. Each location has its own clone of your dotfiles, so run `$ shallow-backup --sync-dots` after switching. If your computers share the config, the choice applies to all of them.

#### Default dotfiles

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

Any that don't exist on your computer are skipped. If one exists but can't be copied, everything else is still backed up, and the run ends with an error that lists what failed. If an earlier backup has a copy of it, that copy is kept. New defaults aren't added to a config you already have.

If a folder in the list is a git repo itself, its files are backed up, but not its history.

`~/.ssh/` and `~/.pypirc` are copied, but `.gitignore` keeps them out of commits. Use `--add-dot` to add more.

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

#### Example config

Here's a short example config. This one only backs up and installs `kitty`'s config on macOS:

```json
{
	"backup_path": "~/.local/share/shallow-backup",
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
		"~/Library/Preferences/com.apple.Terminal.plist": "terminal_plist"
	}
}
```

Paths in `config_mapping` can use `~` and environment variables like `$HOME`, so the same config works on computers with different usernames. The names they're saved under can use environment variables too.

For a full config, see the one in [my dotfiles](https://github.com/alichtman/dotfiles/blob/main/.config/shallow-backup.json).

#### .gitignore

Each backup writes `.gitignore` from the config, so make changes there instead of in the file:

- `dotfiles-gitignore` is for the dotfiles repo.
- `root-gitignore` is for the parent repo of a full backup. Its paths start with `dotfiles/`.

`default-gitignore`, from before `v4.0`, still works in place of `root-gitignore`.

### Secrets and safety

---

- Dotfiles can contain API keys and passwords. If you back up to a public repo, look at every file to make sure you want it to be public.
- `trufflehog` scans every commit, and stops it if it finds anything that looks like a secret, even if it can't check whether it works. If it's a false alarm, add a `trufflehog:ignore` comment to that line. No scan finds everything, and plain passwords are often missed.
- The scan is set up in `.pre-commit-config.yaml` in the backup. `shallow-backup` keeps that file up to date, unless you change it. Then it asks first, and automatic backups leave it alone.
- `.ssh/` and `.pypirc` are copied, but [`.gitignore`](#gitignore) keeps them out of commits. To commit them anyway, remove them from `root-gitignore` and `dotfiles-gitignore` in the config.
- Anyone who can write to your config can run code as you, through [conditions](#conditional-backup-and-reinstallation). Be careful running `shallow-backup` with elevated privileges.

### Command reference

---

`$ shallow-backup` opens an interactive menu. Everything in it can also be done with command line arguments, so you can use it in scripts. The only exception is testing the schedule of automatic backups. You can pass several `--backup-*` or several `--reinstall-*` flags at once, but not both.

Three flags install dotfiles from the repo:

| Flag | Use it to |
|---|---|
| `--restore-dots-from-repo` | Set up a new computer |
| `--reinstall-dots` | Replace this computer's dotfiles with the ones in the repo |
| `--sync-dots` | Merge the changes on this computer and in the repo |

```shell
Usage: shallow-backup [OPTIONS]

  Easily back up installed packages, dotfiles, and more.
  Use --edit to change which files are backed up.

  Written by Aaron Lichtman (@alichtman).

Back up:
  --backup-all       Back up everything that's managed: only the dotfiles, if
                     manage is dotfiles_only.
  --backup-dots      Back up dotfiles.
  --backup-configs   Back up app config files.
  --backup-fonts     Back up installed fonts.
  --backup-packages  Back up package libraries.

Reinstall:
  --reinstall-all       Reinstall everything that's managed.
  --reinstall-dots      Replace this computer's dotfiles with the ones in the
                        backup.
  --reinstall-configs   Reinstall app config files.
  --reinstall-fonts     Reinstall fonts.
  --reinstall-packages  Reinstall packages.

Sync dotfiles between computers:
  --sync-dots                    Merge the changes on this computer and in the
                                 repo, then install the result.
  --ai-tool [claude|codex|muse]  AI tool to help with --sync-dots, instead of
                                 ai_tool in the config.
  --no-ai                        Don't use AI for --sync-dots.

Set up:
  --restore-dots-from-repo URL|PATH
                                  Set up a new computer from your dotfiles
                                  repo. Clones a URL (to --dots-repo, if
                                  given), or uses a repo that's already on
                                  disk.
  --dots-repo PATH                Only manage the dotfiles repo in this
                                  directory, from now on. With --remote,
                                  clones it if needed.
  --backup-path PATH              Manage a full backup in this directory, from
                                  now on. Doesn't move an existing backup.
  --manage [dotfiles_only|all]    Switch between the dotfiles repo and the
                                  full backup, if the config has both.
  --remote URL                    Set the remote URL of the git repo.
  --add-dot PATH                  Add a dotfile or dotfolder to the config.
  --edit                          Open the config file in $EDITOR.
  --delete-config                 Delete the config file.
  --destroy-backup                Delete the backup directory.

Automatic backups:
  --auto-backup-on   Turn on automatic backups on this computer, or apply
                     changes to their schedule in the config.
  --auto-backup-off  Turn off automatic backups on this computer. Doesn't
                     change the config.
  --show-logs        Show the logs of automatic backups.
  --auto-backup      Back up and commit without asking anything. Used by the
                     schedule.

Other options:
  --dry-run          Don't change anything, just give verbose output.
  --verbose          Print files being backed up or reinstalled.
  --no-splash        Don't display the splash screen.
  -v, --version      Display version and author info.
  -h, -help, --help  Show this message and exit.
```

### `zsh` Completions

Available in [`zsh-users/zsh-completions`](https://github.com/zsh-users/zsh-completions/blob/master/src/_shallow-backup). Follow the [installation instructions here](https://github.com/zsh-users/zsh-completions/tree/master#using-zsh-frameworks).

### Want to Contribute?

---

Check out `CONTRIBUTING.md` and the `docs` directory.
