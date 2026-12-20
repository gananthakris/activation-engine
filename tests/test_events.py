from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from activation_engine.events import (
    EventError,
    load_events,
    parse_timestamp,
    read_csv,
    read_jsonl,
)


def test_timestamps_are_normalized_to_utc():
    assert parse_timestamp("2026-01-01T10:00:00Z") == datetime(2026, 1, 1, 10, tzinfo=UTC)
    shifted = parse_timestamp("2026-01-01T10:00:00+05:30")
    assert shifted.tzinfo == UTC
    assert shifted == datetime(2026, 1, 1, 10, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    assert parse_timestamp("2026-01-01T10:00:00").tzinfo == UTC


@pytest.mark.parametrize("value", ["yesterday", "", "2026-13-01"])
def test_bad_timestamps(value):
    with pytest.raises(EventError):
        parse_timestamp(value)


def test_read_jsonl_skips_blank_lines():
    lines = [
        '{"account_id": "a", "event": "x", "timestamp": "2026-01-01T00:00:00Z"}',
        "",
        '{"account_id": "b", "event": "y", "timestamp": "2026-01-02T00:00:00Z"}',
    ]
    events = list(read_jsonl(lines))
    assert [(e.account_id, e.name) for e in events] == [("a", "x"), ("b", "y")]


def test_read_jsonl_reports_line_numbers():
    lines = ['{"account_id": "a", "event": "x", "timestamp": "2026-01-01"}', "{oops"]
    with pytest.raises(EventError, match=r"events\.jsonl:2: invalid JSON"):
        list(read_jsonl(lines, "events.jsonl"))


def test_read_jsonl_requires_fields():
    with pytest.raises(EventError, match="missing event"):
        list(read_jsonl(['{"account_id": "a", "timestamp": "2026-01-01"}']))


def test_read_jsonl_requires_objects():
    with pytest.raises(EventError, match="expected a JSON object"):
        list(read_jsonl(["[1, 2]"]))


def test_read_csv_reports_row_numbers():
    rows = ["account_id,event,timestamp", "a,x,2026-01-01", "b,y,not-a-date"]
    with pytest.raises(EventError, match=r"<input>:3:"):
        list(read_csv(rows))


def test_load_events_sorts_by_time(tmp_path):
    path = tmp_path / "events.csv"
    path.write_text(
        "account_id,event,timestamp\na,later,2026-01-03T00:00:00Z\na,earlier,2026-01-01T00:00:00Z\n"
    )
    assert [e.name for e in load_events(path)] == ["earlier", "later"]
