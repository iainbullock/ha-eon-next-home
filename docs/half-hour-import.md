# Half-hour electricity import data

This fork release is based on upstream v1.7.0, commit
`8c2bc49420851fcb774cccf9a1ef34abbac59070`. Credit for the integration and
supplier API implementation remains with Callum Everatt and contributors.
The half-hour changes were developed with OpenAI Codex assistance.

## Storage and import

When Half-hour only or Both is selected, the integration retains supplier
readings in an entry-specific SQLite database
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

## DST gap recovery (development fix)

Live investigation of the testing release found a supplier response anomaly:
the complete 25 October 2026 London-day query returned 49 intervals, omitting
01:00–01:30 GMT, but a request for that exact UTC half-hour returned its reading.
Therefore a missing interval in a wide response is not necessarily absent meter
data. This development fix recovers small internal gaps in electricity imports
when Half-hour only or Both is selected; Hourly only retains its existing path.

Recovery walks UTC instants, preserving both autumn folds and the 46-interval
spring day. Only gaps bracketed by received readings, at most two hours wide,
are probed. Each query asks for one exact half-hour; only matching boundaries
are accepted. There are at most eight extra recovery requests per property per
weekly batch, paced one second apart. Larger gaps, empty days and periods beyond
received supply boundaries are not scanned or filled with invented zeros.
An unavailable reading remains visibly missing; a recovered missing cost remains
pending. Boundary context overlaps by half an hour between batches but is
filtered before tallying/writing, avoiding double counting.

Existing opt-in stores get one resumable repair pass over the existing 730-day
history horizon. This revisits the October gap even when it lies outside the
normal three-day overlap. Progress commits a batch at a time. In Both mode,
the repaired source also recomputes the hourly values and later cumulative sums;
there is no recorder deletion. Independent store and hourly recovery versions
and cursors prevent a Half-hour only repair from certifying old hourly sums.
Switching later to Both runs or resumes the corresponding hourly repair.
No database schema change is required. The version markers certify a completed
repair pass, not universal completeness of supplier data; inspect gap flags.

541 local regression tests passed on Python 3.14.10 / HA 2026.10.4, including
the query-width anomaly, request limits, pending costs, repeated imports,
weekly boundaries, interruption/resume and mode-transition safety. Ruff check,
format and whitespace checks also passed. The fix is packaged in 1.6.0.post2 for live validation. The existing
1.6.0.post1 tag remains unchanged. Update this fork in place using the
[installation instructions](fork-installation.md); do not delete either store.

## Consumption storage mode

Choose **Consumption storage mode** in the integration options:

| Mode | Hourly recorder writes | Separate interval store | Date query |
| --- | --- | --- | --- |
| Hourly only (default) | Yes, existing behaviour | Disabled, no disk access | Disabled |
| Half-hour only | No | Enabled | Enabled |
| Both | Yes | Enabled | Enabled |

Existing upstream installations and new installations default to Hourly only.
Upgrading alone does not create the new database, read a retained database, or
start its initial backfill. The EV, tariff, Previous Day, Readings Up To and
Readings Stale sensors continue in all modes. This option applies to electricity
and gas; the public date query currently exposes electricity only. Recorder
remains an integration dependency, but Half-hour only consumption imports do
not read or write recorder.

Saving options reloads the integration entry. Switching modes never deletes
either store. Choosing Half-hour only or Both for the first time starts an
independent initial history import, even when recorder already contains data.
Switching back to Hourly only leaves the interval database untouched, and date
queries return `storage_disabled` until it is re-enabled. Returning to an enabled
interval mode retains its rows and resumes/reconciles from its own watermark,
including gaps longer than three days while it was disabled. Re-enabling
hourly writes resumes the existing recorder-cursor backfill behaviour. A pending
hourly statistics migration is never marked complete by Half-hour only imports.

The unreleased prototype's explicit `hourly_statistics: true` maps to Both and
`false` to Half-hour only, so existing development selections retain meaning.
The new mode takes precedence; saving options replaces the prototype field.
No production config-entry migration is needed merely to retain the default.

Both may reconcile older hourly data while initially populating the new store.
Preserve a private original hourly export before migration if it is needed as
an untouched comparison baseline. A versioned release and deployment procedure
must be reviewed before installation.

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

`refresh: false` reads the local store only. Both query and refresh are disabled
in Hourly only mode, even if a retained interval database exists. `refresh: true` additionally reads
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


## Automated validation — 8 December 2026

541 tests passed locally under Linux (WSL on the laptop), Python 3.14.10,
Home Assistant 2026.10.4 and pytest-homeassistant-custom-component 0.13.375.
Ruff 0.17.6 check/format and `git diff --check` also passed.

Tests include all three modes, the unchanged default storage path, selected
destinations, sensor retention, mode changes without history deletion, a gap
longer than the reconciliation overlap, independent initial backfill, DST folds,
pending/zero/invalid costs, atomic persistence and authenticated query guards.

Reproduce using a Linux Python 3.14 virtual environment with the dependencies
in `requirements_test.txt` (the validated HA test plugin version is noted above):

```sh
python -m pytest -q --disable-warnings --tb=short --show-capture=no
ruff check custom_components tests
ruff format --check custom_components tests
git diff --check
```

No live HA installation, actual supplier backfill/totals comparison, dashboard
edit or physical test was performed. Those remain separate migration gates.
The fork package identifies itself as 1.6.0.post2, a testing pre-release based
on upstream v1.6.0. See [installation and rollback](fork-installation.md).


## Upstream v1.7.0 integration — 9 December 2026

1.7.0.post1 retains the verified storage/DST implementation and repair version
markers. Upgrading from 1.6.0.post2 preserves the config entry, interval database,
selected mode and completed repair checkpoints. It does not require uninstall,
data deletion, or switching from Half-hour only to Both. New supplier data is
still needed to finish the Half-hour only isolation trial; keep the saved hourly
baseline for that comparison.

Integrated upstream rate-limit handling retains last good readings while
reporting last_import_succeeded=false. Local store failures remain actual import
failures and cannot be hidden as a successful rate-limited poll. Cursor selection
was separated from batch persistence to meet upstream's complexity gate while
keeping the recorder commit-before-checkpoint barrier intact.

The 809-test combined suite covers No Plan turning on after a fresh 15-minute
grace-period poll during Half-hour only mode without recorder access, existing
entity-ID preservation across meter-device migration, electricity-only operation,
all prior DST/repair/idempotence cases, and upstream account/meter/EV features.
Local test run: Python3.14.10, HA2026.10.4, 96% statement/branch combined coverage.
Ruff and upstream CRAP<=30 quality gate pass (import routine26, cursor helper23.1).
The merged release still needs live validation after the user updates.
