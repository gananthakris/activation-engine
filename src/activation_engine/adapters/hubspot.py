"""Turn planned actions into HubSpot CRM requests (date-versioned object APIs).

HubSpot has no tags, so stage, tier, signals and score are written to record
properties that you create in HubSpot first. Updates go out as batch requests of
up to 100 records; tasks are created in batches and associated with the record.
Request shapes follow HubSpot/HubSpot-public-api-spec-collection (CRM objects 2026-09).
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..actions import Action
from .http import Opener, send_json

BASE_URL = "https://api.hubapi.com"
DEFAULT_API_VERSION = "2026-09"
BATCH_LIMIT = 100

TASK_ASSOCIATION_TYPE_IDS = {"contacts": 204, "companies": 192, "deals": 216}
"""HUBSPOT_DEFINED association type IDs for task to contact, company and deal."""

PROPERTY_KEYS = ("stage", "tier", "signals", "score")


@dataclass(frozen=True)
class HubSpotMapping:
    """How engine accounts map to HubSpot records and properties."""

    records: dict[str, str]
    object_type: str = "companies"
    properties: dict[str, str] = field(default_factory=dict)
    stage_values: dict[str, str] = field(default_factory=dict)
    deals: dict[str, str] = field(default_factory=dict)
    deal_pipeline_id: str | None = None
    deal_stage_ids: dict[str, str] = field(default_factory=dict)
    task_owner_id: str | None = None
    api_version: str = DEFAULT_API_VERSION

    def __post_init__(self) -> None:
        if self.object_type not in ("companies", "contacts"):
            raise ValueError(
                f"object_type must be 'companies' or 'contacts', got {self.object_type!r}"
            )
        unknown = set(self.properties) - set(PROPERTY_KEYS)
        if unknown:
            raise ValueError(f"unknown keys in properties: {sorted(unknown)}")

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> HubSpotMapping:
        return cls(
            records=dict(data.get("records", {})),
            object_type=data.get("object_type", "companies"),
            properties=dict(data.get("properties", {})),
            stage_values=dict(data.get("stage_values", {})),
            deals=dict(data.get("deals", {})),
            deal_pipeline_id=data.get("deal_pipeline_id"),
            deal_stage_ids=dict(data.get("deal_stage_ids", {})),
            task_owner_id=data.get("task_owner_id"),
            api_version=data.get("api_version", DEFAULT_API_VERSION),
        )

    @classmethod
    def load(cls, path: str | Path) -> HubSpotMapping:
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


@dataclass(frozen=True)
class HubSpotRequest:
    method: str
    path: str
    body: dict[str, Any]
    account_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "method": self.method,
            "path": self.path,
            "account_ids": list(self.account_ids),
            "body": self.body,
        }


@dataclass(frozen=True)
class Skipped:
    account_id: str
    action: str
    reason: str

    def to_dict(self) -> dict[str, str]:
        return {"account_id": self.account_id, "action": self.action, "reason": self.reason}


def _property_value(action: Action, mapping: HubSpotMapping) -> tuple[str, str] | None:
    """The (property key, value) an action writes, or None if it writes nothing."""
    if action.type == "move_stage":
        stage = action.data.get("to")
        return "stage", "" if stage is None else mapping.stage_values.get(stage, stage)
    if action.type == "set_tier":
        return "tier", action.data.get("to") or ""
    if action.type == "set_signals":
        return "signals", ";".join(action.data.get("signals", []))
    if action.type == "set_score":
        return "score", str(action.data["score"])
    return None


def _batches(path: str, inputs: list[tuple[str, dict[str, Any]]]) -> list[HubSpotRequest]:
    requests = []
    for start in range(0, len(inputs), BATCH_LIMIT):
        chunk = inputs[start : start + BATCH_LIMIT]
        requests.append(
            HubSpotRequest(
                "POST",
                path,
                {"inputs": [body for _, body in chunk]},
                tuple(account for account, _ in chunk),
            )
        )
    return requests


def to_requests(
    actions: Iterable[Action], mapping: HubSpotMapping
) -> tuple[list[HubSpotRequest], list[Skipped]]:
    """Build batch requests: one record update per account, plus deal moves and tasks."""
    base = f"/crm/objects/{mapping.api_version}"
    record_updates: dict[str, dict[str, str]] = {}
    deal_updates: list[tuple[str, dict[str, Any]]] = []
    tasks: list[tuple[str, dict[str, Any]]] = []
    skipped: list[Skipped] = []

    for action in actions:
        if action.type in ("add_tag", "remove_tag"):
            continue
        account_id = action.account_id
        record_id = mapping.records.get(account_id)
        if record_id is None:
            skipped.append(Skipped(account_id, action.type, "no record mapped"))
            continue

        written = _property_value(action, mapping)
        if written is not None:
            key, value = written
            name = mapping.properties.get(key)
            if name:
                record_updates.setdefault(account_id, {})[name] = value
            elif action.type != "move_stage" or not mapping.deals:
                skipped.append(Skipped(account_id, action.type, f"no '{key}' property mapped"))

        if action.type == "move_stage" and mapping.deals:
            update, reason = _deal_update(account_id, action, mapping)
            if update:
                deal_updates.append((account_id, update))
            elif not mapping.properties.get("stage"):
                skipped.append(Skipped(account_id, action.type, reason))

        if action.type == "create_task":
            tasks.append((account_id, _task_input(record_id, action, mapping)))

    updates = [
        (account_id, {"id": mapping.records[account_id], "properties": props})
        for account_id, props in record_updates.items()
    ]
    requests = _batches(f"{base}/{mapping.object_type}/batch/update", updates)
    requests += _batches(f"{base}/deals/batch/update", deal_updates)
    requests += _batches(f"{base}/tasks/batch/create", tasks)
    return requests, skipped


def _deal_update(
    account_id: str, action: Action, mapping: HubSpotMapping
) -> tuple[dict[str, Any] | None, str]:
    stage = action.data.get("to")
    deal_id = mapping.deals.get(account_id)
    if deal_id is None:
        return None, "no deal mapped"
    if stage is None:
        return None, "account left all stages"
    if not mapping.deal_pipeline_id:
        return None, "no deal_pipeline_id"
    if stage not in mapping.deal_stage_ids:
        return None, f"no deal stage id for '{stage}'"
    properties = {"pipeline": mapping.deal_pipeline_id, "dealstage": mapping.deal_stage_ids[stage]}
    return {"id": deal_id, "properties": properties}, ""


def _task_input(record_id: str, action: Action, mapping: HubSpotMapping) -> dict[str, Any]:
    properties = {
        "hs_task_subject": action.data["title"],
        "hs_timestamp": action.data["due_at"],
        "hs_task_status": "NOT_STARTED",
    }
    if mapping.task_owner_id:
        properties["hubspot_owner_id"] = mapping.task_owner_id
    association = {
        "to": {"id": record_id},
        "types": [
            {
                "associationCategory": "HUBSPOT_DEFINED",
                "associationTypeId": TASK_ASSOCIATION_TYPE_IDS[mapping.object_type],
            }
        ],
    }
    return {"properties": properties, "associations": [association]}


def send(
    requests: Iterable[HubSpotRequest],
    token: str,
    opener: Opener | None = None,
    base_url: str = BASE_URL,
) -> list[dict[str, Any]]:
    """Send batch requests in order. A 207 (partial success) counts as a failure to review."""
    headers = {"Authorization": f"Bearer {token}"}
    results = []
    for request in requests:
        response = send_json(request.method, base_url + request.path, request.body, headers, opener)
        result = {
            "method": request.method,
            "path": request.path,
            "account_ids": list(request.account_ids),
            "status": response.status,
        }
        if response.error is not None:
            result["error"] = response.error
        elif response.status == 207:
            result["error"] = response.body
        results.append(result)
    return results
