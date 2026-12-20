"""Turn planned actions into GoHighLevel (LeadConnector) API v2 requests.

The requests can be printed for review (the default) or sent with a Private
Integration token. Endpoints follow the public spec in GoHighLevel/highlevel-api-docs.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..actions import Action

BASE_URL = "https://services.leadconnectorhq.com"
API_VERSION = "2021-07-28"


@dataclass(frozen=True)
class GhlMapping:
    """How engine accounts and stages map to GoHighLevel records."""

    contacts: dict[str, str]
    opportunities: dict[str, str] = field(default_factory=dict)
    pipeline_id: str | None = None
    stage_ids: dict[str, str] = field(default_factory=dict)
    score_field_id: str | None = None
    task_assignee: str | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> GhlMapping:
        return cls(
            contacts=dict(data.get("contacts", {})),
            opportunities=dict(data.get("opportunities", {})),
            pipeline_id=data.get("pipeline_id"),
            stage_ids=dict(data.get("stage_ids", {})),
            score_field_id=data.get("score_field_id"),
            task_assignee=data.get("task_assignee"),
        )

    @classmethod
    def load(cls, path: str | Path) -> GhlMapping:
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


@dataclass(frozen=True)
class GhlRequest:
    account_id: str
    method: str
    path: str
    body: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "account_id": self.account_id,
            "method": self.method,
            "path": self.path,
            "body": self.body,
        }


@dataclass(frozen=True)
class Skipped:
    account_id: str
    action: str
    reason: str

    def to_dict(self) -> dict[str, str]:
        return {"account_id": self.account_id, "action": self.action, "reason": self.reason}


def to_requests(
    actions: Iterable[Action], mapping: GhlMapping
) -> tuple[list[GhlRequest], list[Skipped]]:
    """Build requests per account: tag changes are batched into one call each."""
    by_account: dict[str, list[Action]] = defaultdict(list)
    for action in actions:
        by_account[action.account_id].append(action)

    requests: list[GhlRequest] = []
    skipped: list[Skipped] = []
    for account_id, account_actions in by_account.items():
        contact_id = mapping.contacts.get(account_id)
        if contact_id is None:
            skipped += [Skipped(account_id, a.type, "no contact mapped") for a in account_actions]
            continue
        contact = f"/contacts/{contact_id}"

        removed = [a.data["tag"] for a in account_actions if a.type == "remove_tag"]
        added = [a.data["tag"] for a in account_actions if a.type == "add_tag"]
        if removed:
            requests.append(GhlRequest(account_id, "DELETE", f"{contact}/tags", {"tags": removed}))
        if added:
            requests.append(GhlRequest(account_id, "POST", f"{contact}/tags", {"tags": added}))

        for action in account_actions:
            if action.type == "set_score":
                if not mapping.score_field_id:
                    skipped.append(Skipped(account_id, action.type, "no score_field_id"))
                    continue
                field_value = {"id": mapping.score_field_id, "field_value": action.data["score"]}
                requests.append(
                    GhlRequest(account_id, "PUT", contact, {"customFields": [field_value]})
                )
            elif action.type == "move_stage":
                request, reason = _stage_request(account_id, action, mapping)
                if request:
                    requests.append(request)
                else:
                    skipped.append(Skipped(account_id, action.type, reason))
            elif action.type == "create_task":
                body = {
                    "title": action.data["title"],
                    "dueDate": action.data["due_at"],
                    "completed": False,
                }
                if mapping.task_assignee:
                    body["assignedTo"] = mapping.task_assignee
                requests.append(GhlRequest(account_id, "POST", f"{contact}/tasks", body))
    return requests, skipped


def _stage_request(
    account_id: str, action: Action, mapping: GhlMapping
) -> tuple[GhlRequest | None, str]:
    stage = action.data.get("to")
    opportunity_id = mapping.opportunities.get(account_id)
    if stage is None:
        return None, "account left all stages"
    if opportunity_id is None:
        return None, "no opportunity mapped"
    if not mapping.pipeline_id:
        return None, "no pipeline_id"
    if stage not in mapping.stage_ids:
        return None, f"no stage id for '{stage}'"
    body = {"pipelineId": mapping.pipeline_id, "pipelineStageId": mapping.stage_ids[stage]}
    return GhlRequest(account_id, "PUT", f"/opportunities/{opportunity_id}", body), ""


Opener = Callable[[urllib.request.Request], Any]


def send(
    requests: Iterable[GhlRequest],
    token: str,
    opener: Opener | None = None,
    base_url: str = BASE_URL,
) -> list[dict[str, Any]]:
    """Send requests in order and return one result per request.

    A failed request is recorded and the rest still run, so one bad contact does
    not block the others.
    """
    opener = opener or (lambda req: urllib.request.urlopen(req, timeout=30))
    results = []
    for request in requests:
        http_request = urllib.request.Request(
            base_url + request.path,
            data=json.dumps(request.body).encode(),
            method=request.method,
            headers={
                "Authorization": f"Bearer {token}",
                "Version": API_VERSION,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        try:
            with opener(http_request) as response:
                results.append({**request.to_dict(), "status": response.status})
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")[:500]
            results.append({**request.to_dict(), "status": exc.code, "error": detail})
        except urllib.error.URLError as exc:
            results.append({**request.to_dict(), "status": None, "error": str(exc.reason)})
    return results
