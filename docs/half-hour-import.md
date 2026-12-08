# Half-hour electricity import data

This development branch is based on upstream v1.6.0, commit
`cb5a1352486df55e1221a1b773cb4c8af0b680fb`. Credit for the integration and
supplier API implementation remains with Callum Everatt and contributors.
The half-hour changes were developed with OpenAI Codex assistance.

## Storage and import

The integration retains supplier readings in an entry-specific SQLite database
under Home Assistant's `.storage` directory. It is separate from recorder and
contains no authentication credentials. Include it in private HA backups; do
not commit it or supplier exports to Git. Removing the config entry does not
automatically delete this data.

The identity of a row is fuel, property, UTC start and UTC end. Import replaces
the values at that identity, so repeated backfills do not accumulate duplicate
usage. Each row retains kWh and the supplier's VAT-inclusive consumption cost
in GBP, excluding standing charge. A missing cost stays null; it is never
estimated from a tariff or a SMART dispatch. Zero kWh has no effective unit
price, even if the supplier supplies a cost.

Initial import independently backfills the existing 730-day horizon even if
recorder already contains hourly data. Fetching continues to use upstream's
bounded windows, pagination, timeout splitting and pacing. Each batch and its
cursor commit atomically; an interrupted first import resumes. Recent imports
reconcile the existing three-day overlap. With hourly writes disabled, the
overlap is anchored to the latest received reading, so delayed new readings
are not skipped simply because a poll succeeded. Older corrections or pending
costs can be reconciled one selected local day at a time using the query below.
An absent row in a later supplier response is not treated as a deletion: stored
readings are retained. Reconciliation updates rows the supplier actually returns.

No retention purge is performed. `backfill_complete` means the initial query
walk finished, not that the supplier supplied every expected interval or cost.
`readings_through` is the latest stored interval end, not a completeness promise.

## Hourly recorder option

Configure **Write hourly recorder statistics** in the integration options.
It defaults to enabled for compatibility with v1.6.0. Disable it to stop hourly
consumption AND cost writes for electricity and gas. The independent store,
tariff and EV coordinators, Previous Day sensors, Readings Up To and Readings
Stale continue to work. Existing recorder history is retained. Recorder remains
an integration dependency, but the disabled consumption importer does not query
or write recorder. Re-enabling uses upstream's recorder-cursor backfill behavior.

Installing this branch with default options can reconcile older hourly data
while initially populating the new store. Back up/export existing statistics
before migration if an untouched comparison baseline is needed. A versioned
release and deployment procedure must be reviewed before installation.

## Date query

An authenticated HA WebSocket client can request one HA-local calendar day:

```javascript
const result = await hass.callWS({
  type: "eon_next_home/electricity_intervals",
  config_entry_id: "<loaded integration entry ID>",
  date: "2026-12-08",
  refresh: false
});
```

`refresh: false` reads the local store only. `refresh: true` additionally reads
the selected day from the supplier, under the import lock, then updates the
store. Refresh requires an HA administrator and never writes hourly statistics
or changes the E.ON account/EV. Use it explicitly, not on every date change or
automatic frontend redraw. Requests return an error if the account is unloaded,
the date is invalid, or supplier/storage access fails.

The response includes:

| Field | Meaning |
| --- | --- |
| `intervals` | Rows with property identity, UTC `start`/`end`, offset-bearing `local_start`/`local_end`, `kwh`, `cost`, `cost_status`, `effective_p_per_kwh` |
| `readings_through` | Latest stored electricity interval end (UTC), possibly beyond the selected day |
| `expected_intervals_per_property` | 46, 48 or 50 for the selected day in HA's configured timezone |
| `missing_intervals` | Missing UTC starts for each property represented in the selected day's rows |
| `has_readings` | False for an empty day; empty does not mean zero usage |
| `usage_complete` / `cost_complete` | Whether represented properties have every interval, and all those intervals have a cost |
| `kwh` | Sum of returned rows; null for no readings; may be partial |
| `known_cost` | Sum of available supplier costs; may be partial |
| `cost` | Sum of returned costs if every returned row is costed, otherwise null; check completeness flags |
| `pending_cost_count` | Count of returned rows still missing a supplier cost |
| `backfill_complete` | Whether the initial history walk completed |

Effective p/kWh is `100 * cost / kwh` only when cost exists and usage is positive.
Do not substitute base tariff or dispatch-plan prices. Labels on the repeated
autumn hour must retain GMT/BST or UTC offsets; sorting is by UTC, not local
clock text. Multi-property responses must be filtered or grouped explicitly.
A property with no readings that day cannot be inferred from that day's rows.

## Proposed custom dashboard tab

Add a dedicated **Supplier import** tab to an existing custom dashboard only
after separately approved dashboard editing. Use a small custom card calling
the query above; native history/statistics cards cannot read this store.
No built-in Energy source changes are required.

The card should contain a date picker (HA-local calendar date), previous/next
day controls and an explicit administrator-only **Refresh supplier data**
button. Show selected date, supplier readings-through date and offset, backfill
status, gap count and pending-cost count above a table:

| Local interval | Import kWh | Effective p/kWh | Supplier usage cost |
| --- | ---: | ---: | ---: |
| Offset-bearing start–end | Three decimals for display | Two decimals, or em dash at zero usage | GBP, or Pending |

Keep original precision in calculations. Show missing intervals as Missing,
not zero; show an empty day as No supplier readings. Suppress full-day totals
when completeness flags are false, while optionally showing labelled partial
usage/known cost. Do not fetch future selected days automatically. Handle
loading, unavailable integration, read errors and rapid date changes so an old
response cannot overwrite a newly selected date. Query once on selection and
after an explicit refresh; do not place all history in sensor attributes.

## Migration review gate

No recorder deletion is part of this implementation. Before any cleanup can
be proposed:

1. Preserve the original two electricity hourly series with exact statistic
   IDs, row counts and a private export/backup. Capture current installed
   version, entry identity and existing dashboard references.
2. Review the fork diff, tests, versioned packaging and rollback. Separately
   approve publication and live installation/options. Populate the store and
   verify an interrupted/resumed import and repeat import on real data.
3. Compare store totals with the preserved hourly series over identical UTC
   boundaries and property scope. Use hourly `state` values, or correctly
   subtract the cumulative sum immediately before the window; do not sum
   cumulative `sum` values. Exclude partial boundary hours. Compare each UTC
   hour, day and full matched range, reporting gaps and missing costs separately.
   Account for upstream's per-hour rounding (0.001 kWh and 0.0001 GBP);
   explain supplier corrections and any partial-hour aggregation rather than
   accepting a large aggregate tolerance. Repeat store import must leave counts
   and totals unchanged unless supplier readings changed.
4. Verify useful existing sensors and the reviewed custom tab. Verify hourly
   writes actually stop when disabled, while new half-hours still arrive.
5. Only after the comparison is accepted, prepare an exact two-series removal
   proposal with a restore method and obtain separate deletion approval. Do not
   delete the recorder database, unrelated series, entity history or integration
   data. Record the approved identifiers rather than guessing from a prefix.
