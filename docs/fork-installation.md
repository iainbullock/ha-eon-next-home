# Fork installation, updates and rollback

Repository: https://github.com/iainbullock/ha-eon-next-home .
Marketplace name: **E.ON Next Home (iainbullock fork)**.
Testing version: **1.7.0.post1**, a GitHub pre-release based on upstream v1.7.0.
Integration domain: `eon_next_home`, unchanged. Existing entity unique IDs are
preserved, but upstream v1.7.0 changes some friendly names and meter devices. Original integration credit remains with Callum
Everatt and contributors.

## Updating an existing installation of this fork

This is the path for an installation already on **1.6.0.post1** or **1.6.0.post2** from
**iainbullock/ha-eon-next-home**. It is a package update, not a migration between
repositories. **Do not remove the E.ON account setup, uninstall the fork, or
delete recorder/interval data.** Retaining the setup preserves its registry IDs,
options and automation references.

1. Make and retain a private, restorable HA backup covering configuration,
   registries, the integration, Marketplace ownership, recorder and the interval
   store under `.storage/eon_next_home_intervals_<entry_id>.sqlite3`. Keep it
   outside Git/chat. Retain any original private statistics export for comparison.
2. In Marketplace, open this fork and keep its **Pre-release** switch on. Use the
   update offered for **1.7.0.post1**, or **Install another version** to select
   that exact newer testing release if necessary. Check the repository owner;
   do not select the original upstream repository or a default-branch commit.
3. Install the update in place. Restart Home Assistant when Marketplace asks.
   Do not re-add the E.ON account unless its setup is actually absent.
4. Verify installed version **1.7.0.post1**, the existing account loaded, entity
   IDs unchanged, and tariff/EV states and automation references valid. The
   package update retains your selected storage mode; an existing **Both**
   selection is not reset to Hourly only.
5. **Keep your existing storage mode.** If you selected Half-hour only for a
   new-reading isolation trial, leave it selected during this update; do not
   switch to Both simply to upgrade. Existing completed DST repair checkpoints
   and interval data are retained, without forcing another repair. An older
   1.6.0.post1 installation that has not received the DST fix still runs its
   one-time resumable repair when an interval mode is enabled. Wait for any
   import/repair to finish before judging temporary unknown readings sensors.
   Do not repeatedly reinstall/restart during a backfill.
6. Review upstream's meter-device migration: existing meter entity IDs/history
   should remain, but entities now belong to Electricity Meter/Gas Meter devices
   and some friendly names change. Repoint device-targeted references to the new
   meter device where needed. Accounts without E.ON gas do not need gas entities.
   Balance/projected-balance/direct-debit sensors are enabled by default; disable
   any you do not want recorded. No Plan is a problem sensor, not an automatic
   notification, charging preference change or replan.
7. Verify 25 October 2026 has **50** intervals, including both local 01:00 folds
   with different UTC offsets; 29 March has **46**. Compare the stored data
   against current hourly statistics with the same UTC boundaries. Genuine
   gaps/pending costs must remain explicit, and another import must not duplicate
   data. Keep standing charge out of the supplier usage-cost comparison.
8. Once the initial Both comparison passes, test **Half-hour only** (or continue
   that trial if it is already selected): verify new intervals
   and useful sensors keep updating while hourly statistics stop advancing.
   Switch to Both again and verify catch-up without duplicate data. Changing
   modes reloads the entry; it does not require uninstalling or deleting history.

Recorder cleanup is not part of this update or these tests. Any later removal
of the two electricity statistic series needs a separate reviewed proposal and
approval after accepting the real-data comparison.

## New installation with neither repository installed

Go to **Settings > Marketplace > Add from link** and add the repository URL
above. Connect GitHub if requested. On this repository's Marketplace device page
under **Settings > Devices & services > Marketplace**, enable its disabled
Pre-release entity if needed, then turn the switch on. Select exactly
**1.7.0.post1** and install. Restart when requested.

Add **E.ON Next Home** under **Settings > Devices & services > Add integration**
and enter your E.ON API key in the supported setup form. Do not put the key in
Git/chat. A new setup defaults to **Hourly only**; choose Both in its options
when ready for a comparative half-hour trial. Wait for initial import to finish
before assessing Readings Up To/Readings Stale or Previous Day values.

The custom Supplier import dashboard tab is still a design, not an included
card or an automatic dashboard edit. [The data/query guide](half-hour-import.md)
describes the supported date query and completeness flags.

## Switching from the original upstream repository

Use this section only if Marketplace still tracks
**callumeveratt/ha-eon-next-home** as installed. Do not repeat these removal steps
when updating an already-installed iainbullock fork.

Marketplace may block fork installation with:
**The eon_next_home directory belongs to callumeveratt/ha-eon-next-home.**
Adding the fork does not transfer ownership. Both repositories target the same
folder, and no verified one-click source transfer is assumed.

1. Take a restorable private HA backup. Record entity IDs/unique IDs, devices,
   disabled states, options, related automation/dashboard references and current
   EV preferences. Preserve recorder history and any original private export.
2. During an agreed maintenance window, remove the original E.ON integration
   setup and uninstall its original package using Marketplace's supported UI.
   **Removing the setup deletes its registered devices/entities.** It is not a
   harmless stop-tracking operation. Never delete the recorder database as part
   of this step. Do not edit live Marketplace `.storage` records to bypass it.
3. Install this fork's exact pre-release as described above and restart when
   requested. **Re-add the E.ON account** using the supported integration setup
   form; installing the package alone does not recreate the removed account.
4. Verify the account is loaded and review re-created entity IDs and automation
   references before relying on them. Repair any changed references; do not
   assume all registry/device IDs survive removal. Verify only the fork owns the
   installed files/offers updates, and wait for initial history import to finish.
5. Choose Both for the comparative trial and follow the verification steps in
   the update section. No EV control actions are needed simply to test setup.

The maintainer's first fork migration confirmed that uninstalling removed the
account setup; manually re-adding restored 30 registered entities and matching
scoped automation/template/dashboard references. This is one installation's
experience, not a guarantee for every setup. Its original recorder data remained
available for comparison.

## Rollback

To stop the new interval behaviour while retaining the fork, select **Hourly
only**. Both histories remain present; it stops accessing/updating the interval
store. This is a behaviour rollback, not restoration of earlier hourly totals.

For a failed package/configuration migration, restore the pre-update backup
using the agreed HA restoration procedure, keeping package, setup/registries and
Marketplace ownership consistent. Do not assume selecting an older package
version is a complete rollback. Verify version, entities, automation state and
settings after restoration; do not delete either database as troubleshooting.

Release source is the dedicated `release/1.7.0.post1` branch. Fork master may
contain other upstream work not covered by this release. Select the release
explicitly. The previous 1.6.0.post1 and 1.6.0.post2 tags remain unchanged.

Official references: [Marketplace installation, updates, pre-releases and
uninstalling](https://www.home-assistant.io/integrations/marketplace/) and
[version/manifest requirements](https://contributors.home-assistant.io/marketplace/how-it-works/).
