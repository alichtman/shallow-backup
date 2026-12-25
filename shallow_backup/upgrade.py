import sys

from .config import ConfigKeys, get_config
from .constants import ProjInfo
from .messages import Messages
from .printing import print_red, print_red_bold


def check_if_config_upgrade_needed():
    """Checks if a config is supported by the current version of shallow-backup"""
    config = get_config()
    # If this key is not in the config, that means the config was installed pre-v5.0.0a
    if ConfigKeys.LOWEST_SUPPORTED_VERSION not in config:
        print_red_bold(Messages.CONFIG_INCOMPATIBLE.format(version=ProjInfo.VERSION))
        print_red(Messages.CONFIG_FIXES)
        print_red(Messages.CONFIG_FIX_RECREATE)
        print_red(Messages.CONFIG_FIX_RECREATE_NEXT_RUN)
        print_red(Messages.CONFIG_FIX_RECREATE_PATHS)
        print_red(Messages.CONFIG_FIX_UPGRADE)
        print_red_bold(Messages.CONFIG_DOWNGRADE)
        sys.exit()
