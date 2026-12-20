from __future__ import annotations

import json
import urllib.error

import pytest

from activation_engine.actions import Action
from activation_engine.adapters.webhook import (
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    build_deliveries,
    send,
    sign,
    verify,
)

ACTIONS = [Action("add_tag", f"acct_{i}", {"tag": "Tier: Hot"}) for i in range(5)]


def test_batches_and_payload_shape():
    deliveries = build_deliveries(ACTIONS, batch_size=2)
    assert [d.action_count for d in deliveries] == [2, 2, 1]
    first = deliveries[0].to_dict()
    assert first["batch"] == 1
    assert first["batches"] == 3
    assert first["delivery_id"] == deliveries[0].delivery_id
    assert first["actions"][0] == {"type": "add_tag", "account_id": "acct_0", "tag": "Tier: Hot"}


def test_delivery_ids_are_stable_and_distinct():
    again = build_deliveries(ACTIONS, batch_size=2)
    ids = [d.delivery_id for d in build_deliveries(ACTIONS, batch_size=2)]
    assert ids == [d.delivery_id for d in again]
    assert len(set(ids)) == 3


def test_no_actions_means_no_deliveries():
    assert build_deliveries([]) == []


def test_batch_size_must_be_positive():
    with pytest.raises(ValueError):
        build_deliveries(ACTIONS, batch_size=0)


def test_sign_and_verify():
    body = b'{"actions":[]}'
    signature = sign("s3cret", body, 1_700_000_000)
    assert signature.startswith("sha256=")
    assert verify("s3cret", body, signature, "1700000000", now=1_700_000_100)
    assert not verify("wrong", body, signature, 1_700_000_000, now=1_700_000_100)
    assert not verify("s3cret", body + b" ", signature, 1_700_000_000, now=1_700_000_100)
    assert not verify("s3cret", body, signature, 1_700_000_000, now=1_700_001_000)
    assert not verify("s3cret", body, signature, "not-a-number")


class FakeResponse:
    status = 202

    def read(self):
        return b""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_send_signs_each_delivery_and_continues_after_failure():
    seen = []

    def opener(request):
        seen.append(request)
        if len(seen) == 2:
            raise urllib.error.URLError("connection refused")
        return FakeResponse()

    deliveries = build_deliveries(ACTIONS, batch_size=2)
    results = send(
        deliveries, "https://hooks.example.test/in", "s3cret", opener, clock=lambda: 1_700_000_000
    )

    assert [r["status"] for r in results] == [202, None, 202]
    assert results[1]["error"] == "connection refused"
    request = seen[0]
    assert request.get_method() == "POST"
    assert request.data == deliveries[0].body
    timestamp = request.get_header(TIMESTAMP_HEADER.capitalize())
    signature = request.get_header(SIGNATURE_HEADER.capitalize())
    assert timestamp == "1700000000"
    assert verify("s3cret", request.data, signature, timestamp, now=1_700_000_000)
    assert request.get_header("Idempotency-key") == deliveries[0].delivery_id
    assert json.loads(request.data)["actions"][0]["account_id"] == "acct_0"
