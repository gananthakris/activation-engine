"""Replay each account's events to get its score, lifecycle stage, tier and signals."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import groupby
from typing import Any

from .config import Config
from .events import Event, parse_timestamp

SECONDS_PER_DAY = 86_400


@dataclass(frozen=True)
class AccountState:
    account_id: str
    score: float
    stage: str | None
    stage_entered_at: datetime | None
    tier: str | None
    signals: tuple[str, ...] = ()
    last_event_at: datetime | None = None
    event_counts: dict[str, int] = field(default_factory=dict, compare=False)
    synced_score: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "account_id": self.account_id,
            "score": round(self.score, 2),
            "stage": self.stage,
            "stage_entered_at": _iso(self.stage_entered_at),
            "tier": self.tier,
            "signals": list(self.signals),
            "last_event_at": _iso(self.last_event_at),
            "event_counts": dict(sorted(self.event_counts.items())),
            "synced_score": None if self.synced_score is None else round(self.synced_score, 2),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> AccountState:
        return cls(
            account_id=data["account_id"],
            score=float(data["score"]),
            stage=data.get("stage"),
            stage_entered_at=_parse_optional(data.get("stage_entered_at")),
            tier=data.get("tier"),
            signals=tuple(data.get("signals", ())),
            last_event_at=_parse_optional(data.get("last_event_at")),
            event_counts=dict(data.get("event_counts", {})),
            synced_score=data.get("synced_score"),
        )


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _parse_optional(value: str | None) -> datetime | None:
    return parse_timestamp(value) if value else None


def _days_between(start: datetime, end: datetime) -> float:
    return (end - start).total_seconds() / SECONDS_PER_DAY


def resolve_stage(last_seen: Mapping[str, datetime], score: float, config: Config) -> str | None:
    """Pick the lifecycle stage for an account.

    An override stage (such as Churned) wins while its event is the most recent of
    itself and its `cleared_by` events. Otherwise the account is in the last stage,
    in config order, whose required events have all happened and whose minimum
    score is met.
    """
    for override in config.override_stages:
        happened_at = last_seen.get(override.event)
        if happened_at is None:
            continue
        cleared = any(
            last_seen.get(event) is not None and last_seen[event] >= happened_at
            for event in override.cleared_by
        )
        if not cleared:
            return override.name

    current = None
    for stage in config.stages:
        has_events = all(event in last_seen for event in stage.requires)
        has_score = stage.min_score is None or score >= stage.min_score
        if has_events and has_score:
            current = stage.name
    return current


def resolve_tier(score: float, config: Config) -> str | None:
    current = None
    for tier in sorted(config.tiers, key=lambda t: t.min_score):
        if score >= tier.min_score:
            current = tier.name
    return current


class _Scorer:
    """Running score with optional exponential decay (half-life in days)."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.raw = 0.0
        self.at: datetime | None = None
        self.scored: dict[str, int] = defaultdict(int)

    def advance(self, to: datetime) -> None:
        if self.at is not None and self.config.half_life_days:
            elapsed = _days_between(self.at, to)
            self.raw *= 0.5 ** (elapsed / self.config.half_life_days)
        self.at = to

    def add(self, event: Event) -> None:
        rule = self.config.rule_for(event.name)
        if rule is None:
            return
        self.scored[event.name] += 1
        if self.scored[event.name] <= rule.limit:
            self.raw += rule.points

    @property
    def value(self) -> float:
        floor = self.config.score_floor
        return self.raw if floor is None else max(self.raw, floor)


def evaluate_account(
    account_id: str, events: Sequence[Event], config: Config, as_of: datetime
) -> AccountState | None:
    """Evaluate one account. `events` must be sorted by time; later events are ignored."""
    history = [e for e in events if e.timestamp <= as_of]
    if not history:
        return None

    scorer = _Scorer(config)
    last_seen: dict[str, datetime] = {}
    counts: dict[str, int] = defaultdict(int)
    stage: str | None = None
    entered_at: datetime | None = None

    for moment, group in groupby(history, key=lambda e: e.timestamp):
        scorer.advance(moment)
        for event in group:
            scorer.add(event)
            last_seen[event.name] = moment
            counts[event.name] += 1
        new_stage = resolve_stage(last_seen, scorer.value, config)
        if new_stage != stage:
            stage, entered_at = new_stage, moment

    scorer.advance(as_of)
    score = scorer.value
    final_stage = resolve_stage(last_seen, score, config)
    if final_stage != stage:
        stage, entered_at = final_stage, as_of

    last_event_at = history[-1].timestamp
    signals = []
    inactive_days = config.inactive_after_days
    if inactive_days and _days_between(last_event_at, as_of) >= inactive_days:
        signals.append("inactive")
    stage_config = next((s for s in config.stages if s.name == stage), None)
    if (
        stage_config
        and stage_config.stalled_after_days
        and entered_at
        and _days_between(entered_at, as_of) >= stage_config.stalled_after_days
    ):
        signals.append("stalled")

    return AccountState(
        account_id=account_id,
        score=score,
        stage=stage,
        stage_entered_at=entered_at,
        tier=resolve_tier(score, config),
        signals=tuple(signals),
        last_event_at=last_event_at,
        event_counts=dict(counts),
    )


def evaluate(
    events: Iterable[Event], config: Config, as_of: datetime | None = None
) -> dict[str, AccountState]:
    """Evaluate every account that has at least one event on or before `as_of`."""
    as_of = (as_of or datetime.now(UTC)).astimezone(UTC)
    by_account: dict[str, list[Event]] = defaultdict(list)
    for event in events:
        by_account[event.account_id].append(event)

    states = {}
    for account_id in sorted(by_account):
        state = evaluate_account(account_id, sorted(by_account[account_id]), config, as_of)
        if state is not None:
            states[account_id] = state
    return states
