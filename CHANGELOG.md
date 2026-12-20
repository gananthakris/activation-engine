# Changelog

## 0.2.0

- **HubSpot adapter** (`activation-engine hubspot`):
  - writes stage, tier, signals and score to company or contact properties, in batches of 100
  - can optionally move deals through a pipeline
  - creates tasks associated with the record
  - reports partial batch failures (HTTP 207)
- **Signed webhook adapter** (`activation-engine webhook`):
  - batched JSON deliveries signed with HMAC-SHA256
  - timestamp header against replays, and a content-derived idempotency key
  - `verify()` helper for receivers
- **Planner:** new `set_tier` and `set_signals` actions, so CRMs that store state in properties don't have to parse tags.
- **GoHighLevel adapter:** now uses the shared HTTP helper. Its behavior is unchanged.

## 0.1.0

- First release:
  - engine with milestone and habit scoring, half-life decay, override stages, and stalled and inactive signals
  - idempotent planner with a score change threshold
  - GoHighLevel adapter
  - CLI and example data
