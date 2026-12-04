"""Compatibility import for the existing modules.master path."""

import sys

from bots.chatu import action_logic

sys.modules[__name__] = action_logic
