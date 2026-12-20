from __future__ import annotations

import io
import json
import urllib.error

import pytest

from activation_engine.actions import Action
from activation_engine.adapters.hubspot import HubSpotMapping, send, to_requests

MAPPING = HubSpotMapping(
    records={"a": "101", "b": "102"},
    object_type="companies",
    properties={
        "stage": "activation_stage",
        "tier": "activation_tier",
        "signals": "activation_signals",
        "score": "activation_score",
    },
    stage_values={"Customer": "customer"},
    task_owner_id="9001",
)


def test_property_changes_become_one_batch_update():
    actions = [
        Action("move_stage", "a", {"from": "Activated", "to": "Customer"}),
        Action("set_tier", "a", {"from": "Warm", "to": "Hot"}),
        Action("set_signals", "a", {"signals": ["inactive", "stalled"]}),
        Action("add_tag", "a", {"tag": "Stage: Customer"}),
        Action("set_score", "a", {"score": 88.5}),
        Action("set_tier", "b", {"from": "Hot", "to": None}),
    ]
    requests, skipped = to_requests(actions, MAPPING)
    assert skipped == []
    assert [r.to_dict() for r in requests] == [
        {
            "method": "POST",
            "path": "/crm/objects/2026-09/companies/batch/update",
            "account_ids": ["a", "b"],
            "body": {
                "inputs": [
                    {
                        "id": "101",
                        "properties": {
                            "activation_stage": "customer",
                            "activation_tier": "Hot",
                            "activation_signals": "inactive;stalled",
                            "activation_score": "88.5",
                        },
                    },
                    {"id": "102", "properties": {"activation_tier": ""}},
                ]
            },
        }
    ]


def test_tasks_are_created_and_associated():
    mapping = HubSpotMapping(records={"a": "101"}, object_type="contacts", api_version="2026-03")
    action = Action("create_task", "a", {"title": "Call", "due_at": "2026-01-02T00:00:00+00:00"})
    requests, skipped = to_requests([action], mapping)
    assert skipped == []
    assert requests[0].path == "/crm/objects/2026-03/tasks/batch/create"
    assert requests[0].body == {
        "inputs": [
            {
                "properties": {
                    "hs_task_subject": "Call",
                    "hs_timestamp": "2026-01-02T00:00:00+00:00",
                    "hs_task_status": "NOT_STARTED",
                },
                "associations": [
                    {
                        "to": {"id": "101"},
                        "types": [
                            {"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": 204}
                        ],
                    }
                ],
            }
        ]
    }


def test_task_owner_and_company_association():
    action = Action("create_task", "a", {"title": "Call", "due_at": "2026-01-02T00:00:00+00:00"})
    (request,), _ = to_requests([action], MAPPING)
    task = request.body["inputs"][0]
    assert task["properties"]["hubspot_owner_id"] == "9001"
    assert task["associations"][0]["types"][0]["associationTypeId"] == 192


def test_deal_stage_moves():
    mapping = HubSpotMapping(
        records={"a": "101", "b": "102", "c": "103"},
        deals={"a": "501", "c": "503"},
        deal_pipeline_id="default",
        deal_stage_ids={"Customer": "closedwon"},
    )
    actions = [
        Action("move_stage", "a", {"from": "Activated", "to": "Customer"}),
        Action("move_stage", "b", {"from": "Activated", "to": "Customer"}),
        Action("move_stage", "c", {"from": None, "to": "Activated"}),
    ]
    requests, skipped = to_requests(actions, mapping)
    assert [r.to_dict() for r in requests] == [
        {
            "method": "POST",
            "path": "/crm/objects/2026-09/deals/batch/update",
            "account_ids": ["a"],
            "body": {
                "inputs": [
                    {"id": "501", "properties": {"pipeline": "default", "dealstage": "closedwon"}}
                ]
            },
        }
    ]
    assert [(s.account_id, s.reason) for s in skipped] == [
        ("b", "no deal mapped"),
        ("c", "no deal stage id for 'Activated'"),
    ]


def test_unmapped_records_and_properties_are_skipped():
    mapping = HubSpotMapping(records={"a": "101"}, properties={"score": "activation_score"})
    actions = [
        Action("set_score", "nobody", {"score": 1}),
        Action("set_tier", "a", {"from": None, "to": "Hot"}),
        Action("move_stage", "a", {"from": None, "to": "Customer"}),
        Action("remove_tag", "a", {"tag": "x"}),
    ]
    requests, skipped = to_requests(actions, mapping)
    assert requests == []
    assert [(s.account_id, s.action, s.reason) for s in skipped] == [
        ("nobody", "set_score", "no record mapped"),
        ("a", "set_tier", "no 'tier' property mapped"),
        ("a", "move_stage", "no 'stage' property mapped"),
    ]


def test_updates_are_split_into_batches_of_100():
    records = {f"acct_{i}": str(i) for i in range(250)}
    mapping = HubSpotMapping(records=records, properties={"score": "activation_score"})
    actions = [Action("set_score", account, {"score": 1}) for account in records]
    requests, _ = to_requests(actions, mapping)
    assert [len(r.body["inputs"]) for r in requests] == [100, 100, 50]


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"records": {}, "object_type": "deals"}, "object_type"),
        ({"records": {}, "properties": {"lifecycle": "x"}}, "unknown keys"),
    ],
)
def test_mapping_validation(data, message):
    with pytest.raises(ValueError, match=message):
        HubSpotMapping.from_dict(data)


class FakeResponse:
    def __init__(self, status, body=b"{}"):
        self.status = status
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_send_reports_partial_success_and_errors():
    calls = []

    def opener(request):
        calls.append(request)
        if len(calls) == 1:
            return FakeResponse(207, b'{"status":"COMPLETE","errors":[{"message":"bad id"}]}')
        raise urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, io.BytesIO(b"nope"))

    mapping = HubSpotMapping(records={"a": "101"}, properties={"score": "s"})
    requests, _ = to_requests([Action("set_score", "a", {"score": 1})], mapping)
    results = send(requests * 2, "pat-token", opener=opener, base_url="https://example.test")
    assert [r["status"] for r in results] == [207, 401]
    assert "bad id" in results[0]["error"]
    assert results[1]["error"] == "nope"
    assert calls[0].get_header("Authorization") == "Bearer pat-token"
    assert calls[0].full_url == "https://example.test/crm/objects/2026-09/companies/batch/update"
    assert json.loads(calls[0].data) == requests[0].body
