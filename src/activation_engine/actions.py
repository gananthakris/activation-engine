"""Compare two snapshots of account states and plan the CRM changes between them."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .config import Config, TaskRule
from .engine import AccountState
from .events import parse_timestamp

ACTION_TYPES = (
    "move_stage",
    "set_tier",
    "set_signals",
    "remove_tag",
    "add_tag",
    "set_score",
    "create_task",
)


@dataclass(frozen=True)
class Action:
    type: str
    account_id: str
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "account_id": self.account_id, **self.data}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Action:
        rest = {k: v for k, v in data.items() if k not in ("type", "account_id")}
        if data.get("type") not in ACTION_TYPES:
            raise ValueError(f"unknown action type: {data.get('type')!r}")
        return cls(type=data["type"], account_id=data["account_id"], data=rest)


def tags_for(state: AccountState, config: Config) -> set[str]:
    tags = set()
    if state.stage:
        tags.add(config.tags.stage_prefix + state.stage)
    if state.tier:
        tags.add(config.tags.tier_prefix + state.tier)
    tags.update(config.tags.signal_prefix + signal for signal in state.signals)
    return tags


def _triggered(task: TaskRule, state: AccountState) -> bool:
    if task.kind == "stage":
        return state.stage == task.target
    if task.kind == "tier":
        return state.tier == task.target
    return task.target in state.signals


def plan_account(
    previous: AccountState | None, current: AccountState, config: Config, as_of: datetime
) -> tuple[list[Action], AccountState]:
    """Actions that bring the CRM from `previous` to `current` for one account.

    Also returns `current` with `synced_score` set to the score the CRM holds after
    the actions run. Scores decay continuously, so a new score is only sent once it
    has moved at least `score_change_threshold` away from the last one sent.
    """
    account = current.account_id
    actions = []

    previous_stage = previous.stage if previous else None
    if current.stage != previous_stage:
        actions.append(Action("move_stage", account, {"from": previous_stage, "to": current.stage}))

    previous_tier = previous.tier if previous else None
    if current.tier != previous_tier:
        actions.append(Action("set_tier", account, {"from": previous_tier, "to": current.tier}))

    previous_signals = set(previous.signals) if previous else set()
    if set(current.signals) != previous_signals:
        actions.append(Action("set_signals", account, {"signals": sorted(current.signals)}))

    old_tags = tags_for(previous, config) if previous else set()
    new_tags = tags_for(current, config)
    actions += [Action("remove_tag", account, {"tag": t}) for t in sorted(old_tags - new_tags)]
    actions += [Action("add_tag", account, {"tag": t}) for t in sorted(new_tags - old_tags)]

    score = round(current.score, 1)
    last_sent = None
    if previous is not None:
        last_sent = previous.score if previous.synced_score is None else previous.synced_score
    if last_sent is None or (
        round(last_sent, 1) != score
        and abs(current.score - last_sent) >= config.score_change_threshold
    ):
        actions.append(Action("set_score", account, {"score": score}))
        synced = current.score
    else:
        synced = last_sent

    for task in config.tasks:
        if _triggered(task, current) and not (previous and _triggered(task, previous)):
            title = task.title.format(
                account_id=account,
                stage=current.stage or "",
                tier=current.tier or "",
                score=f"{score:g}",
            )
            due_at = as_of + timedelta(days=task.due_in_days)
            actions.append(
                Action(
                    "create_task",
                    account,
                    {"title": title, "due_at": due_at.isoformat(), "reason": task.when},
                )
            )
    return actions, replace(current, synced_score=synced)


def plan(
    previous: Mapping[str, AccountState],
    current: Mapping[str, AccountState],
    config: Config,
    as_of: datetime,
) -> tuple[list[Action], dict[str, AccountState]]:
    """Actions for every account in `current`, in account order, and the states to save.

    Accounts that only exist in `previous` are left alone: missing events are not
    treated as a reason to change anything in the CRM.
    """
    actions: list[Action] = []
    synced: dict[str, AccountState] = {}
    for account_id in sorted(current):
        account_actions, state = plan_account(
            previous.get(account_id), current[account_id], config, as_of
        )
        actions += account_actions
        synced[account_id] = state
    return actions, synced


def save_state(path: str | Path, states: Mapping[str, AccountState], as_of: datetime) -> None:
    payload = {
        "as_of": as_of.isoformat(),
        "accounts": {k: v.to_dict() for k, v in sorted(states.items())},
    }
    Path(path).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def load_state(path: str | Path) -> tuple[dict[str, AccountState], datetime | None]:
    path = Path(path)
    if not path.exists():
        return {}, None
    payload = json.loads(path.read_text(encoding="utf-8"))
    states = {k: AccountState.from_dict(v) for k, v in payload.get("accounts", {}).items()}
    as_of = payload.get("as_of")
    return states, parse_timestamp(as_of) if as_of else None
