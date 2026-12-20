from __future__ import annotations

import io
import json
import urllib.error

from activation_engine.actions import Action
from activation_engine.adapters.ghl import GhlMapping, GhlRequest, send, to_requests

MAPPING = GhlMapping(
    contacts={"a": "ct_a", "b": "ct_b"},
    opportunities={"a": "op_a"},
    pipeline_id="pl_1",
    stage_ids={"Connected": "ps_connected"},
    score_field_id="cf_score",
    task_assignee="user_1",
)


def test_tags_are_batched_per_account():
    actions = [
        Action("remove_tag", "a", {"tag": "Stage: Signed Up"}),
        Action("add_tag", "a", {"tag": "Stage: Connected"}),
        Action("add_tag", "a", {"tag": "Tier: Warm"}),
    ]
    requests, skipped = to_requests(actions, MAPPING)
    assert skipped == []
    assert requests == [
        GhlRequest("a", "DELETE", "/contacts/ct_a/tags", {"tags": ["Stage: Signed Up"]}),
        GhlRequest(
            "a", "POST", "/contacts/ct_a/tags", {"tags": ["Stage: Connected", "Tier: Warm"]}
        ),
    ]


def test_score_stage_and_task_requests():
    actions = [
        Action("move_stage", "a", {"from": "Signed Up", "to": "Connected"}),
        Action("set_score", "a", {"score": 42.5}),
        Action("create_task", "a", {"title": "Call", "due_at": "2026-01-02T00:00:00+00:00"}),
    ]
    requests, _ = to_requests(actions, MAPPING)
    assert [r.to_dict() for r in requests] == [
        {
            "account_id": "a",
            "method": "PUT",
            "path": "/opportunities/op_a",
            "body": {"pipelineId": "pl_1", "pipelineStageId": "ps_connected"},
        },
        {
            "account_id": "a",
            "method": "PUT",
            "path": "/contacts/ct_a",
            "body": {"customFields": [{"id": "cf_score", "field_value": 42.5}]},
        },
        {
            "account_id": "a",
            "method": "POST",
            "path": "/contacts/ct_a/tasks",
            "body": {
                "title": "Call",
                "dueDate": "2026-01-02T00:00:00+00:00",
                "completed": False,
                "assignedTo": "user_1",
            },
        },
    ]


def test_skips_are_explained():
    actions = [
        Action("add_tag", "unknown", {"tag": "x"}),
        Action("move_stage", "b", {"from": None, "to": "Connected"}),
        Action("move_stage", "a", {"from": None, "to": "Customer"}),
        Action("move_stage", "a", {"from": "Connected", "to": None}),
    ]
    requests, skipped = to_requests(actions, MAPPING)
    assert requests == []
    assert [(s.account_id, s.reason) for s in skipped] == [
        ("unknown", "no contact mapped"),
        ("b", "no opportunity mapped"),
        ("a", "no stage id for 'Customer'"),
        ("a", "account left all stages"),
    ]


def test_score_skipped_without_field():
    mapping = GhlMapping(contacts={"a": "ct_a"})
    requests, skipped = to_requests([Action("set_score", "a", {"score": 1})], mapping)
    assert requests == []
    assert skipped[0].reason == "no score_field_id"


def test_mapping_from_file(tmp_path):
    path = tmp_path / "mapping.json"
    path.write_text(json.dumps({"contacts": {"a": "ct_a"}, "pipeline_id": "pl"}))
    mapping = GhlMapping.load(path)
    assert mapping.contacts == {"a": "ct_a"}
    assert mapping.pipeline_id == "pl"
    assert mapping.stage_ids == {}


class FakeResponse:
    def __init__(self, status):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_send_sets_headers_and_continues_after_errors():
    seen = []

    def opener(request):
        seen.append(request)
        if request.full_url.endswith("/tags"):
            raise urllib.error.HTTPError(
                request.full_url, 422, "Unprocessable", {}, io.BytesIO(b'{"message":"bad tag"}')
            )
        return FakeResponse(200)

    requests = [
        GhlRequest("a", "POST", "/contacts/ct_a/tags", {"tags": ["x"]}),
        GhlRequest("a", "PUT", "/contacts/ct_a", {"customFields": []}),
    ]
    results = send(requests, "secret-token", opener=opener, base_url="https://example.test")

    assert [r["status"] for r in results] == [422, 200]
    assert "bad tag" in results[0]["error"]
    first = seen[0]
    assert first.full_url == "https://example.test/contacts/ct_a/tags"
    assert first.get_method() == "POST"
    assert first.get_header("Authorization") == "Bearer secret-token"
    assert first.get_header("Version") == "2021-07-28"
    assert json.loads(first.data) == {"tags": ["x"]}


def test_send_records_network_errors():
    def opener(request):
        raise urllib.error.URLError("no route")

    results = send([GhlRequest("a", "PUT", "/contacts/ct_a", {})], "t", opener=opener)
    assert results[0]["status"] is None
    assert results[0]["error"] == "no route"
