"""Deliver planned actions to any HTTP endpoint (n8n, Zapier, Make, your own service).

Each delivery is a JSON POST signed with HMAC-SHA256, so the receiver can check
that it came from you and was not replayed:

    X-Activation-Timestamp: <unix seconds>
    X-Activation-Signature: sha256=<hex of HMAC(secret, "<timestamp>.<raw body>")>

`verify` does the receiving side's check.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from ..actions import Action
from .http import Opener, send_json

SIGNATURE_HEADER = "X-Activation-Signature"
TIMESTAMP_HEADER = "X-Activation-Timestamp"
DEFAULT_BATCH_SIZE = 500
DEFAULT_TOLERANCE_SECONDS = 300


@dataclass(frozen=True)
class Delivery:
    body: bytes
    delivery_id: str
    action_count: int

    def to_dict(self) -> dict[str, Any]:
        return json.loads(self.body)


def build_deliveries(
    actions: Sequence[Action], batch_size: int = DEFAULT_BATCH_SIZE
) -> list[Delivery]:
    """Split actions into batches. Each batch gets a stable id for de-duplication."""
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")
    chunks = [list(actions[i : i + batch_size]) for i in range(0, len(actions), batch_size)]
    deliveries = []
    for index, chunk in enumerate(chunks, start=1):
        payload_actions = [a.to_dict() for a in chunk]
        canonical = json.dumps(payload_actions, sort_keys=True, separators=(",", ":")).encode()
        delivery_id = hashlib.sha256(canonical).hexdigest()[:32]
        body = {
            "delivery_id": delivery_id,
            "batch": index,
            "batches": len(chunks),
            "actions": payload_actions,
        }
        deliveries.append(Delivery(json.dumps(body).encode(), delivery_id, len(chunk)))
    return deliveries


def sign(secret: str, body: bytes, timestamp: int) -> str:
    message = str(timestamp).encode() + b"." + body
    return "sha256=" + hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def verify(
    secret: str,
    body: bytes,
    signature: str,
    timestamp: str | int,
    tolerance_seconds: int = DEFAULT_TOLERANCE_SECONDS,
    now: float | None = None,
) -> bool:
    """Check a delivery's signature and that its timestamp is recent."""
    try:
        sent_at = int(timestamp)
    except (TypeError, ValueError):
        return False
    current = time.time() if now is None else now
    if abs(current - sent_at) > tolerance_seconds:
        return False
    return hmac.compare_digest(sign(secret, body, sent_at), signature)


def send(
    deliveries: Iterable[Delivery],
    url: str,
    secret: str,
    opener: Opener | None = None,
    clock: Any = time.time,
) -> list[dict[str, Any]]:
    """POST each delivery. A failure is recorded and the remaining batches still go out."""
    results = []
    for delivery in deliveries:
        timestamp = int(clock())
        headers = {
            TIMESTAMP_HEADER: str(timestamp),
            SIGNATURE_HEADER: sign(secret, delivery.body, timestamp),
            "Idempotency-Key": delivery.delivery_id,
        }
        response = send_json("POST", url, None, headers, opener, raw=delivery.body)
        result = {
            "delivery_id": delivery.delivery_id,
            "actions": delivery.action_count,
            "status": response.status,
        }
        if response.error is not None:
            result["error"] = response.error
        results.append(result)
    return results
