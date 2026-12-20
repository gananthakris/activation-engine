"""Turn product events into lifecycle stages, activation scores and CRM actions."""

from .actions import Action, load_state, plan, save_state
from .config import Config, ConfigError, load_config, parse_config
from .engine import AccountState, evaluate
from .events import Event, EventError, load_events

__all__ = [
    "AccountState",
    "Action",
    "Config",
    "ConfigError",
    "Event",
    "EventError",
    "evaluate",
    "load_config",
    "load_events",
    "load_state",
    "parse_config",
    "plan",
    "save_state",
]

__version__ = "0.1.0"
