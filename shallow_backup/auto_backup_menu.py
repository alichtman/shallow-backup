"""
The "Automatic backups" menu. The settings are in the config, which computers can share, and
the schedule is installed on each computer. Every choice says which of them it changes.
"""

import os
import re
from collections.abc import Callable
from pathlib import Path

import git
import inquirer
from colorama import Fore, Style

from .auto_backup import (
    Settings,
    exit_code_of,
    get_settings,
    make_job,
    run_scheduled_backup,
    schedule,
    show_log,
    unschedule,
)
from .config import ConfigKeys, get_config, get_config_path, write_config
from .git_wrapper import DotfilesRepo, SyncError
from .messages import Messages
from .printing import (
    print_blue_bold,
    print_green_bold,
    print_red_bold,
    print_yellow_bold,
    prompt_yes_no,
)
from .prompts import ask
from .schedule import AutoBackupError, Scheduler, get_scheduler, parse_interval
from .state import locked

HOURLY = "0 * * * *"
DEFAULT_TIME = "9:00"
CANCEL = " Cancel"


class Cancelled(Exception):
    """The user doesn't want to go on. Nothing has been changed."""


def choose(message: str, choices: list[str], default: str | None = None) -> str:
    """Show a menu that also has "Cancel"."""
    answer = ask(
        [
            inquirer.List(
                "choice",
                message=Fore.GREEN + Style.BRIGHT + message + Fore.BLUE,
                choices=[*choices, CANCEL],
                default=default,
            )
        ]
    )["choice"]
    if answer == CANCEL:
        raise Cancelled
    return answer


def ask_time(default: str) -> str:
    """:return: The interval for every day at a time"""
    while True:
        print_green_bold(Messages.ENTER_TIME.format(default=default))
        match = re.fullmatch(r"([0-9]{1,2}):([0-9]{2})", input().strip() or default)
        if match and int(match[1]) < 24 and int(match[2]) < 60:
            return f"{int(match[2])} {int(match[1])} * * *"
        print_red_bold(Messages.INVALID_TIME)


def ask_custom_interval(scheduler: Scheduler, default: str | None) -> str:
    while True:
        print_green_bold(Messages.ENTER_INTERVAL)
        if default:
            print_green_bold(Messages.ENTER_INTERVAL_DEFAULT.format(default=default))
        try:
            interval = parse_interval(input().strip() or default or "").text
            scheduler.check(make_job(interval))
            return interval
        except AutoBackupError as err:
            print_red_bold(str(err))


def ask_interval(scheduler: Scheduler, current: str | None) -> str:
    hourly, daily, custom = (
        " Every hour",
        " Every day, at a time you choose",
        " Custom, in crontab syntax",
    )
    interval = parse_interval(current) if current else None
    default = daily
    if interval and interval.is_hourly():
        default = hourly
    elif interval and not interval.daily_time():
        default = custom
    choice = choose(Messages.CHOOSE_HOW_OFTEN, [hourly, daily, custom], default)
    if choice == hourly:
        return HOURLY
    if choice == daily:
        return ask_time((interval and interval.daily_time()) or DEFAULT_TIME)
    return ask_custom_interval(scheduler, current)


def remotes(repo_paths: list[str]) -> list[str]:
    """The URLs that automatic backups are pushed to."""
    return [
        remote.url
        for path in repo_paths
        if os.path.exists(os.path.join(path, ".git"))
        for remote in git.Repo(path).remotes
        if remote.name == "origin"
    ]


def ask_push(urls: list[str], current: bool) -> bool:
    if not urls:
        print_yellow_bold(Messages.PUSH_NEEDS_REMOTE)
        return False
    print_push_warning(urls)
    return prompt_yes_no(Messages.CONFIRM_AUTO_PUSH, Fore.YELLOW, invert=not current)


def print_push_warning(urls: list[str]) -> None:
    print_yellow_bold(Messages.PUSH_WARNING)
    for url in urls:
        print_yellow_bold(f"  {url}")


def restore_config_if_it_fails(change: Callable[[], None]) -> None:
    config = Path(get_config_path())
    before = config.read_bytes()
    try:
        change()
    except BaseException:
        if config.read_bytes() != before:
            config.write_bytes(before)
            print_yellow_bold(Messages.CONFIG_RESTORED)
        raise


def confirm_and_schedule(
    scheduler: Scheduler, settings: Settings, urls: list[str], dry_run: bool
) -> None:
    """Show what will change, then save the settings and install the schedule."""
    config = get_config()
    old = config.get(ConfigKeys.AUTO_BACKUPS)
    new = {
        **(old or {}),
        ConfigKeys.AUTO_BACKUPS_INTERVAL: settings.interval,
        ConfigKeys.AUTO_BACKUPS_PUSH: settings.push,
    }
    config_changes = get_settings(config) != settings
    print_blue_bold(
        Messages.SUMMARY.format(
            schedule=parse_interval(settings.interval).describe(),
            push=f"yes, to {', '.join(urls)}" if settings.push else "no",
            config=(
                Messages.SUMMARY_CONFIG_CHANGED.format(path=get_config_path())
                if config_changes
                else Messages.SUMMARY_CONFIG_UNCHANGED
            ),
            computer=Messages.SUMMARY_COMPUTER.format(scheduler=scheduler.name),
        )
    )
    scheduler.check(make_job(settings.interval))
    if dry_run:
        raise Cancelled
    if not prompt_yes_no(Messages.CONFIRM_SCHEDULE, Fore.GREEN):
        raise Cancelled

    def change():
        if config_changes:
            write_config({**config, ConfigKeys.AUTO_BACKUPS: new})
        schedule(scheduler, settings.interval)

    restore_config_if_it_fails(change)


def has_first_backup(repo_path: str, dotfiles_path: str) -> bool:
    try:
        DotfilesRepo(dotfiles_path)
    except (SyncError, OSError):
        return False
    return os.path.exists(os.path.join(repo_path, ".git"))


def turn_off_everywhere(scheduler: Scheduler, dry_run: bool) -> None:
    if dry_run or not prompt_yes_no(
        Messages.CONFIRM_TURN_OFF_EVERYWHERE, Fore.RED, invert=True
    ):
        raise Cancelled

    def change():
        config = get_config()
        if config.pop(ConfigKeys.AUTO_BACKUPS, None) is not None:
            write_config(config)
        with locked():
            scheduler.uninstall()

    restore_config_if_it_fails(change)
    print_yellow_bold(Messages.TURNED_OFF_EVERYWHERE)


def automatic_backups_menu(
    repo_path: str,
    dotfiles_path: str,
    make_first_backup: Callable[[], None],
    dry_run: bool = False,
) -> int:
    """
    Set up, change or remove automatic backups.
    :param repo_path: The backup's repo. The same as dotfiles_path in dotfiles-only mode.
    :return: Exit code
    """
    urls = remotes(list(dict.fromkeys([repo_path, dotfiles_path])))
    result = 0

    def show() -> None:
        nonlocal result
        scheduler = get_scheduler()
        settings = get_settings(get_config())
        print_blue_bold(Messages.AUTO_BACKUPS_EXPLANATION)
        if scheduler.is_installed():
            result = installed_menu(scheduler, settings, urls, dry_run)
            return
        if not has_first_backup(repo_path, dotfiles_path):
            print_yellow_bold(Messages.NEEDS_FIRST_BACKUP)
            if dry_run or not prompt_yes_no(Messages.CONFIRM_FIRST_BACKUP, Fore.GREEN):
                raise Cancelled
            with locked():
                make_first_backup()
            if not has_first_backup(repo_path, dotfiles_path):
                raise AutoBackupError(Messages.NO_FIRST_BACKUP)
            # The first backup can also add a remote
            urls[:] = remotes(list(dict.fromkeys([repo_path, dotfiles_path])))
        not_installed_menu(scheduler, settings, urls, dry_run)

    try:
        return exit_code_of(show) or result
    except Cancelled:
        print_yellow_bold(Messages.NOTHING_CHANGED)
        return 0


def ask_settings(
    scheduler: Scheduler, interval: str | None, push: bool, urls: list[str]
) -> Settings:
    return Settings(ask_interval(scheduler, interval), ask_push(urls, push))


def not_installed_menu(
    scheduler: Scheduler, settings: Settings | None, urls: list[str], dry_run: bool
) -> None:
    interval = settings.interval if settings else None
    push = bool(settings and settings.push)
    if interval:
        use_config = (
            " Turn on, on this computer only, with the schedule from the config: "
            + parse_interval(interval).describe()
        )
        choices = [use_config, " Turn on, with a new schedule for all computers"]
    else:
        use_config = None
        choices = [" Turn on, and save the schedule in the config"]
    if choose(Messages.CHOOSE_ACTION, choices) == use_config:
        if push:
            print_push_warning(urls)
        confirm_and_schedule(scheduler, Settings(interval, push), urls, dry_run)
        return
    new = ask_settings(scheduler, interval, push, urls)
    confirm_and_schedule(scheduler, new, urls, dry_run)


def installed_menu(
    scheduler: Scheduler, settings: Settings | None, urls: list[str], dry_run: bool
) -> int:
    change, off_here, off_everywhere, run, log = (
        " Change the schedule, in the config and on this computer",
        " Turn off on this computer. Doesn't change the config",
        " Turn off on all computers. Removes it from the config",
        " Back up now, to test the schedule",
        " Show the log of the last backup",
    )
    choice = choose(
        Messages.CHOOSE_ACTION, [change, off_here, off_everywhere, run, log]
    )
    if choice == change:
        interval = settings.interval if settings else None
        new = ask_settings(
            scheduler,
            interval or scheduler.installed_interval(),
            bool(settings and settings.push),
            urls,
        )
        confirm_and_schedule(scheduler, new, urls, dry_run)
    elif choice == off_here:
        if dry_run:
            print_yellow_bold(Messages.DRY_RUN_UNSCHEDULE)
        else:
            unschedule(scheduler)
    elif choice == off_everywhere:
        turn_off_everywhere(scheduler, dry_run)
    elif choice == run:
        return run_scheduled_backup(dry_run)
    else:
        return show_log()
    return 0
