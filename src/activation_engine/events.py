"""Product events and loaders for JSON Lines and CSV files."""

from __future__ import annotations

import csv
import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path


class EventError(ValueError):
    """Raised when an event record cannot be parsed."""


@dataclass(frozen=True, order=True)
class Event:
    timestamp: datetime
    account_id: str
    name: str


def parse_timestamp(value: str) -> datetime:
    """Parse an ISO 8601 timestamp. Naive timestamps are treated as UTC."""
    try:
        parsed = datetime.fromisoformat(value.strip())
    except (AttributeError, ValueError) as exc:
        raise EventError(f"invalid ISO 8601 timestamp: {value!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def event_from_record(record: dict[str, object], where: str = "") -> Event:
    prefix = f"{where}: " if where else ""
    missing = [k for k in ("account_id", "event", "timestamp") if not record.get(k)]
    if missing:
        raise EventError(f"{prefix}missing {', '.join(missing)} in {record}")
    try:
        timestamp = parse_timestamp(str(record["timestamp"]))
    except EventError as exc:
        raise EventError(f"{prefix}{exc}") from exc
    return Event(
        timestamp=timestamp,
        account_id=str(record["account_id"]),
        name=str(record["event"]),
    )


def read_jsonl(lines: Iterable[str], source: str = "<input>") -> Iterator[Event]:
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise EventError(f"{source}:{number}: invalid JSON ({exc.msg})") from exc
        if not isinstance(record, dict):
            raise EventError(f"{source}:{number}: expected a JSON object")
        yield event_from_record(record, f"{source}:{number}")


def read_csv(lines: Iterable[str], source: str = "<input>") -> Iterator[Event]:
    reader = csv.DictReader(lines)
    for number, row in enumerate(reader, start=2):
        yield event_from_record(row, f"{source}:{number}")


def load_events(path: str | Path) -> list[Event]:
    """Load events from a .jsonl or .csv file, sorted by time."""
    path = Path(path)
    with path.open(newline="", encoding="utf-8") as fh:
        if path.suffix.lower() == ".csv":
            events = list(read_csv(fh, str(path)))
        else:
            events = list(read_jsonl(fh, str(path)))
    return sorted(events)
