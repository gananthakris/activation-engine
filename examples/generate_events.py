"""Generate the synthetic example data in this folder.

    python examples/generate_events.py

Writes events.jsonl (product events for 40 made-up accounts), ghl_mapping.json and
hubspot_mapping.json (made-up CRM IDs). The output is deterministic.
"""

from __future__ import annotations

import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).parent
START = datetime(2026, 10, 1, tzinfo=UTC)
END = datetime(2026, 12, 15, tzinfo=UTC)

# How far each kind of account gets, and how many accounts of each kind.
PERSONAS = {
    "bounced": 7,
    "connected_only": 6,
    "first_value": 8,
    "team": 6,
    "customer": 6,
    "churned": 3,
    "new_this_week": 4,
}


def account_events(rng: random.Random, persona: str) -> list[tuple[datetime, str]]:
    if persona == "new_this_week":
        signup = END - timedelta(days=rng.uniform(0.5, 6))
    else:
        signup = START + timedelta(days=rng.uniform(25, 62))
    clock = signup
    events = [(clock, "signed_up")]

    def later(min_hours: float, max_hours: float) -> datetime:
        nonlocal clock
        clock = min(clock + timedelta(hours=rng.uniform(min_hours, max_hours)), END)
        return clock

    def logins(count: int, spread_days: float) -> None:
        for _ in range(count):
            moment = clock + timedelta(days=rng.uniform(0, spread_days))
            if moment <= END:
                events.append((moment, "logged_in"))

    if persona == "bounced":
        logins(rng.randint(0, 1), 2)
        return events
    if persona == "new_this_week":
        if rng.random() < 0.75:
            events.append((later(2, 30), "connected_data_source"))
        if rng.random() < 0.5:
            events.append((later(1, 24), "created_dashboard"))
        logins(rng.randint(1, 3), 3)
        return events

    events.append((later(4, 72), "connected_data_source"))
    logins(rng.randint(1, 3), 5)
    if persona == "connected_only":
        return events

    events.append((later(2, 96), "created_dashboard"))
    logins(rng.randint(2, 6), 14)
    if rng.random() < 0.5:
        events.append((later(12, 120), "created_alert"))
    if persona == "first_value":
        return events

    for _ in range(rng.randint(1, 3)):
        events.append((later(6, 72), "invited_teammate"))
    events.append((later(6, 96), "shared_report"))
    logins(rng.randint(6, 12), 21)
    for _ in range(rng.randint(1, 2)):
        events.append((later(12, 96), "viewed_pricing"))
    if persona == "team":
        return events

    events.append((later(12, 120), "subscription_started"))
    logins(rng.randint(4, 10), 20)
    if persona == "customer":
        return events

    if rng.random() < 0.5:
        events.append((later(72, 240), "payment_failed"))
    events.append((later(24, 240), "subscription_canceled"))
    return events


def main() -> None:
    rng = random.Random(20261215)
    rows = []
    mapping: dict = {
        "pipeline_id": "pl_example_lifecycle",
        "score_field_id": "cf_example_activation_score",
        "task_assignee": "user_example_owner",
        "stage_ids": {
            name: "ps_example_" + name.lower().replace(" ", "_")
            for name in [
                "Signed Up",
                "Connected",
                "First Value",
                "Team Adoption",
                "Product Qualified",
                "Customer",
                "Churned",
            ]
        },
        "contacts": {},
        "opportunities": {},
    }

    number = 0
    for persona, count in PERSONAS.items():
        for _ in range(count):
            number += 1
            account_id = f"acct_{number:03d}"
            for moment, name in account_events(rng, persona):
                rows.append(
                    {
                        "account_id": account_id,
                        "event": name,
                        "timestamp": moment.replace(microsecond=0).isoformat(),
                    }
                )
            mapping["contacts"][account_id] = f"ct_example_{number:03d}"
            if number % 5:
                mapping["opportunities"][account_id] = f"op_example_{number:03d}"

    rows.sort(key=lambda r: (r["timestamp"], r["account_id"], r["event"]))
    with (HERE / "events.jsonl").open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")
    (HERE / "ghl_mapping.json").write_text(json.dumps(mapping, indent=2) + "\n", encoding="utf-8")

    hubspot = {
        "object_type": "companies",
        "api_version": "2026-09",
        "properties": {
            "stage": "activation_stage",
            "tier": "activation_tier",
            "signals": "activation_signals",
            "score": "activation_score",
        },
        "stage_values": {name: name.lower().replace(" ", "_") for name in mapping["stage_ids"]},
        "task_owner_id": "9000001",
        "records": {
            account: str(1_000_000 + int(account.split("_")[1])) for account in mapping["contacts"]
        },
    }
    (HERE / "hubspot_mapping.json").write_text(
        json.dumps(hubspot, indent=2) + "\n", encoding="utf-8"
    )
    print(f"wrote {len(rows)} events for {number} accounts")


if __name__ == "__main__":
    main()
