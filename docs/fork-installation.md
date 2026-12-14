# Fork installation, update and rollback

Repository: https://github.com/iainbullock/ha-eon-next-home
Marketplace name: **E.ON Next Home (iainbullock fork)**
Testing release: **1.8.0.post1**, based on upstream **v1.8.0**
Integration domain: `eon_next_home`

The original integration author, Callum Everatt, and contributors retain credit. Fork-specific code and tests were developed with OpenAI Codex assistance under the maintainer's direction; automated test results were reviewed, but not every implementation detail was independently reviewed.

## Updating the existing fork

These steps are for an installation already using the iainbullock fork, including **1.7.0.post1**. Update the package in place. Do not uninstall the integration, remove the E.ON account setup, or delete recorder/interval data.

1. Take a restorable Home Assistant backup covering configuration, registries, the integration and `.storage`. Keep the backup private.
2. In Marketplace, open **E.ON Next Home (iainbullock fork)**. Enable its **Pre-release** switch and choose exactly **1.8.0.post1** if Marketplace does not offer it as the update. Confirm the repository owner is `iainbullock`.
3. Install the update in place and restart Home Assistant when requested. Do not re-add the E.ON account if it is already configured.
4. Verify version **1.8.0.post1**, account availability, entity states and entity IDs. Check automations and dashboard references if any changed.
5. The saved storage mode is retained. **Hourly only** continues recorder statistics; **Half-hour only** stores intervals without hourly writes; **Both** does both. Changing modes reloads the entry but does not delete either history.
6. Wait for the new account-scoped interval store to finish its initial supplier import before judging its history. The 1.7.0.post1 database used an entry-only filename; 1.8.0.post1 creates a separate database keyed by entry and a one-way account fingerprint. The old database is retained but not reused. The new store backfills the existing 730-day supplier window, so selected dates can be empty while the import is still running. Do not delete either file as a troubleshooting step.
7. Keep any existing hourly statistics as a comparison baseline. This release does not remove recorder data. In Half-hour only mode, the historical hourly series remain but stop receiving new writes.
8. Validate date queries with normal and DST-transition dates: spring-forward has 46 slots and fall-back has 50, with both repeated local times distinguished by UTC offset. Zero usage has no effective p/kWh; missing supplier cost remains pending.

The query cannot certify account-wide daily completeness: E.ON's API does not map active electricity agreements to properties and historical dates. `usage_complete` and `cost_complete` therefore return `null` (unknown). Clients can inspect `observed_usage_complete`, `observed_cost_complete` and `missing_intervals` for the properties and rows returned. A custom dashboard card is separate from this integration package; update it separately if it assumes the earlier completeness fields are always booleans.

## Switching from the original upstream integration

Use this section only when Marketplace currently tracks `callumeveratt/ha-eon-next-home`. The upstream and fork use the same integration domain, so Marketplace may show that the `eon_next_home` directory belongs to the original repository. Adding the fork does not transfer package ownership.

1. Make a restorable private backup. Record entity IDs, disabled states, integration options and automation/dashboard references. Preserve recorder and interval history.
2. In a planned maintenance window, remove the original E.ON integration setup and uninstall its original Marketplace package using the supported UI. Removing the setup deletes its registered devices and entities. Do not delete the recorder database or edit Marketplace `.storage` records.
3. Install this fork's exact pre-release **1.8.0.post1** from Marketplace and restart when requested.
4. Re-add the E.ON account using the supported setup flow and the E.ON API key. Never put the key in Git or chat. Re-created entities or device references may differ; verify and repair their consumers before relying on them.
5. Wait for the initial history import and verify the chosen storage mode and readings. Do not treat an incomplete backfill as zero usage.

## New installation

Add `https://github.com/iainbullock/ha-eon-next-home` to Marketplace. Enable the fork's **Pre-release** switch, install exactly **1.8.0.post1**, and restart when requested. Then add the E.ON Next integration through **Settings → Devices & services → Add integration**.

A new setup defaults to **Hourly only**. Choose Half-hour only or Both in the integration options if you want interval storage. The API key is entered only in the supported setup form and stored by Home Assistant.

## Rollback

Selecting **Hourly only** stops interval-store access while preserving the existing recorder and SQLite files; this is a behaviour rollback, not restoration of old hourly totals. If reverting to package **1.7.0.post1**, note that it uses the old entry-only interval database and will not see the new account-scoped file. Restore a suitable Home Assistant backup if you need a complete package-and-data rollback. Verify the account, entities and storage mode after restoration.

These instructions apply to this testing pre-release. Update the full-release migration instructions after the pre-release installation has been reviewed.
