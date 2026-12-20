"""Engine configuration: scoring rules, lifecycle stages, tiers and task rules."""

from __future__ import annotations

import math
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SIGNALS = ("inactive", "stalled")
TASK_TITLE_FIELDS = {"account_id": "", "stage": "", "tier": "", "score": 0}


class ConfigError(ValueError):
    """Raised when a configuration is invalid."""


@dataclass(frozen=True)
class ScoringRule:
    event: str
    points: float
    repeat: bool = False
    max_count: int | None = None

    @property
    def limit(self) -> float:
        """How many occurrences of the event earn points."""
        if not self.repeat:
            return 1
        return math.inf if self.max_count is None else self.max_count


@dataclass(frozen=True)
class Stage:
    name: str
    requires: tuple[str, ...] = ()
    min_score: float | None = None
    stalled_after_days: float | None = None


@dataclass(frozen=True)
class OverrideStage:
    name: str
    event: str
    cleared_by: tuple[str, ...] = ()


@dataclass(frozen=True)
class Tier:
    name: str
    min_score: float


@dataclass(frozen=True)
class TaskRule:
    when: str
    title: str
    due_in_days: float = 1

    @property
    def kind(self) -> str:
        return self.when.split(":", 1)[0]

    @property
    def target(self) -> str:
        return self.when.split(":", 1)[1]


@dataclass(frozen=True)
class Tags:
    stage_prefix: str = "Stage: "
    tier_prefix: str = "Tier: "
    signal_prefix: str = "Signal: "


@dataclass(frozen=True)
class Config:
    scoring: tuple[ScoringRule, ...]
    stages: tuple[Stage, ...]
    override_stages: tuple[OverrideStage, ...] = ()
    tiers: tuple[Tier, ...] = ()
    tasks: tuple[TaskRule, ...] = ()
    half_life_days: float | None = None
    score_floor: float | None = 0
    inactive_after_days: float | None = None
    score_change_threshold: float = 1.0
    tags: Tags = field(default_factory=Tags)
    _rules: dict[str, ScoringRule] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_rules", {rule.event: rule for rule in self.scoring})

    def rule_for(self, event: str) -> ScoringRule | None:
        return self._rules.get(event)

    @property
    def stage_names(self) -> list[str]:
        return [s.name for s in self.stages] + [s.name for s in self.override_stages]


def load_config(path: str | Path) -> Config:
    with open(path, "rb") as fh:
        try:
            data = tomllib.load(fh)
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"{path}: {exc}") from exc
    return parse_config(data)


def parse_config(data: dict[str, Any]) -> Config:
    engine = data.get("engine", {})
    tags = data.get("tags", {})
    config = Config(
        scoring=tuple(_scoring_rule(r) for r in data.get("scoring", [])),
        stages=tuple(_stage(s) for s in data.get("stages", [])),
        override_stages=tuple(_override(s) for s in data.get("override_stages", [])),
        tiers=tuple(_tier(t) for t in data.get("tiers", [])),
        tasks=tuple(_task(t) for t in data.get("tasks", [])),
        half_life_days=_optional_positive(engine, "half_life_days"),
        score_floor=engine.get("score_floor", 0),
        inactive_after_days=_optional_positive(engine, "inactive_after_days"),
        score_change_threshold=_non_negative(engine, "score_change_threshold", 1.0),
        tags=Tags(
            stage_prefix=tags.get("stage_prefix", Tags.stage_prefix),
            tier_prefix=tags.get("tier_prefix", Tags.tier_prefix),
            signal_prefix=tags.get("signal_prefix", Tags.signal_prefix),
        ),
    )
    _validate(config)
    return config


def _require(entry: dict[str, Any], key: str, section: str) -> Any:
    if key not in entry:
        raise ConfigError(f"[{section}] entry is missing '{key}': {entry}")
    return entry[key]


def _optional_positive(entry: dict[str, Any], key: str) -> float | None:
    value = entry.get(key)
    if value is not None and (not isinstance(value, int | float) or value <= 0):
        raise ConfigError(f"'{key}' must be a positive number, got {value!r}")
    return value


def _non_negative(entry: dict[str, Any], key: str, default: float) -> float:
    value = entry.get(key, default)
    if not isinstance(value, int | float) or isinstance(value, bool) or value < 0:
        raise ConfigError(f"'{key}' must be zero or a positive number, got {value!r}")
    return value


def _scoring_rule(entry: dict[str, Any]) -> ScoringRule:
    points = _require(entry, "points", "scoring")
    if not isinstance(points, int | float) or isinstance(points, bool):
        raise ConfigError(f"[scoring] 'points' must be a number: {entry}")
    repeat = bool(entry.get("repeat", False))
    max_count = entry.get("max_count")
    if max_count is not None:
        if not repeat:
            raise ConfigError(f"[scoring] 'max_count' needs 'repeat = true': {entry}")
        if not isinstance(max_count, int) or max_count < 1:
            raise ConfigError(f"[scoring] 'max_count' must be a positive integer: {entry}")
    return ScoringRule(
        event=_require(entry, "event", "scoring"),
        points=points,
        repeat=repeat,
        max_count=max_count,
    )


def _stage(entry: dict[str, Any]) -> Stage:
    return Stage(
        name=_require(entry, "name", "stages"),
        requires=tuple(entry.get("requires", ())),
        min_score=entry.get("min_score"),
        stalled_after_days=_optional_positive(entry, "stalled_after_days"),
    )


def _override(entry: dict[str, Any]) -> OverrideStage:
    return OverrideStage(
        name=_require(entry, "name", "override_stages"),
        event=_require(entry, "event", "override_stages"),
        cleared_by=tuple(entry.get("cleared_by", ())),
    )


def _tier(entry: dict[str, Any]) -> Tier:
    return Tier(
        name=_require(entry, "name", "tiers"),
        min_score=_require(entry, "min_score", "tiers"),
    )


def _task(entry: dict[str, Any]) -> TaskRule:
    when = _require(entry, "when", "tasks")
    if not isinstance(when, str) or ":" not in when:
        raise ConfigError(f"[tasks] 'when' must look like 'stage:Name': {entry}")
    return TaskRule(
        when=when,
        title=_require(entry, "title", "tasks"),
        due_in_days=entry.get("due_in_days", 1),
    )


def _duplicates(names: list[str]) -> list[str]:
    seen: set[str] = set()
    dupes: set[str] = set()
    for name in names:
        if name in seen:
            dupes.add(name)
        seen.add(name)
    return sorted(dupes)


def _validate(config: Config) -> None:
    if not config.stages:
        raise ConfigError("at least one [[stages]] entry is required")
    if dup := _duplicates([r.event for r in config.scoring]):
        raise ConfigError(f"events scored more than once: {dup}")
    if dup := _duplicates(config.stage_names):
        raise ConfigError(f"duplicate stage names: {dup}")
    if dup := _duplicates([t.name for t in config.tiers]):
        raise ConfigError(f"duplicate tier names: {dup}")

    stage_names = set(config.stage_names)
    tier_names = {t.name for t in config.tiers}
    for task in config.tasks:
        valid = {"stage": stage_names, "tier": tier_names, "signal": set(SIGNALS)}
        if task.kind not in valid:
            raise ConfigError(f"[tasks] unknown trigger kind '{task.kind}' in '{task.when}'")
        if task.target not in valid[task.kind]:
            raise ConfigError(f"[tasks] '{task.when}' does not match any {task.kind}")
        try:
            task.title.format(**TASK_TITLE_FIELDS)
        except (KeyError, IndexError, ValueError) as exc:
            allowed = ", ".join("{" + k + "}" for k in TASK_TITLE_FIELDS)
            raise ConfigError(
                f"[tasks] title '{task.title}' has an unknown placeholder; use {allowed}"
            ) from exc
