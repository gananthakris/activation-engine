# activation-engine

Turn raw product events into **lifecycle stages, activation scores and CRM actions** for product-led SaaS.

You describe your funnel once in a small TOML file. The engine replays each account's events and works out its stage, score, tier and risk signals. It then plans only the CRM changes since the last run: stage moves, tag swaps, score updates and tasks for your team. A GoHighLevel adapter turns that plan into API v2 requests, and the plan itself is plain JSON that any CRM can consume.

No runtime dependencies. Python 3.11+.

```
product events ──► engine ──► account state ──► diff vs last run ──► actions ──► CRM adapter
 (JSONL / CSV)      (config.toml)   (state.json)                          (JSON)     (GoHighLevel)
```

## Why

In most product-led companies, lifecycle logic lives inside CRM workflows: one workflow per event tag, scores added in a dozen places, stage moves that depend on the order in which webhooks arrived. It's hard to review, impossible to test, and nobody can say why an account is in the stage it's in.

activation-engine moves that logic into one versioned file with tests, and leaves the CRM to do what it's good at: sending emails, assigning owners and running sequences.

## Quickstart

```bash
git clone https://github.com/gananthakris/activation-engine
cd activation-engine
pip install -e .

activation-engine score examples/events.jsonl -c examples/config.toml --as-of 2026-12-15
```

The example data is 40 made-up accounts of a self-serve analytics product (see [`examples/generate_events.py`](examples/generate_events.py)).

```
account   stage              tier     score  signals
--------  -----------------  -------  -----  -----------------
acct_021  First Value        Cold     17.6   inactive, stalled
acct_022  Team Adoption      Warming  37.8   inactive
acct_027  Product Qualified  Hot      76.0   -
acct_031  Customer           Hot      96.4   -
acct_034  Churned            Warming  30.4   -
acct_040  Signed Up          Cold     22.7   stalled
...

Accounts by stage:
  Signed Up          8
  Connected          7
  First Value        10
  Team Adoption      5
  Product Qualified  1
  Customer           6
  Churned            3
```

### Plan CRM changes between runs

```bash
# First run: record where every account is today, without touching the CRM.
activation-engine plan examples/events.jsonl -c examples/config.toml -s state.json \
  --as-of 2026-12-08 --baseline

# Every later run: only what changed since the last one.
activation-engine plan examples/events.jsonl -c examples/config.toml -s state.json \
  --as-of 2026-12-15 > actions.json
# 40 accounts, 23 add_tag, 2 create_task, 9 move_stage, 9 remove_tag, 21 set_score
```

```json
[
  {"type": "move_stage", "account_id": "acct_036", "from": "Customer", "to": "Churned"},
  {"type": "remove_tag", "account_id": "acct_036", "tag": "Stage: Customer"},
  {"type": "remove_tag", "account_id": "acct_036", "tag": "Tier: Engaged"},
  {"type": "add_tag", "account_id": "acct_036", "tag": "Stage: Churned"},
  {"type": "add_tag", "account_id": "acct_036", "tag": "Tier: Cold"},
  {"type": "set_score", "account_id": "acct_036", "score": 6.2},
  {"type": "create_task", "account_id": "acct_036",
   "title": "CS: ask acct_036 why they canceled",
   "due_at": "2026-12-17T00:00:00+00:00", "reason": "stage:Churned"}
]
```

Running `plan` again with the same data prints `no changes`, so it's safe to run on a schedule.

### Send the plan to GoHighLevel

```bash
activation-engine ghl actions.json -m examples/ghl_mapping.json          # print requests for review
GHL_TOKEN=... activation-engine ghl actions.json -m mapping.json --send  # send them
```

```json
{"account_id": "acct_036", "method": "POST", "path": "/contacts/ct_example_036/tags",
 "body": {"tags": ["Stage: Churned", "Tier: Cold"]}}
```

## Configuration

See [`examples/config.toml`](examples/config.toml) for a complete, commented example.

```toml
[engine]
half_life_days = 30          # points lose half their weight every 30 days (omit for no decay)
inactive_after_days = 14     # raise the "inactive" signal after 14 quiet days
score_floor = 0              # lowest possible score (omit to allow negatives)
score_change_threshold = 5   # only update the CRM score after a 5 point move

[[scoring]]
event = "connected_data_source"
points = 20                  # milestones score once

[[scoring]]
event = "logged_in"
points = 2
repeat = true                # habits score every time...
max_count = 10               # ...up to a cap

[[stages]]
name = "First Value"
requires = ["connected_data_source", "created_dashboard"]
stalled_after_days = 10      # raise the "stalled" signal after 10 days in this stage

[[stages]]
name = "Product Qualified"
requires = ["created_dashboard", "invited_teammate"]
min_score = 75

[[override_stages]]
name = "Churned"
event = "subscription_canceled"
cleared_by = ["subscription_started"]

[[tiers]]
name = "Hot"
min_score = 75

[[tasks]]
when = "stage:Product Qualified"   # or tier:<name>, signal:stalled, signal:inactive
title = "Sales: reach out to {account_id}, product-qualified at score {score}"
due_in_days = 1
```

Events are JSON Lines or CSV with `account_id`, `event` and an ISO 8601 `timestamp`. Timestamps without a timezone are read as UTC.

## How it decides

- **Stage:** the *last* stage in config order whose required events have happened and whose `min_score` is met. Stages don't have to be strictly nested, so an account that pays before inviting teammates is still a Customer.
- **Override stages** (such as Churned) win while their event is more recent than every `cleared_by` event. When the account resubscribes, it falls back into the normal stages.
- **Decay:** each event's points halve every `half_life_days`. A score-gated stage can therefore be lost through inactivity. In the example data, two accounts fall out of Product Qualified this way, which is a signal sales should see.
- **Milestones vs habits:** a milestone counts once (from its first occurrence). A habit (`repeat = true`) counts each occurrence up to `max_count`, so a heavy user can't log their way to Hot.
- **Signals:** `stalled` (too long in a stage that has `stalled_after_days`) and `inactive` (no events of any kind for `inactive_after_days`).
- **Planning, not syncing:** `plan` compares the new state with the saved one and emits only the difference. Tasks fire once, when their condition starts. Accounts with no events in this run are left alone, rather than read as "remove everything".
- **Quiet score updates:** the state remembers the last score sent to the CRM. Decay changes scores a little every day, so a new score is sent only once it has moved by `score_change_threshold`.

## GoHighLevel mapping

[`examples/ghl_mapping.json`](examples/ghl_mapping.json) maps engine accounts and stages to GoHighLevel records:

| Key | Used for |
|---|---|
| `contacts` | account id to contact id (required for every action) |
| `opportunities` | account id to opportunity id (for stage moves) |
| `pipeline_id`, `stage_ids` | pipeline and stage ids, by stage name |
| `score_field_id` | the custom field that holds the score |
| `task_assignee` | user id for created tasks (optional) |

Each action becomes one request per account and kind:
- tags: `POST` and `DELETE /contacts/{id}/tags`, which add or remove tags without replacing the contact's others
- score: `PUT /contacts/{id}` with `customFields`
- stage moves: `PUT /opportunities/{id}`
- tasks: `POST /contacts/{id}/tasks`

Anything that can't be mapped is listed under `skipped` with the reason. With `--send`, each request runs on its own, so one bad contact doesn't block the rest. The command exits non-zero if any request failed.

## Use it from Python

```python
from activation_engine import evaluate, load_config, load_events, plan

config = load_config("config.toml")
states = evaluate(load_events("events.jsonl"), config)
actions, new_state = plan(previous_state, states, config, as_of)
```

## Development

```bash
uv venv && uv pip install -e . pytest ruff
pytest
ruff check . && ruff format --check .
python examples/generate_events.py   # regenerate the example data
```

## Roadmap

- HubSpot and webhook adapters
- Read events straight from a warehouse table or Segment export
- Per-stage time-in-stage reporting for funnel analysis

## License

MIT
