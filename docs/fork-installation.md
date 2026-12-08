# Fork installation and rollback

## Release identity

- Repository: https://github.com/iainbullock/ha-eon-next-home
- Marketplace name: **E.ON Next Home (iainbullock fork)**
- Testing version: **1.6.0.post1**, marked as a GitHub pre-release
- Baseline: upstream v1.6.0, `cb5a1352486df55e1221a1b773cb4c8af0b680fb`
- Integration domain: `eon_next_home`, unchanged
- Integration/entity device names and unique-ID algorithms: unchanged

This is not an upstream release or a catalog submission. The release is made
from a dedicated `release/1.6.0.post1` branch so fork packaging is kept separate
from the feature branch. The fork's default master may contain newer upstream
work that is not in this package. Select the published release explicitly;
do not install a default-branch commit as a substitute.

## Add the repository and select the version

Under **Settings > Marketplace**, use **Add from link** and enter the repository
URL above. A GitHub connection may be required. Open the added fork repository.
On its Marketplace device page under **Settings > Devices & services >
Marketplace**, enable the disabled **Pre-release** entity if needed, then turn
on its switch. Use **Install another version** if necessary and select exactly
**1.6.0.post1**; a pre-release switch being off is not proof that Marketplace
cannot offer a default-branch build.

If the upstream integration is already installed, adding the repository is
preparation only. Do not proceed to source replacement until the next section
has been completed. This guide does not claim a verified one-click transfer
between two community repositories sharing a domain.

## Existing upstream installations: preserve the setup first

The integration controls EV preferences as well as exposing tariff/energy data.
Before a maintenance window, take a restorable private HA backup covering
configuration entries, device/entity registries, the original integration,
Marketplace ownership, dashboard/automation references and recorder history.
Keep credentials in the private backup; do not export them to Git or chat.
Record the original installed version, account/setup identity and exact entity
IDs/unique IDs, disabled states, options and current EV preferences without
publishing account details. Preserve an original private hourly-statistics export
before the new store is backfilled if totals will be compared later.

Marketplace's documented uninstall path requires removing configured integration
setups and warns that devices/entities are deleted. Therefore do not select
**Delete and uninstall**, remove the E.ON setup, or assume re-adding it preserves
all entity IDs and automation references. The source-switch procedure needs
review against the actual installed setup and a tested restoration plan first.
If the UI requires setup deletion, stop before confirming it. No `.storage`
ownership edits or credential extraction are part of this procedure.

After that review, perform only the agreed source-replacement procedure. Only
one repository should own/update the `eon_next_home` files. Do not leave upstream
and fork independently offering updates for the same installed domain. Restart
HA when Marketplace requests it, then verify the manifest version and loaded
setup, entity IDs, automations and selected storage mode. Do not run test EV
control actions merely to verify installation.

## First run and comparison

The default is **Hourly only**, retaining the existing storage behavior without
creating or reading an interval database. Existing upstream options continue to
use that default. Once installation and backups are verified, choose **Both**
under the integration's options for a comparative trial. This reloads the entry
and begins a bounded historical import; it does not restart HA. Wait for backfill
to finish, inspect gaps/pending costs and compare matched UTC windows as described
in [the half-hour guide](half-hour-import.md). Both can reconcile older hourly
statistics while populating the independent store, hence the original export.

The date-based query is available in Half-hour only/Both. The proposed custom
dashboard tab is a design, not an included card or automatic dashboard edit.
Useful EV, tariff, Previous Day and Readings Stale sensors remain active in all
modes. No recorder series are deleted by installing or switching modes.

## Rollback

To stop the new interval behavior while keeping the tested fork installed,
select **Hourly only**. Existing interval data is retained untouched; this is a
behavioral rollback, not a package downgrade or restoration of previous hourly
values. Re-enabling Both uses the store's watermark to close disabled-period gaps.

If the package or integration setup fails, restore the pre-migration backup
using the agreed HA restoration procedure, including configuration/registry and
Marketplace ownership consistency; do not rely on **Install another version**
as a general downgrade method. Verify original package version, entities,
automation enabled status and settings. Do not delete recorder or the interval
database as a troubleshooting shortcut.

Official references checked on 8 December 2026:

- [Marketplace: versions, pre-releases, uninstalling and custom repositories](https://www.home-assistant.io/integrations/marketplace/)
- [Marketplace version and manifest requirements](https://contributors.home-assistant.io/marketplace/how-it-works/)
