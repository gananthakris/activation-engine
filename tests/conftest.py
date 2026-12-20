from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from activation_engine.config import Config, parse_config
from activation_engine.events import Event

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def at(days: float) -> datetime:
    return T0 + timedelta(days=days)


def ev(account: str, name: str, days: float) -> Event:
    return Event(timestamp=at(days), account_id=account, name=name)


BASE_CONFIG = {
    "scoring": [
        {"event": "signed_up", "points": 5},
        {"event": "connected", "points": 20},
        {"event": "dashboard", "points": 15},
        {"event": "invited", "points": 10, "repeat": True, "max_count": 2},
        {"event": "login", "points": 1, "repeat": True},
        {"event": "paid", "points": 30},
        {"event": "canceled", "points": -60, "repeat": True},
    ],
    "stages": [
        {"name": "Signed Up", "requires": ["signed_up"], "stalled_after_days": 3},
        {"name": "Connected", "requires": ["connected"], "stalled_after_days": 5},
        {"name": "Activated", "requires": ["connected", "dashboard"]},
        {"name": "Qualified", "requires": ["dashboard"], "min_score": 60},
        {"name": "Customer", "requires": ["paid"]},
    ],
    "override_stages": [{"name": "Churned", "event": "canceled", "cleared_by": ["paid"]}],
    "tiers": [
        {"name": "Cold", "min_score": 0},
        {"name": "Warm", "min_score": 30},
        {"name": "Hot", "min_score": 60},
    ],
    "tasks": [
        {"when": "stage:Qualified", "title": "Call {account_id} ({score})"},
        {"when": "signal:stalled", "title": "Unstick {account_id} in {stage}", "due_in_days": 2},
    ],
    "engine": {"inactive_after_days": 14, "score_change_threshold": 0},
}


def make_config(**engine_overrides) -> Config:
    data = {**BASE_CONFIG, "engine": {**BASE_CONFIG["engine"], **engine_overrides}}
    return parse_config(data)


@pytest.fixture
def config() -> Config:
    return make_config()
