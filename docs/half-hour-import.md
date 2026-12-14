# Half-hour electricity import data — 1.8.0.post1

This fork release combines upstream v1.8.0 (`c9b8916e58280a483afb7a87bee1aacd775a4b5f`) with the fork's selectable half-hour storage feature. Credit for the integration and supplier API implementation remains with Callum Everatt and contributors. Fork-specific code and tests were developed with OpenAI Codex assistance under the maintainer's direction; automated results were reviewed, but not every implementation detail was independently reviewed.

## Storage modes

| Mode | Hourly recorder writes | Interval database |
| --- | --- | --- |
| Hourly only | Yes | Disabled |
| Half-hour only | No | Enabled |
| Both | Yes | Enabled |

Existing installations default to Hourly only unless they already have an explicit fork storage selection. New setups also default to Hourly only. EV, tariff, Previous Day, Readings Up To and Readings Stale sensors remain available in every mode. Recorder remains an integration dependency, but Half-hour only consumption imports do not read or write recorder statistics.

The interval database is stored under Home Assistant's `.storage` directory. In 1.8.0.post1, its name includes the config-entry ID and a truncated one-way SHA-256 account fingerprint. It contains usage data, not authentication credentials. The prior entry-only filename is retained but is not reused or automatically deleted. Removing the integration also leaves its interval database on disk. Include the active database in private Home Assistant backups; do not commit it or supplier exports to Git.

The initial import independently backfills the supplier's 730-day window, even when recorder already contains hourly data. Rows are upserted by fuel, property, UTC start and UTC end, so repeated imports do not duplicate usage. Each row stores interval kWh and E.ON's VAT-inclusive supplier usage cost in GBP, excluding standing charge. Missing cost stays null and is never estimated from a tariff or dispatch. Zero kWh has no effective p/kWh. Recent imports reconcile an overlap; administrators can refresh one selected day with the date query below. Stored rows absent from a later supplier response are retained rather than treated as deletions.

DST days are indexed by UTC boundaries. Local interval labels retain their UTC offsets, so the two autumn 01:00 periods are distinct. A local spring-forward day has 46 half-hours; an autumn fall-back day has 50.

## Date query

An authenticated Home Assistant WebSocket client can request one HA-local calendar day:

```javascript
const result = await hass.callWS({
  type: "eon_next_home/electricity_intervals",
  config_entry_id: "<loaded integration entry ID>",
  date: "2026-12-08",
  refresh: false
});
```

`refresh: false` reads the local store only. The query is disabled in Hourly only mode, even if an older interval database is retained. `refresh: true` also fetches the selected day from E.ON under the import lock; it requires an HA administrator and never writes hourly statistics. Do not run refresh on every date change or page redraw.

| Field | Meaning |
| --- | --- |
| `intervals` | Returned rows with property ID, UTC `start`/`end`, offset-bearing `local_start`/`local_end`, `kwh`, supplier `cost`, `cost_status` and `effective_p_per_kwh` |
| `expected_intervals_per_property` | 46, 48 or 50 for the selected date in HA's configured timezone |
| `missing_intervals` | Missing UTC starts for each property represented by rows that day |
| `property_coverage_known` | False: E.ON does not map account properties to active electricity agreements and historical validity dates |
| `usage_complete` / `cost_complete` | Null (unknown) because account-wide property coverage cannot be established |
| `observed_usage_complete` | Whether returned properties with readings have all expected half-hours; this cannot detect an entirely absent property |
| `observed_cost_complete` | Whether every returned interval has supplier cost; false for no rows or any pending cost |
| `has_readings` | False for an empty day; empty does not mean zero usage |
| `kwh` | Sum of returned rows; null for no readings and potentially partial |
| `known_cost` | Sum of available supplier costs; potentially partial |
| `cost` | Null because account-wide daily cost completeness is unknown |
| `observed_cost` | Sum of returned-row costs only when all returned rows have a cost; otherwise null |
| `pending_cost_count` | Number of returned rows without supplier cost |
| `readings_through` | Latest stored electricity interval end in UTC, possibly beyond the selected day |
| `backfill_complete` | Whether the initial history walk completed, not a promise that E.ON supplied every interval |

For an interval with positive usage and a supplier cost, effective p/kWh is `100 * cost / kwh`. Do not substitute a base tariff or dispatch-plan rate. Sort by UTC, not local clock text. Consumers must treat null completeness as unknown, not false or true.

A custom dashboard card is a separate project and is not installed or edited by this integration. Dashboard clients should use the observed-completeness fields and explain that whole-account coverage is unknown.

## Validation

The merged v1.8.0.post1 code passed **964 tests** in the local WSL environment with 98% combined branch coverage. The fork PR's GitHub pytest, Hassfest, HACS and Ruff workflows also passed on the merged code commit. No live Home Assistant installation or dashboard update is included in this release.
