# activation-engine

Turn raw product events into **lifecycle stages, activation scores and CRM actions** for product-led SaaS.

You describe your funnel once in a small TOML file. The engine replays each account's events and works out its stage, score, tier and risk signals. It then plans only the CRM changes since the last run: stage moves, tier and signal changes, tag swaps, score updates and tasks for your team. Adapters turn that plan into **HubSpot** or **GoHighLevel** API requests, or deliver it as signed **webhooks** to n8n, Zapier, Make or your own service.

No runtime dependencies. Python 3.11+.

```
product events ──► engine ──► account state ──► diff vs last run ──► actions ──► CRM adapter
 (JSONL / CSV)      (config.toml)   (state.json)                          (JSON)     (HubSpot, GoHighLevel,
                                                                                         signed webhooks)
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
# 40 accounts, 23 add_tag, 2 create_task, 9 move_stage, 9 remove_tag, 21 set_score,
#   6 set_signals, 8 set_tier
```

```json
[
  {"type": "move_stage", "account_id": "acct_036", "from": "Customer", "to": "Churned"},
  {"type": "set_tier", "account_id": "acct_036", "from": "Engaged", "to": "Cold"},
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

### Send the plan to HubSpot

```bash
activation-engine hubspot actions.json -m examples/hubspot_mapping.json            # print requests
HUBSPOT_TOKEN=... activation-engine hubspot actions.json -m mapping.json --send    # send them
```

```json
{"method": "POST", "path": "/crm/objects/2026-09/companies/batch/update",
 "account_ids": ["acct_036", "..."],
 "body": {"inputs": [{"id": "1000036", "properties": {
   "activation_stage": "churned", "activation_tier": "Cold", "activation_score": "6.2"}}]}}
```

### Deliver the plan as signed webhooks

```bash
activation-engine webhook actions.json                       # print the deliveries
ACTIVATION_WEBHOOK_SECRET=... activation-engine webhook actions.json \
  --url https://your-n8n-host/webhook/activation --send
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
- **Actions:** `move_stage`, `set_tier`, `set_signals`, `add_tag` / `remove_tag`, `set_score` and `create_task`. Tag actions express the same changes for CRMs that work with tags (GoHighLevel). Property-based CRMs (HubSpot) use the stage, tier and signal actions instead.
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

## HubSpot mapping

HubSpot has no tags, so the HubSpot adapter writes stage, tier, signals and score to properties you create on the company (or contact) object. [`examples/hubspot_mapping.json`](examples/hubspot_mapping.json) shows every key:

| Key | Used for |
|---|---|
| `object_type` | `companies` (default) or `contacts`: where each account lives |
| `records` | account id to HubSpot record id |
| `properties` | property names for `stage`, `tier`, `signals` and `score` (map only the ones you want) |
| `stage_values` | stage name to the property's internal option value, e.g. `"Product Qualified": "product_qualified"` |
| `deals`, `deal_pipeline_id`, `deal_stage_ids` | optional: also move an account's deal through a pipeline |
| `task_owner_id` | owner for created tasks (optional) |
| `api_version` | CRM objects API version, default `2026-09` |

- **Record updates:** all of an account's property changes go out as one input. Inputs are sent in batches of up to 100 through `POST /crm/objects/{version}/{object_type}/batch/update`.
- **Signals:** written as a semicolon-separated list, which is how HubSpot stores multiple-checkbox values.
- **Tasks:** created through `POST /crm/objects/{version}/tasks/batch/create`. Each task is associated with its record using HubSpot's built-in association types (192 for company, 204 for contact).
- **Partial failures:** a `207` response means some inputs in the batch failed. It is reported as a failure, with HubSpot's error details, so it's never silently lost.

The private app token needs write access to the object you update (for example `crm.objects.companies.write`) and `crm.objects.contacts.write` for tasks, which is the scope HubSpot's spec lists for task creation.

## Webhooks

`webhook` sends the actions as JSON to any endpoint, in batches (default 500 actions):

```json
{"delivery_id": "138998f03dd50674b7e81a2ae123a873", "batch": 1, "batches": 1,
 "actions": [{"type": "move_stage", "account_id": "acct_036", "from": "Customer", "to": "Churned"}]}
```

Each delivery is signed, so the receiver can reject forged or replayed requests:

```
X-Activation-Timestamp: 1765756800
X-Activation-Signature: sha256=<hex HMAC-SHA256 of "<timestamp>.<raw body>" with your secret>
Idempotency-Key: <delivery_id>
```

`delivery_id` is derived from the batch's content, so a retried delivery has the same id and the receiver can safely ignore duplicates. To check a signature in Python:

```python
from activation_engine.adapters.webhook import verify

ok = verify(secret, raw_body, headers["X-Activation-Signature"], headers["X-Activation-Timestamp"])
```

In any other language, compute the HMAC over the timestamp, a dot and the **raw** request body (not re-serialized JSON), compare in constant time, and reject timestamps older than a few minutes.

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

- Read events straight from a warehouse table or Segment export
- Salesforce adapter
- Per-stage time-in-stage reporting for funnel analysis

## License

MIT
