"""Text that is shown to the user. Text with {placeholders} is used with .format()."""

from colorama import Fore, Style


class Messages:
    # Command line
    UPDATING_BACKUP_PATH = "\nUpdating shallow-backup path to:"
    CONFIRM_ERASE_BACKUP_DIR = "Erase backup directory: {path}?"
    NOT_DELETING_BACKUP_DIR = (
        "Exiting to prevent accidental deletion of backup directory."
    )

    # Files and conditions
    COMMAND_FAILED = "An error occurred while running: $"
    CONDITION_DETECTED = "\n{action} condition detected for {path}."
    CONDITION_FALSE = "SKIPPING {action} b/c this is false: $ {condition}"
    CONDITION_TRUE = "NOT skipping {action} b/c this is true: $ {condition}"
    PATH_IS_A_FILE = "New path is a file:"
    ENTER_A_DIRECTORY = "Please enter a directory.\n"
    DIRECTORY_EXISTS = "Directory already exists:"
    CONFIRM_ERASE_DIR = "Erase directory and make new back up?"
    NOT_DELETING_DATA = "Exiting to prevent accidental deletion of data."
    CREATED_DIRECTORY = "Created directory:"
    NO_BACKUP_FOUND = "No {backup_type} backup found."
    DELETING_BACKUP_DIR = "Deleting backup directory:"
    DRY_RUN_DESTROY_BACKUP = "Dry run: Would have deleted backup directory:"
    DELETE_ERROR = "Error: {path} - {error}"
    NOT_ON_THIS_COMPUTER = "Not on this computer, skipped:"
    COPY_ERROR = "Error copying:"
    COPY_ERROR_REASON = " -> {error}"

    # Config
    INVALID_CONFIG_SYNTAX = "ERROR: Invalid syntax in {path}"
    CANNOT_ADD_CONFIG_KEY = "Couldn't add {key} to the config"
    CREATING_CONFIG = "Creating config file at:"
    INSECURE_CONFIG_PERMISSIONS = (
        "WARNING: {path} is writable by group/others and vulnerable to attack. To "
        "resolve, run: \n"
        "\t$ chmod 644 {path}"
    )
    DELETING_CONFIG = "Deleting config file."
    DRY_RUN_CONFIG = "Dry run: Not changing the config file:"
    DRY_RUN_DELETE_CONFIG = "Dry run: Would have deleted config file:"
    NO_CONFIG_FOUND = "ERROR: No config file found."
    INVALID_FILE_PATH = "Invalid file path:"
    ADDED_PATH = "Added:"

    # Config upgrades
    CONFIG_INCOMPATIBLE = (
        "ERROR: Config version detected as incompatible with current "
        "shallow-backup version ({version})."
    )
    CONFIG_FIXES = "There are two possible fixes."
    CONFIG_FIX_RECREATE = (
        "1. Backup your config file to another location and remove the original config."
    )
    CONFIG_FIX_RECREATE_NEXT_RUN = (
        "\tshallow-backup will recreate a compatible config on the next run."
    )
    CONFIG_FIX_RECREATE_PATHS = (
        "\tYou can then add in your custom backup paths manually."
    )
    CONFIG_FIX_UPGRADE = "2. Manually upgrade the config."
    CONFIG_DOWNGRADE = (
        "Please downgrade to a version of shallow-backup before v5.0.0a if you do "
        "not want to upgrade your config."
    )

    # Prompts
    MODE_DOTFILES = "Managing just your dotfiles, in:"
    MODE_ALL = "Managing a full backup, in:"
    ENTER_BACKUP_PATH = "Move it to (leave empty to cancel):"
    NO_BACKUP_TO_MOVE = "ERROR: There is no backup in {path}"
    NOT_MOVING_HOME = (
        "ERROR: Not moving {path}, because your home directory or the config is in it."
    )
    MOVE_NEEDS_EMPTY_DIRECTORY = "There are already files in:"
    CANNOT_MOVE_INTO_ITSELF = "The backup can't be moved into itself:"
    CONFIRM_MOVE_BACKUP = "Move everything in {source} to {dest}?"
    MOVE_FAILED = "ERROR: Couldn't move the backup: {error}\nThe config wasn't changed."
    MOVED_BACKUP = "Moved the backup to:"
    CONFLICTING_FLAGS = "{flags} can't be used together."
    PUBLIC_REMOTE_WARNING = (
        "WARNING: If you back up to a public remote, make sure no sensitive files "
        "are included by modifying the .gitignore."
    )
    CONFIRM_SET_REMOTE = "Would you like to set a remote URL for this git repo?"
    ENTER_URL = "Enter URL:"
    CHOOSE_SECTION_TO_ADD_TO = "Which section would you like to add this to?"
    ENTER_PATH_TO_ADD = "Enter a path to add to {section}:"
    PATH_DOES_NOT_EXIST = "ERR: {path} doesn't exist."
    NOT_A_DOTFILE = "ERR: Not a dotfile."
    ENTER_CONFIG_NAME = "Enter a name for this config:"
    ADDING_CONFIG = "Adding {path} to config backup."
    CHOOSE_SECTION_TO_REMOVE_FROM = (
        "Which section would you like to remove a path from?"
    )
    CHOOSE_PATH_TO_REMOVE = "Select a path to remove."
    REMOVING_PATH = "Removing {path} from backup..."
    CHOOSE_ACTION = "What would you like to do?"
    CHOOSE_WHAT_TO_MANAGE = "What should shallow-backup manage?"
    ENTER_DOTFILES_REPO_PATH = (
        "Enter a new directory, or the path of your dotfiles repo (default: "
        "{default_path}):"
    )
    ENTER_EXISTING_REPO = (
        "Enter the URL of your dotfiles repo, or its path if it's on this computer:"
    )
    ENTER_CLONE_PATH = "Enter a directory to clone it to (default: {default_path}):"

    # Dotfiles-only mode
    ONLY_MANAGING_DOTFILES = "shallow-backup now only manages:"
    MOVED_CONFIG_PATHS = "Moved dotfiles_path and backup_path to the top of:"
    BACKUP_PATH_IGNORED = (
        "The config has both dotfiles_path and backup_path, so only the dotfiles in "
        "{dotfiles_path} are managed. backup_path ({backup_path}) is ignored.\n"
        "To choose, run shallow-backup without any flags, or use --manage."
    )
    CHOOSE_LOCATION = "Which of your two backup locations should be used?"
    # In the menu, so keep them short
    DESCRIBE_BACK_UP_ALL = "computer -> repo   Save everything"
    DESCRIBE_REINSTALL_ALL = "repo -> computer   Install everything"
    DESCRIBE_BACK_UP = "computer -> repo   Save this computer's files"
    DESCRIBE_SYNC = "computer <-> repo  Merge changes from both"
    DESCRIBE_REINSTALL = "repo -> computer   Replace this computer's files"
    CHOICE_IS_SHARED = (
        "If your computers share this config, the choice applies to all of them.\n"
        'To change it later, pick "Change what to manage" in the menu.'
    )
    NOW_MANAGING_ALL = "shallow-backup now manages a full backup in:"
    SYNC_AFTER_SWITCH = (
        "{path} is another clone of your dotfiles, and may be out of date. Run "
        "shallow-backup --sync-dots before the next backup."
    )
    INVALID_MANAGE = (
        'ERROR: manage is {value} in the config, but it has to be "dotfiles_only" or '
        '"all". Change it with --edit.'
    )
    MANAGE_WITHOUT_DOTFILES_PATH = (
        "ERROR: Can't manage only the dotfiles, because dotfiles_path is missing in the "
        "config. Set it with --dots-repo."
    )
    ONLY_DOTFILES_SUPPORTED = (
        "ERROR: shallow-backup only manages the dotfiles in {path}\n"
        "To back up anything else, switch to a full backup with --manage all."
    )
    NOT_DELETING_DOTFILES_REPO = (
        "ERROR: Not deleting your dotfiles repo. Delete it yourself if you're sure: "
        "{path}"
    )
    DRY_RUN_CLONE = "Dry run: Would have cloned {url} to {path}"
    DRY_RUN_CREATE = "Dry run: Would have created {path}"
    CLONING = "Cloning to:"
    CLONE_FAILED = "ERROR: Couldn't clone {url}\n{error}"
    USING_REPO_CONFIG = "Using the config from:"
    DRY_RUN_REPO_CONFIG = "Dry run: Would have used the config from:"
    ALREADY_SET_UP = (
        "ERROR: This computer already uses the dotfiles repo in {path}\n"
        "Use --sync-dots to merge dotfiles, or --dots-repo to change the repo."
    )
    REPO_CONFIG_NOT_SUPPORTED = (
        "ERROR: The config in your dotfiles repo is from before v5.0, or incomplete: {path}\n"
        "Update it first. The config on this computer wasn't changed."
    )
    CLONE_NOT_UP_TO_DATE = (
        "WARNING: This clone is behind its remote, or has changes that aren't committed: "
        "{path}\nIts files are used as they are. To get the latest ones, pull and run "
        "this again."
    )
    DOTFILES_ONLY_HERE = (
        "This computer also backs up these, which aren't in the repo's config:"
    )
    NOT_IN_REPO_YET = "These are only on this computer so far:"
    CONFIRM_SYNC = "Add them to the repo now?"
    SYNC_LATER = "Run --sync-dots to add them to the repo."
    CHOOSE_CONFIG = "What should this computer back up?"
    CONFIG_NOT_CHANGED = "The config on this computer wasn't changed."
    SAVED_OLD_CONFIG = "Saved the old config to:"
    NOT_A_GIT_REPO = "ERROR: {path} isn't a git repo."
    NOT_A_CLONE = (
        "ERROR: {path} already exists, and isn't a clone of {url}\n"
        "Choose another directory with --dots-repo."
    )
    NO_CONFIG_IN_REPO = (
        "There's no shallow-backup config in this repo, so only the dotfiles in "
        "this computer's config will be installed."
    )
    FILES_DIFFERENT_FROM_REPO = "These files are different from the ones in the repo:"
    CONFIRM_REPLACE_FILES = "Replace them with the repo's?"
    NOTHING_INSTALLED = (
        "Nothing was installed. Run --sync-dots to merge them with the repo, or "
        "--reinstall-dots to replace them."
    )
    FOLDER_CONTAINS_REPO = (
        "ERROR: {entry} is backed up, but contains the dotfiles repo: {path}\n"
        "Move the repo, or back up specific paths instead."
    )
    DOTFILES_REPO_MISSING = (
        "ERROR: The dotfiles repo doesn't exist: {path}\n"
        "Move or clone it there, or choose another directory with --dots-repo."
    )

    # Shared output
    VERSION_INFO = "v{version} by {author} (@{github})"
    BACKING_UP_PACKAGES = (
        f"{Fore.BLUE}Backing up {Style.BRIGHT}{Fore.YELLOW}{{manager}}{Fore.BLUE}{Style.NORMAL}"
        f" packages list...{Style.RESET_ALL}"
    )
    REINSTALLING_PACKAGES = (
        f"{Fore.BLUE}Reinstalling {Style.BRIGHT}{Fore.YELLOW}{{manager}}{Fore.BLUE}{Style.NORMAL}"
        f"...{Style.RESET_ALL}"
    )
    OPEN_AN_ISSUE = (
        "Please open a new issue at "
        "https://github.com/alichtman/shallow-backup/issues/new"
    )

    # Git
    SETTING_REMOTE = "Setting remote URL to:"
    UPDATING_REMOTE = "Updating existing remote URL..."
    UPDATING_GITIGNORE = "Updating .gitignore file at {path} with config from {key}"
    INITIALIZING_GIT_REPO = "Initializing new git repo..."
    GIT_INIT_FAILED = (
        "ERROR: We ran into some trouble creating the git repo. Double check that "
        "you have write permissions."
    )
    DETECTED_GIT_REPO = "Detected git repo."
    CHECKING_FOR_NESTED_REPO = "Checking for separate git repo in dotfiles directory..."
    NESTED_REPO_DIRTY = "Detected a nested dotfiles repo that is dirty!!"
    COMMIT_NESTED_REPO_FIRST = (
        "Do you want to create and push a commit in this repo first, before "
        "dealing with the parent?"
    )
    CONFIRM_COMMIT_NESTED_REPO = (
        "If you do not, the parent repo will not be able to commit the dotfile "
        "changes (due to a dirty submodule)"
    )
    ENTERING_NESTED_REPO = "Okay, switching into dotfiles subrepo..."
    LEAVING_NESTED_REPO = "Switching back to parent shallow-backup repo..."
    NESTED_REPO_CLEAN = "Detected a nested dotfiles repo that is clean."
    NO_NESTED_REPO = "No nested dotfiles repo detected."
    STAGING_FILES = "Staging all files for commit..."
    GIT_STATUS = "Git status of {repo}"
    TRUFFLEHOG_NOT_INSTALLED = (
        "trufflehog (https://github.com/trufflesecurity/trufflehog) is not "
        "installed. Please install it to continue."
    )
    PRE_COMMIT_NOT_INSTALLED = (
        "pre-commit (https://pre-commit.com/) is not installed. Please install it "
        "to continue."
    )
    ADDING_PRE_COMMIT_CONFIG = "Adding pre-commit config file..."
    PRE_COMMIT_CONFIG_WHITESPACE_CHANGE = (
        "Your pre-commit config file is not up to date, but the only difference is "
        "whitespace. Updating automatically."
    )
    PRE_COMMIT_CONFIG_OUTDATED = (
        "Your pre-commit config file is not up to date. Here is the diff:"
    )
    CONFIRM_PRE_COMMIT_UPDATE = "Apply update?"
    UPDATING_PRE_COMMIT_CONFIG = "Updating pre-commit config file..."
    CONFIRM_COMMIT = "Make a commit (with a trufflehog pre-commit hook)? Ctrl-C to exit"
    DRY_RUN_COMMIT = "Dry run: Would have offered to commit any changes."
    DRY_RUN_NEW_REPO = "Dry run: Would have set up a new backup repo in:"
    DRY_RUN_SET_REMOTE = "Dry run: Would have set remote URL to:"
    COMMITTING = "Making new commit..."
    COMMIT_FAILED = (
        "Failed to make a commit. The two most likely reasons for this are:\n"
        "\t1. No commit message was provided.\n"
        "\t2. trufflehog found something that looks like a secret. If it isn't one, add "
        "a trufflehog:ignore comment to its line.\n"
        "Please resolve ths issue and try again."
    )
    COMMIT_SUCCEEDED = "Successful commit."
    CONFIRM_PUSH_BACKUP = (
        "Push commit to remote? Did you check for secrets carefully? trufflehog is "
        "not perfect..."
    )
    PUSHING = "Pushing to remote:"
    PUSH_FAILED_REMOTE_AHEAD = (
        "git push failed! The remote has commits that your local branch doesn't "
        "have yet.\n"
        "Run 'git pull' in your backup repo to integrate the remote changes, then "
        "try again."
    )
    PUSH_FAILED = "git push failed!"
    EXCEPTION = "Exception:\n"
    NOTHING_TO_COMMIT = "No changes to commit..."

    # Automatic backups
    AUTO_BACKUPS_INVALID = (
        'ERROR: auto-backups in the config has to look like {"schedule": "0 9 * * *"}'
    )
    AUTO_BACKUPS_UNKNOWN = (
        "ERROR: auto-backups in the config has unknown settings: {unknown}\n"
        "It can have: {known}"
    )
    AUTO_BACKUPS_INVALID_INTERVAL = (
        "ERROR: The schedule of automatic backups isn't valid crontab syntax, or never runs: "
        "{interval}"
    )
    AUTO_BACKUPS_INVALID_PUSH = (
        "ERROR: auto-push-to-remote in the config has to be true or false, not: {value}"
    )
    AUTO_BACKUPS_NOT_CONFIGURED = (
        "ERROR: Not backing up, because auto-backups isn't in the config.\n"
        "If they were turned off for all of your computers, run --auto-backup-off to stop "
        "them here too."
    )
    AUTO_BACKUP_STARTED = "\nAutomatic backup started at {time}"
    AUTO_BACKUP_FAILED = "The automatic backup failed. See {path}"
    AUTO_BACKUP_TOO_SLOW = (
        "ERROR: The backup was stopped, because it took over 15 minutes."
    )
    AUTO_BACKUP_FAILED_TITLE = "Automatic backup failed"
    AUTO_BACKUP_FAILED_DETAILS = "{reason}\nDetails: shallow-backup --show-logs"
    AUTO_BACKUP_FAILED_UNKNOWN = "Unknown error"
    AUTO_BACKUP_NO_REPO = (
        "ERROR: There's no backup in {path} yet. Make the first one yourself, so that "
        "you can check what's in it."
    )
    AUTO_BACKUP_NEWER_IN_REPO = (
        "ERROR: Not backing up, because that would revert newer versions in the repo: "
        "{files}\nRun --sync-dots to merge them."
    )
    AUTO_COMMIT_FAILED = (
        "ERROR: Couldn't commit the backup. git's output has the reason. It's usually "
        "that the commit couldn't be signed, or that trufflehog found something that "
        "looks like a secret. If it isn't one, add a trufflehog:ignore comment to its line."
    )
    AUTO_COMMIT_MESSAGE = "shallow-backup: automated backup"
    AI_TITLE_UNKNOWN_TOOL = (
        "Unknown ai_tool in the config: {ai_tool!r}. Keeping the title."
    )
    AI_TITLE_POSSIBLE_SECRET = (
        "Not asking the AI tool for a title, because there may be a secret in the changes, "
        "or they couldn't be scanned."
    )
    AI_TITLE_FAILED = "{tool} didn't write a title ({reason}). Keeping the default one."
    AI_TITLE_NOT_SAVED = "Couldn't change the title. The backup is still committed."
    AI_TITLE_SAVED = "Title: {title}"
    AUTO_PUSH_NO_REMOTE = "ERROR: Can't push the backup, because it has no remote."
    KEEPING_PRE_COMMIT_CONFIG = "Keeping your changes to it."
    # Schedule
    REBOOT_NOT_SUPPORTED = (
        "ERROR: @reboot isn't supported, because the schedule only runs while you're "
        "logged in. Use a schedule like @hourly instead."
    )
    AMBIGUOUS_DAYS = (
        "ERROR: Versions of cron don't agree on what this schedule means, because it has a "
        "* in the day or the weekday, and both are set: {interval}\nUse a list or a range "
        "instead, like 1-31/2 instead of */2."
    )
    TOO_MANY_ENTRIES = (
        "ERROR: launchd needs {count} entries for this schedule, and the limit is {limit}: "
        "{interval}\nUse a simpler one, like */10 instead of */5."
    )
    SCHEDULER_NOT_SUPPORTED = (
        "ERROR: Scheduling needs launchd or systemd, and this computer has neither. You can "
        "still schedule shallow-backup --auto-backup yourself."
    )
    SYSTEMD_NOT_WORKING = (
        "ERROR: systemd is installed, but it doesn't work for your user. That's common in "
        "containers, and after switching users with su or sudo. Log in directly, or "
        "schedule shallow-backup --auto-backup yourself.\n{error}"
    )
    SYSTEMD_TOO_OLD = (
        "ERROR: Scheduling needs systemd {needed} or newer, and this computer has "
        "{installed}. You can still schedule shallow-backup --auto-backup yourself."
    )
    LINGER_NOTE = (
        "They only run while you're logged in, unless you run: loginctl enable-linger"
    )
    SCHEDULER_FAILED = (
        "ERROR: {scheduler} couldn't change or run the schedule.\n{error}"
    )
    SCHEDULE_LOST = (
        "The old schedule couldn't be put back, so automatic backups are off on this "
        "computer. To try again, run --auto-backup-on."
    )
    SCHEDULED = "Automatic backups are on"
    SCHEDULE_LABEL = "Schedule:"
    NEXT_RUN_LABEL = "Next:"
    LOGS_LABEL = "Logs:"
    UNSCHEDULED = (
        "Automatic backups are off on this computer. The config wasn't changed."
    )
    SCHEDULE_UP_TO_DATE = "Automatic backups are already on"
    NOT_SCHEDULED = "Automatic backups aren't scheduled on this computer."
    NO_SCHEDULE = (
        "ERROR: There's no schedule in {path}. Choose Automatic backups in the menu, or add "
        'this to it:\n"auto-backups": {{"schedule": "0 9 * * *"}}\n'
        "To turn them off on this computer, use --auto-backup-off."
    )
    DRY_RUN_SCHEDULE = (
        "Dry run: Would have scheduled automatic backups on this computer:"
    )
    DRY_RUN_UNSCHEDULE = "Dry run: Would have removed the schedule on this computer."
    DRY_RUN_RUN_NOW = "Dry run: Would have run the scheduled backup."
    RUNNING_NOW = (
        "Running the scheduled backup with {scheduler}. If you press Ctrl-C, it continues "
        "in the background."
    )
    RUN_WORKED = "The scheduled backup works."
    RUN_DID_NOT_START = (
        "ERROR: The scheduled backup didn't start, or was stopped. Run --auto-backup-on if "
        "you moved shallow-backup. The log may have the reason: {path}"
    )
    NO_LOG = "There's no log yet. It will be in:"
    LAST_RUN_WORKED = "The last automatic backup worked. It ended at {time}."
    LAST_RUN_FAILED = "The last automatic backup failed. It ended at {time}."
    STATE_NOT_SAVED = "Couldn't write to shallow-backup's state directory: {error}"
    WAITING_FOR_OTHER_RUN = (
        "Another shallow-backup is running. Waiting until it's done..."
    )
    OTHER_RUN_TOO_SLOW = (
        "ERROR: Not backing up, because another shallow-backup is still running. It may be "
        "waiting for an answer."
    )
    WAITING_FOR_REMOTE = "Can't reach the remote. Trying again for a while..."
    STATE_OFF = "off"
    STATE_NOT_INSTALLED = "not installed on this computer"
    STATE_NOT_INSTALLED_ERROR = (
        "ERROR: Automatic backups aren't installed on this computer. Run --auto-backup-on "
        "first."
    )
    STATE_NOT_SUPPORTED = "not supported on this computer"
    STATE_ERROR = "unknown, because of an error. Select it to see why"
    STATE_NOT_IN_CONFIG = "{schedule}, but not in the config"
    STATE_CONFIG_CHANGED = "{schedule}, but different in the config"
    DESCRIBE_AUTO_BACKUPS = "now: {state}"

    # Automatic backups menu
    AUTO_BACKUPS_EXPLANATION = (
        "The settings are in the config, which your computers can share. The schedule is "
        "installed on each computer."
    )
    CHOOSE_HOW_OFTEN = "How often should it back up?"
    ENTER_TIME = "At what time? Use 24 hours, like 21:30. Press Enter for {default}."
    INVALID_TIME = "ERROR: That isn't a time like 9:00 or 21:30."
    ENTER_INTERVAL = "Enter a schedule in crontab syntax. See https://crontab.guru."
    ENTER_INTERVAL_DEFAULT = "Press Enter for {default}."
    PUSH_WARNING = (
        "Automatic backups are committed without asking. If they're also pushed, nobody "
        "checks for secrets that trufflehog doesn't find. They would be pushed to:"
    )
    CONFIRM_AUTO_PUSH = "Push automatic backups?"
    PUSH_NEEDS_REMOTE = "The backup won't be pushed, because it has no remote."
    SUMMARY = (
        "\nSchedule:       {schedule}\nPush:           {push}\nConfig:         {config}\n"
        "This computer:  {computer}"
    )
    SUMMARY_CONFIG_UNCHANGED = "no changes"
    SUMMARY_CONFIG_CHANGED = (
        "changes auto-backups in {path}, for all computers that use it"
    )
    SUMMARY_COMPUTER = "installs the schedule with {scheduler}"
    CONFIRM_SCHEDULE = "Turn on automatic backups like this?"
    CONFIRM_TURN_OFF_EVERYWHERE = (
        "Remove auto-backups from the config, and the schedule on this computer?"
    )
    TURNED_OFF_EVERYWHERE = (
        "Removed auto-backups from the config. Once your other computers have this config, "
        "their backups fail until you run --auto-backup-off there."
    )
    NOTHING_CHANGED = "Nothing was changed."
    CONFIG_RESTORED = "The config was put back as it was."
    NEEDS_FIRST_BACKUP = (
        "Automatic backups need a first backup, which you make yourself so that you can "
        "check what's in it. There isn't one yet."
    )
    CONFIRM_FIRST_BACKUP = "Make the first backup now?"
    NO_FIRST_BACKUP = (
        "ERROR: There's still no backup with a commit, so automatic backups stay off."
    )

    # Backup
    DOTFILES_HEADER = "DOTFILES"
    DOTFILES_LIST = "Dotfiles:"
    DOTFOLDERS_LIST = "\nDotfolders:"
    BACKING_UP_DOTFOLDERS = "Backing up dotfolders..."
    BACKING_UP_DOTFILES = "Backing up dotfiles..."
    BACKUP_INCOMPLETE = (
        "\nERROR: This backup is incomplete. These couldn't be copied ({count}):"
    )
    KEPT_OLD_COPY = " (kept the copy from an earlier backup)"
    REPLACES_GIT_DIR = "it would replace the .git directory of the backup"
    BACKUP_INCOMPLETE_FIX = (
        "Fix these, or remove them from your config with "
        "$ shallow-backup --edit, then back up again."
    )
    CONFIGS_HEADER = "CONFIGS"
    BACKING_UP_CONFIGS = "Backing up configs..."
    PACKAGES_HEADER = "PACKAGES"
    BREW_NOT_FOUND = "brew package manager not found."
    FONTS_HEADER = "FONTS"
    BACKING_UP_FONTS = "Copying '.otf' and '.ttf' fonts..."
    NO_FONTS_DIR = "Skipping fonts backup. No fonts directory found."

    # Reinstall
    REINSTALLING_DOTFILES_HEADER = "REINSTALLING DOTFILES"
    PARENT_IS_A_FILE = (
        f"{Fore.RED}{Style.BRIGHT}ERROR: {Style.NORMAL}{{parent_dir}}{Style.BRIGHT} "
        f"is a file, however, this reinstallation process attempts to create {Style.NORMAL}"
        f"{{dest}}{Style.BRIGHT}, which would use that path as a directory. You "
        f"will have to manually remediate this issue (likely by renaming or moving {Style.NORMAL}"
        f"{{dest_parent}}{Style.BRIGHT}){Style.NORMAL}{Style.RESET_ALL}"
    )
    DEST_IS_A_DIRECTORY = (
        f"{Fore.RED}{Style.BRIGHT}ERROR: {Style.NORMAL}{{dest}}{Style.BRIGHT} is a "
        "directory, but it's a file in the backup, so it wasn't reinstalled. Rename or "
        f"move the directory, then reinstall again.{Style.RESET_ALL}"
    )
    REINSTALL_ERROR = "ERROR: {error}"
    MANUAL_RESOLUTION_NEEDED = "\nSome errors which require manual resolution detected."
    PERMISSION_ERRORS = (
        "\n{count} permission errors detected. Most of the time, this is not a "
        "problem.\n"
        "Git repos will have some read-only files, and will prevent you from "
        "writing to them without using sudo.\n"
        "Additionally, some package managers (like zcomet, etc) make their install "
        "files read-only.\n"
        "You should update these files using the respective tools that created "
        "them.\n"
        "The following paths were problematic:"
    )
    DOTFILES_REINSTALLED_HEADER = "DOTFILE REINSTALLATION COMPLETED"
    REINSTALLING_FONTS_HEADER = "REINSTALLING FONTS"
    FONTS_REINSTALLED_HEADER = "FONT REINSTALLATION COMPLETED"
    REINSTALLING_CONFIGS_HEADER = "REINSTALLING CONFIG FILES"
    CONFIGS_REINSTALLED_HEADER = "CONFIG REINSTALLATION COMPLETED"
    PACKAGES_NOT_REINSTALLED = "\nSome packages may not have been reinstalled:"
    EARLIER_LINES_HIDDEN = "    ... ({count} earlier lines hidden)"
    REINSTALLING_PACKAGES_HEADER = "REINSTALLING PACKAGES"
    PACKAGE_MANAGERS_FOUND = "Package Manager Backups Found:"
    COMMAND_NOT_FOUND = "Command not found. Is it installed?"
    MACPORTS_NOT_SUPPORTED = "WARNING: Macports reinstallation is not supported."
    SNAPS_ONLY_ON_LINUX = "Skipping snaps, because they only work on Linux."
    PACKAGES_REINSTALLED_HEADER = "PACKAGE REINSTALLATION COMPLETED"

    # Sync
    SYNC_NOT_A_GIT_REPO = "{path} isn't in a git repo. Run --backup-dots first."
    SYNC_NO_COMMITS = "{repo} has no commits yet. Run --backup-dots first."
    SYNC_GIT_FAILED = "git {command} failed: {error}"
    SYNC_FILE_AND_DIRECTORY = (
        "{path} is a file on one side and a directory on the other. Rename one of "
        "them, then sync again."
    )
    SYNC_SKIPPED_NEWLINE = "newline in the file name"
    SYNC_SKIPPED_NO_PERMISSION = "no permission to read it"
    SYNC_SKIPPED_GIT_REPO = "it's a separate git repo"
    SYNC_SKIPPED_BROKEN_SYMLINK = "broken symlink"
    SYNC_SKIPPED = "Skipped {path}: {reason}"
    SYNC_NOT_CHECKED = (
        "Not checked, so left alone: {path}. The repo's config has a new command "
        "for it: {command}"
    )
    SYNC_GITIGNORE_RULES_LOST = (
        "These .gitignore rules aren't in dotfiles-gitignore in your "
        "shallow-backup config, so other commands will remove them: "
    )
    SYNC_NOT_RECORDED = "Couldn't record the synced dotfiles: {error}"
    SYNC_FROM_REPO = "From the repo (will change on this machine):"
    SYNC_FROM_MACHINE = "From this machine (will change in the repo):"
    SYNC_MERGED = "Changed on both sides, merged cleanly:"
    SYNC_NEW = "New on this machine (you'll be asked which to add):"
    SYNC_CONFLICTS = "Conflicts:"
    SYNC_WARNINGS = "Warnings:"
    SYNC_GUESSED_LAST_SYNC = (
        "\nThere's no record of the last sync for {count} files, so I guessed it "
        "from\n"
        "the repo's history. Check the changes carefully."
    )
    SYNC_NEW_COMMAND = (
        "\nThe repo's config has a new command that decides whether to sync {entry}:"
    )
    SYNC_NEW_COMMAND_DETAILS = (
        "If you don't run it, this sync leaves the file alone. After you install "
        "the new\n"
        "config, shallow-backup runs it without asking."
    )
    SYNC_CONFIRM_RUN_COMMAND = "Run it?"
    SYNC_CANCELLED = "Cancelled. Nothing was changed."
    SYNC_CHOOSE_NEW_FILES = (
        "Which new files should be added to the repo? (space to select)"
    )
    SYNC_USE_REPO_LINES = "Merge, and use the repo's lines where they conflict"
    SYNC_USE_MACHINE_LINES = "Merge, and use this machine's lines where they conflict"
    SYNC_USE_REPO_VERSION = "Use the repo's version of the whole file{note}"
    SYNC_USE_MACHINE_VERSION = "Use this machine's version of the whole file{note}"
    SYNC_EDIT_CONFLICTS = "Edit the conflicts in $EDITOR"
    SYNC_CONFLICT_IN = "Conflict in {path}"
    SYNC_STILL_HAS_CONFLICTS = "{path} still has conflicts."
    AI_INTRODUCTION = (
        f"\n{Fore.BLUE}{Style.BRIGHT}AI can help with syncing{Style.RESET_ALL}\n  "
        "It resolves conflicts, checks files that changed on both sides, and "
        "explains what it\n"
        "  did and why. It gets copies of those files, which are sent to the "
        "tool's provider.\n"
        "  Files that may contain secrets are left out.\n"
        "  You approve everything before it's committed or installed.\n"
        "  It also writes the commit titles of automatic backups, if you use those. It gets "
        "the\n"
        "  changes, without files that may contain secrets, and nobody is asked first.\n"
        f'\n  Your choice is saved as "{{config_key}}" in the shallow-backup '
        "config, for all of your\n"
        "  machines.\n"
    )
    AI_TOOL_NOT_INSTALLED = "{tool} (not installed)"
    AI_NO_TOOL = "None, don't use AI"
    AI_CHOOSE_TOOL = "Which tool do you want to use?"
    AI_TOOL_CHANGED = "AI tool: {tool}"
    DESCRIBE_AI_TOOL = "now: {tool}"
    AI_TOOL_NOT_CHOSEN = "not chosen"
    AI_TOOL_NONE = "none"
    AI_WHY_CONFLICT = "conflict: both sides changed the same lines"
    AI_WHY_MERGED = "changed on both sides, merged cleanly"
    AI_WHY_GUESSED = (
        "would replace the repo's version, based on a guess of the last sync"
    )
    AI_LEFT_OUT_PRIVATE = "may be private"
    AI_LEFT_OUT_DELETED = "one side deleted it"
    AI_LEFT_OUT_BINARY = "binary file"
    AI_CONTINUING_NOT_INSTALLED = (
        "\n{tool} isn't installed here. Continuing without AI."
    )
    AI_SCAN_FAILED = (
        "\nCouldn't check the files for secrets with trufflehog. Continuing without AI."
    )
    AI_COMMIT_MESSAGES_NOT_SENT = (
        "\nThe commit messages may contain a secret, so they're not sent to {tool}."
    )
    AI_LEFT_OUT_BY_SCAN = "may contain a secret"
    AI_CAN_REVIEW = "\n{tool} can review {count} of {total} changes:"
    AI_NOT_SENT = "\nNot sent to it, so check these yourself:"
    AI_CONFIRM_START = "Start {tool}?"
    AI_REVIEW_HEADER = "{tool}'S REVIEW"
    AI_REVIEW_FAILED = "\nThe AI review failed: {error}. Continuing without AI."
    AI_MADE_NO_CHANGES = "made no changes"
    AI_DID_NOT_WORK = "didn't work"
    AI_CONTINUING_WITHOUT = "\n{tool} {problem}. Continuing without it."
    AI_STEP_RESOLVE = "Resolve the conflicts in {files}"
    AI_MERGED_FILES = "merged files"
    AI_STEP_CHECK = "Check that nothing was lost or contradicts itself in {files}"
    AI_STEP_EXPLAIN = "Explain what it kept from each side, and why"
    AI_STEPS = "\n{tool} will be asked to:"
    AI_WORKS_ON_COPIES = (
        "\nIt works on copies, so nothing changes until you approve it. {tool} "
        "opens\n"
        "here, and you can talk to it. Exit it to continue the sync."
    )
    AI_UNREVIEWED_FROM_REPO = (
        "only changed in the repo: this machine gets the repo's version"
    )
    AI_UNREVIEWED_FROM_MACHINE = (
        "only changed on this machine: the repo gets this version"
    )
    AI_UNREVIEWED_NEW = (
        "new on this machine: you'll choose whether to add it to the repo"
    )
    AI_NO_REVIEW_NEEDED = "\nNo review needed for the other {count}:"
    AI_DECISIONS = "\nWhat {tool} did, and why:"
    AI_RESOLVED_CONFLICT = "resolved the conflict"
    AI_STILL_HAS_CONFLICTS = "still has conflicts"
    AI_NO_CHANGES = "no changes"
    AI_NO_EXPLANATION = "No explanation given. Check the diff."
    SYNC_FETCHING = "Fetching the latest changes..."
    SYNC_FETCH_FAILED = "Couldn't fetch. Syncing with the local copy of the repo."
    SYNC_UNRELATED_REMOTE = "{repo} and its remote have no commits in common."
    SYNC_DRY_RUN_CONFLICTS = (
        "The commits of the remote and this computer conflict. You'd be asked about: "
        "{files}"
    )
    SYNC_CONFIRM_MERGE = (
        "The remote has {count} new commits, and this computer has {ahead}. Merge them?"
    )
    SYNC_CONFIRM_PULL = "The remote has {count} new commits. Pull them first?"
    SYNC_PULL_FIRST = "Pull the new commits before syncing."
    SYNC_CHANGED_DURING_SYNC = "{path}: changed during the sync, or not readable"
    SYNC_NO_PERMISSION = "{path}: no permission. Run: {command}"
    SYNC_DELETED_IN_REPO = (
        "\nThe repo deleted these files, but they're on this machine:"
    )
    SYNC_CONFIRM_DELETE = "Delete them from this machine too?"
    SYNC_SHOW_REPO_CHANGES = "Show the changes to the repo"
    SYNC_SHOW_MACHINE_CHANGES = "Show the changes to this machine"
    SYNC_APPLY = "Commit and install"
    SYNC_QUIT = "Quit without changing anything"
    AI_DISCARD_CHANGES = "Discard the AI's changes"
    SYNC_CHOOSE_ACTION = "What do you want to do?"
    SYNC_HEADER = "SYNCING DOTFILES"
    SYNC_NEEDS_TERMINAL = "--sync-dots asks questions, so it needs a terminal."
    SYNC_UNCOMMITTED_CHANGES = "{repo} has uncommitted changes. Commit or stash them."
    SYNC_DRY_RUN = "Dry run: only fetching from the remote, and not changing anything."
    AI_UNKNOWN_TOOL = (
        "\nUnknown {config_key} in the config: {ai_tool!r}. Use {tools} or false. "
        "Continuing without AI."
    )
    SYNC_NOTHING_CHANGED = "Nothing was changed."
    SYNC_COMMIT_FAILED = (
        "The commit failed, so nothing was changed. Your merged files are saved: "
        "git -C {repo} show {ref}"
    )
    SYNC_ALREADY_IN_SYNC = "\nThis machine and the repo are already in sync."
    SYNC_FILES_NOT_UPDATED = "\nThese files weren't updated:"
    SYNC_CONFIRM_PUSH = "Push commit to remote?"
    SYNC_PUSHED = "Pushed."
    SYNC_HOW_TO_UNDO = (
        "\nTo see a file as it was on this machine before this sync:\n"
        "  git -C {repo} show {ref}:<file>"
    )
