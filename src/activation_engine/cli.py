"""Command line interface: `activation-engine score | plan | ghl`."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from . import __version__
from .actions import Action, load_state, plan, save_state
from .adapters import ghl, hubspot, webhook
from .config import ConfigError, load_config
from .engine import AccountState, evaluate
from .events import EventError, load_events, parse_timestamp


def _as_of(value: str | None) -> datetime:
    return parse_timestamp(value) if value else datetime.now(UTC)


def _table(states: dict[str, AccountState], stage_order: list[str]) -> str:
    headers = ("account", "stage", "tier", "score", "signals")
    rows = [
        (
            s.account_id,
            s.stage or "-",
            s.tier or "-",
            f"{s.score:.1f}",
            ", ".join(s.signals) or "-",
        )
        for s in states.values()
    ]
    widths = [max(len(str(c)) for c in col) for col in zip(headers, *rows, strict=False)]
    line = "  ".join(f"{{:<{w}}}" for w in widths)
    out = [line.format(*headers), line.format(*("-" * w for w in widths))]
    out += [line.format(*row) for row in rows]

    counts = Counter(s.stage for s in states.values())
    out.append("")
    out.append("Accounts by stage:")
    for stage in stage_order:
        if counts[stage]:
            out.append(f"  {stage:<{max(map(len, stage_order))}}  {counts[stage]}")
    if counts[None]:
        out.append(f"  (no stage)  {counts[None]}")
    return "\n".join(out)


def cmd_score(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    states = evaluate(load_events(args.events), config, _as_of(args.as_of))
    if args.json:
        print(json.dumps([s.to_dict() for s in states.values()], indent=2))
    else:
        print(_table(states, config.stage_names))
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    as_of = _as_of(args.as_of)
    current = evaluate(load_events(args.events), config, as_of)
    previous, previous_as_of = load_state(args.state)
    if previous_as_of and as_of < previous_as_of:
        print(
            f"error: --as-of {as_of.isoformat()} is before the saved state "
            f"({previous_as_of.isoformat()})",
            file=sys.stderr,
        )
        return 2

    if args.baseline:
        actions: list[Action] = []
        to_save = {k: replace(v, synced_score=v.score) for k, v in current.items()}
    else:
        actions, to_save = plan(previous, current, config, as_of)
    print(json.dumps([a.to_dict() for a in actions], indent=2))
    if not args.dry_run:
        save_state(args.state, to_save, as_of)
    summary = Counter(a.type for a in actions)
    detail = ", ".join(f"{n} {t}" for t, n in sorted(summary.items())) or "no changes"
    print(f"{len(current)} accounts, {detail}", file=sys.stderr)
    return 0


def _load_actions(source: str) -> list[Action]:
    raw = sys.stdin.read() if source == "-" else Path(source).read_text(encoding="utf-8")
    return [Action.from_dict(a) for a in json.loads(raw)]


def _token(name: str, purpose: str) -> str | None:
    token = os.environ.get(name)
    if not token:
        print(f"error: set {name} to {purpose} to use --send", file=sys.stderr)
    return token


def _report(results: list[dict], skipped: list) -> int:
    print(json.dumps({"results": results, "skipped": [s.to_dict() for s in skipped]}, indent=2))
    failed = [r for r in results if "error" in r or not r.get("status") or r["status"] >= 400]
    return 1 if failed else 0


def _preview(requests: list, skipped: list) -> int:
    payload = {
        "requests": [r.to_dict() for r in requests],
        "skipped": [s.to_dict() for s in skipped],
    }
    print(json.dumps(payload, indent=2))
    return 0


def cmd_ghl(args: argparse.Namespace) -> int:
    requests, skipped = ghl.to_requests(
        _load_actions(args.actions), ghl.GhlMapping.load(args.mapping)
    )
    if not args.send:
        return _preview(requests, skipped)
    token = _token("GHL_TOKEN", "a Private Integration token")
    if not token:
        return 2
    return _report(ghl.send(requests, token), skipped)


def cmd_hubspot(args: argparse.Namespace) -> int:
    requests, skipped = hubspot.to_requests(
        _load_actions(args.actions), hubspot.HubSpotMapping.load(args.mapping)
    )
    if not args.send:
        return _preview(requests, skipped)
    token = _token("HUBSPOT_TOKEN", "a private app access token")
    if not token:
        return 2
    return _report(hubspot.send(requests, token), skipped)


def cmd_webhook(args: argparse.Namespace) -> int:
    deliveries = webhook.build_deliveries(_load_actions(args.actions), args.batch_size)
    if not args.send:
        print(json.dumps([d.to_dict() for d in deliveries], indent=2))
        return 0
    if not args.url:
        print("error: --url is required with --send", file=sys.stderr)
        return 2
    secret = _token("ACTIVATION_WEBHOOK_SECRET", "the shared signing secret")
    if not secret:
        return 2
    return _report(webhook.send(deliveries, args.url, secret), [])


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="activation-engine",
        description="Turn product events into lifecycle stages, scores and CRM actions.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("events", help="events file (.jsonl or .csv)")
        p.add_argument("-c", "--config", required=True, help="engine config (.toml)")
        p.add_argument("--as-of", help="evaluate at this ISO 8601 time (default: now)")

    score = sub.add_parser("score", help="show each account's stage, tier and score")
    common(score)
    score.add_argument("--json", action="store_true", help="print JSON instead of a table")
    score.set_defaults(func=cmd_score)

    plan_p = sub.add_parser("plan", help="list CRM actions since the last saved state")
    common(plan_p)
    plan_p.add_argument("-s", "--state", required=True, help="state file to compare and update")
    plan_p.add_argument(
        "--baseline",
        action="store_true",
        help="save the current state without emitting actions (use on the first run)",
    )
    plan_p.add_argument("--dry-run", action="store_true", help="do not update the state file")
    plan_p.set_defaults(func=cmd_plan)

    ghl_p = sub.add_parser("ghl", help="turn actions into GoHighLevel API requests")
    ghl_p.add_argument("actions", help="actions JSON from `plan` ('-' for stdin)")
    ghl_p.add_argument("-m", "--mapping", required=True, help="GoHighLevel mapping (.json)")
    ghl_p.add_argument("--send", action="store_true", help="send the requests (needs GHL_TOKEN)")
    ghl_p.set_defaults(func=cmd_ghl)

    hs_p = sub.add_parser("hubspot", help="turn actions into HubSpot batch requests")
    hs_p.add_argument("actions", help="actions JSON from `plan` ('-' for stdin)")
    hs_p.add_argument("-m", "--mapping", required=True, help="HubSpot mapping (.json)")
    hs_p.add_argument("--send", action="store_true", help="send the requests (needs HUBSPOT_TOKEN)")
    hs_p.set_defaults(func=cmd_hubspot)

    hook_p = sub.add_parser("webhook", help="deliver actions to an HTTP endpoint, signed")
    hook_p.add_argument("actions", help="actions JSON from `plan` ('-' for stdin)")
    hook_p.add_argument("--url", help="endpoint that receives the deliveries")
    hook_p.add_argument(
        "--batch-size", type=int, default=webhook.DEFAULT_BATCH_SIZE, help="actions per delivery"
    )
    hook_p.add_argument(
        "--send", action="store_true", help="send the deliveries (needs ACTIVATION_WEBHOOK_SECRET)"
    )
    hook_p.set_defaults(func=cmd_webhook)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (ConfigError, EventError, OSError, ValueError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
