"""Tariff and meter-reading coordinators for E.ON Next Home.

Meter readings reach the Kraken API as a daily batch, 1-2 days after the fact,
so they are imported into Home Assistant's long-term statistics against the
half-hour they belong to rather than exposed as a live sensor.
"""

from __future__ import annotations

import asyncio
import logging
import math
import sqlite3
from collections import defaultdict
from collections.abc import AsyncIterator
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from itertools import pairwise
from typing import TYPE_CHECKING, Any

import aiohttp
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
    statistics_during_period,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_BACKFILL_PROGRESS,
    CONF_INTERVAL_HOURLY_RECOVERY_PROGRESS,
    CONF_INTERVAL_HOURLY_RECOVERY_VERSION,
    CONF_INTERVAL_RECOVERY_PROGRESS,
    CONF_INTERVAL_RECOVERY_VERSION,
    CONF_STATISTICS_VERSION,
    CONSUMPTION_BACKFILL_DAYS,
    CONSUMPTION_OVERLAP_DAYS,
    CONSUMPTION_RETRY_INTERVAL,
    CONSUMPTION_SCAN_INTERVAL,
    DOMAIN,
    GATEWAY_TIMEOUT_STATUSES,
    INTERVAL_RECOVERY_VERSION,
    MAX_GAP_RECOVERY_QUERIES,
    MAX_RECOVERABLE_GAP_HOURS,
    MEASUREMENT_FILTERS,
    MEASUREMENTS_CHUNK_DAYS,
    MEASUREMENTS_MIN_SPLIT_HOURS,
    MEASUREMENTS_PAGE_SIZE,
    MEASUREMENTS_PROBE_DAYS,
    QUERY_MEASUREMENTS,
    QUERY_TARIFFS,
    STATISTICS_VERSION,
    STORAGE_BOTH,
    STORAGE_HALF_HOURLY,
    STORAGE_HOURLY,
    TARIFF_SCAN_INTERVAL,
    consumption_storage_mode,
)
from .coordinator import EonNextEVCoordinator
from .intervals import IntervalStore

if TYPE_CHECKING:
    from .history import EonNextChargingHistoryCoordinator

_LOGGER = logging.getLogger(__name__)

FUELS = ("electricity", "gas")
CURRENCY = "GBP"


@dataclass
class EonNextData:
    """Everything a config entry owns, stored in hass.data."""

    ev: EonNextEVCoordinator
    tariffs: EonNextTariffCoordinator
    consumption: EonNextConsumptionCoordinator
    # Charging sessions and completed slots (history.py)
    history: EonNextChargingHistoryCoordinator | None = None


# ── Tariffs ────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class RateWindow:
    """A unit rate that applies between two instants."""

    start: datetime
    end: datetime
    rate: float  # GBP/kWh, VAT included


@dataclass
class FuelTariff:
    """The active import tariff for one fuel."""

    fuel: str
    tariff_type: str
    display_name: str | None
    product_code: str | None
    tariff_code: str | None
    standing_charge: float | None  # GBP/day, VAT included
    unit_rate: float | None = None  # GBP/kWh, for single-rate tariffs
    windows: list[RateWindow] = field(default_factory=list)  # time-of-use tariffs

    @property
    def is_time_of_use(self) -> bool:
        """Whether the rate depends on the time of day."""
        return bool(self.windows)

    def window_at(self, when: datetime) -> RateWindow | None:
        """Return the time-of-use window covering `when`, if any."""
        return next((w for w in self.windows if w.start <= when < w.end), None)

    def rate_at(self, when: datetime) -> float | None:
        """Return the unit rate in GBP/kWh at `when`."""
        if self.windows:
            window = self.window_at(when)
            return window.rate if window else None
        return self.unit_rate

    def upcoming(self, when: datetime) -> list[RateWindow]:
        """Return the current and future windows."""
        return [w for w in self.windows if w.end > when]

    @property
    def off_peak_rate(self) -> float | None:
        """The cheapest known rate, or None if the tariff has a single rate."""
        rates = {w.rate for w in self.windows}
        return min(rates) if len(rates) > 1 else None


def _pence_to_pounds(value: Any) -> float | None:
    # Rates have up to 5 decimal places in pence (e.g. 6.28005), so keep 7 in pounds
    return None if value is None else round(float(value) / 100, 7)


def _parse_tariff(fuel: str, agreements: list[dict[str, Any]]) -> FuelTariff | None:
    """Pick the active import agreement and convert it to a FuelTariff."""
    tariff = next(
        (
            a["tariff"]
            for a in agreements
            if a.get("tariff") and not a["tariff"].get("isExport")
        ),
        None,
    )
    if tariff is None:
        return None

    tariff_type = tariff.get("__typename", "GasTariffType" if fuel == "gas" else "")
    parsed = FuelTariff(
        fuel=fuel,
        tariff_type=tariff_type,
        display_name=tariff.get("displayName"),
        product_code=tariff.get("productCode"),
        tariff_code=tariff.get("tariffCode"),
        standing_charge=_pence_to_pounds(tariff.get("standingCharge")),
        unit_rate=_pence_to_pounds(tariff.get("unitRate")),
    )
    for rate in tariff.get("unitRates") or []:
        start = dt_util.parse_datetime(
            rate.get("validFrom") or ""
        )  # pragma: no mutate: parse_datetime("") and ("XXXX") are both None
        end = dt_util.parse_datetime(
            rate.get("validTo") or ""
        )  # pragma: no mutate: parse_datetime("") and ("XXXX") are both None
        if start and end and rate.get("value") is not None:
            parsed.windows.append(
                RateWindow(start, end, _pence_to_pounds(rate["value"]))
            )
    parsed.windows.sort(key=lambda w: w.start)

    if parsed.unit_rate is None and not parsed.windows:
        # Day/night and other multi-register tariffs don't say when each rate applies
        _LOGGER.warning(
            "E.ON Next %s tariff %s (%s) isn't supported for rate sensors yet",
            fuel,
            parsed.tariff_code,
            tariff_type,
        )
    return parsed


class EonNextTariffCoordinator(DataUpdateCoordinator[dict[str, FuelTariff | None]]):
    """Fetches the active electricity and gas tariffs."""

    def __init__(self, hass: HomeAssistant, ev: EonNextEVCoordinator) -> None:
        """Initialise the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_tariffs",
            update_interval=timedelta(minutes=TARIFF_SCAN_INTERVAL),
        )
        self._ev = ev
        self.account_number = ev.account_number
        self.property_ids: list[str] = []

    @property
    def device_info(self) -> DeviceInfo:
        """Return DeviceInfo for the energy supply (separate from the EV device)."""
        return DeviceInfo(
            identifiers={(DOMAIN, f"{self.account_number}_energy")},
            name="E.ON Next Energy",
            manufacturer="E.ON Next",
            model="Smart meter",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url="https://home.eonnext.com",
        )

    async def _async_update_data(self) -> dict[str, FuelTariff | None]:
        """Fetch the active agreements."""
        data = await self._ev.async_graphql_query(
            QUERY_TARIFFS, {"accountNumber": self.account_number}
        )
        account = data.get("account") or {}
        self.property_ids = [
            p["id"] for p in account.get("properties") or [] if p.get("id")
        ]
        return {
            "electricity": _parse_tariff(
                "electricity", account.get("electricityAgreements") or []
            ),
            "gas": _parse_tariff("gas", account.get("gasAgreements") or []),
        }


# ── Meter readings → long-term statistics ──────────────────────────────────────


def statistic_id(account_number: str, fuel: str, kind: str) -> str:
    """Return the external statistic ID, e.g. eon_next_home:a_1234abcd_electricity_consumption."""
    slug = account_number.lower().replace("-", "_")
    return f"{DOMAIN}:{slug}_{fuel}_{kind}"


def _metadata(
    stat_id: str, name: str, unit: str, unit_class: str | None
) -> StatisticMetaData:
    return StatisticMetaData(
        mean_type=StatisticMeanType.NONE,
        has_sum=True,
        name=name,
        source=DOMAIN,
        statistic_id=stat_id,
        unit_class=unit_class,
        unit_of_measurement=unit,
    )


@dataclass(frozen=True)
class Reading:
    """One half-hour of consumption."""

    start: datetime
    end: datetime
    kwh: float
    cost: float | None  # GBP, VAT included, excluding standing charge
    # Which property the reading is for, so each one's days are tracked separately
    property_id: str = field(default="", compare=False)


def _parse_reading(node: dict[str, Any]) -> Reading | None:
    start = dt_util.parse_datetime(
        node.get("startAt") or ""
    )  # pragma: no mutate: parse_datetime("") and ("XXXX") are both None
    end = dt_util.parse_datetime(
        node.get("endAt") or ""
    )  # pragma: no mutate: parse_datetime("") and ("XXXX") are both None
    if not start or not end or start.tzinfo is None or end.tzinfo is None:
        return None
    start, end = dt_util.as_utc(start), dt_util.as_utc(end)
    if end - start != timedelta(minutes=30):
        return None
    try:
        kwh = float(node["value"])
    except (KeyError, TypeError, ValueError):
        return None
    if not math.isfinite(kwh):
        return None
    cost = None
    for statistic in (node.get("metaData") or {}).get("statistics") or []:
        if statistic.get("type") != "CONSUMPTION_COST":
            continue
        amount = (statistic.get("costInclTax") or {}).get("estimatedAmount")
        try:
            candidate = float(amount) / 100
        except (TypeError, ValueError):
            continue
        if math.isfinite(candidate):
            cost = candidate
            break
    return Reading(start, end, kwh, cost)


@dataclass
class DayTotal:
    """Consumption and cost for one local calendar day, across every property."""

    day: date
    kwh: float = 0.0
    cost: float | None = 0.0  # None if any half-hour came without a cost
    # Distinct (start, end) periods seen for each property, so a day only
    # counts as complete for a property once every half-hour of it is in
    periods: dict[str, set[tuple[datetime, datetime]]] = field(default_factory=dict)

    @property
    def start(self) -> datetime:
        """Local midnight at the start of the day, in UTC."""
        # UTC, because subtracting two times in the same local zone ignores a clock change
        return dt_util.as_utc(dt_util.start_of_local_day(self.day))

    @property
    def end(self) -> datetime:
        """Local midnight at the end of the day (23 or 25 hours on when the clocks change)."""
        return dt_util.as_utc(dt_util.start_of_local_day(self.day + timedelta(days=1)))

    def is_complete_for(self, property_id: str) -> bool:
        """Whether one property's readings cover the whole day."""
        periods = self.periods.get(property_id, set())
        covered = sum((end - start for start, end in periods), timedelta())
        return covered >= self.end - self.start


def _tally_days(days: dict[date, DayTotal], readings: list[Reading]) -> None:
    """Add each reading to the local day it starts in."""
    for reading in readings:
        day = dt_util.as_local(reading.start).date()
        total = days.setdefault(day, DayTotal(day))
        total.kwh += reading.kwh
        total.cost = (
            None
            if total.cost is None or reading.cost is None
            else total.cost + reading.cost
        )
        total.periods.setdefault(reading.property_id, set()).add(
            (reading.start, reading.end)
        )


def _latest_complete_day(days: dict[date, DayTotal]) -> DayTotal | None:
    """Return the most recent day that every property has a whole day of readings for.

    With more than one property on the account (say the old and new home
    after moving), one can be a day ahead of the other, so a day only counts
    once it is complete for each property that has a complete day in these
    readings. A property with no complete day at all (just started, or its
    supply ended part-way through a day) can't hold the others back.
    """
    properties = {p for total in days.values() for p in total.periods}
    tracked = {
        p
        for p in properties
        if any(total.is_complete_for(p) for total in days.values())
    }
    return next(
        (
            days[d]
            for d in sorted(days, reverse=True)
            if tracked and all(days[d].is_complete_for(p) for p in tracked)
        ),
        None,
    )


def _floor_hour(when: datetime) -> datetime:
    return when.replace(minute=0, second=0, microsecond=0)


def _is_gateway_timeout(err: UpdateFailed) -> bool:
    """Whether a failed query was E.ON's gateway timing out (502/503/504)."""
    cause = err.__cause__
    return (
        isinstance(cause, aiohttp.ClientResponseError)
        and cause.status in GATEWAY_TIMEOUT_STATUSES
    )


class EonNextConsumptionCoordinator(DataUpdateCoordinator[dict[str, datetime | None]]):
    """Imports half-hourly meter readings as external statistics.

    The data is the end of the latest imported reading per fuel, which the
    "data up to" sensors show so users can see how far behind E.ON Next is.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        ev: EonNextEVCoordinator,
        tariffs: EonNextTariffCoordinator,
    ) -> None:
        """Initialise the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_consumption",
            update_interval=timedelta(minutes=CONSUMPTION_SCAN_INTERVAL),
        )
        self._entry = entry
        self._ev = ev
        self._tariffs = tariffs
        self.account_number = ev.account_number
        self._import_lock = asyncio.Lock()
        mode = consumption_storage_mode(entry.options)
        self.hourly_statistics = mode in (STORAGE_HOURLY, STORAGE_BOTH)
        # No store object means no database reads, schema creation or extra
        # history walk in the default mode. Retained files are left untouched.
        self.intervals = (
            IntervalStore(hass, entry.entry_id)
            if mode in (STORAGE_HALF_HOURLY, STORAGE_BOTH)
            else None
        )
        # The latest whole day of readings per fuel, for the previous day sensors
        self.previous_day: dict[str, DayTotal] = {}

    @property
    def device_info(self) -> DeviceInfo:
        """Readings belong to the same energy device as the tariffs."""
        return self._tariffs.device_info

    @property
    def fuels(self) -> list[str]:
        """Fuels the account is supplied with."""
        return [f for f in FUELS if (self._tariffs.data or {}).get(f)]

    async def _async_update_data(self) -> dict[str, datetime | None]:
        """Import any new readings for each fuel."""
        async with self._import_lock:
            # Imports from an older version may have gaps, so start them again
            full = self._entry.data.get(CONF_STATISTICS_VERSION, 1) < STATISTICS_VERSION
            latest: dict[str, datetime | None] = {}
            try:
                for fuel in self.fuels:
                    latest[fuel] = await self._async_import_fuel(fuel, full)
            except (OSError, sqlite3.Error) as err:
                self.update_interval = timedelta(minutes=CONSUMPTION_RETRY_INTERVAL)
                raise UpdateFailed("Unable to persist supplier intervals") from err
            except UpdateFailed:
                # Progress is saved a week at a time, so an hour from now the
                # import carries on from where it stopped rather than waiting
                # a full day to try again
                self.update_interval = timedelta(minutes=CONSUMPTION_RETRY_INTERVAL)
                raise
            self.update_interval = timedelta(minutes=CONSUMPTION_SCAN_INTERVAL)
            # Half-hour imports cannot certify an hourly migration was done.
            if full and self.hourly_statistics:
                data = {**self._entry.data, CONF_STATISTICS_VERSION: STATISTICS_VERSION}
                data.pop(CONF_BACKFILL_PROGRESS, None)
                self.hass.config_entries.async_update_entry(self._entry, data=data)
            return latest

    def _save_backfill_progress(self, fuel: str, done_until: datetime) -> None:
        """Record that a full re-import of `fuel` is written up to `done_until`."""
        progress = dict(self._entry.data.get(CONF_BACKFILL_PROGRESS) or {})
        progress[fuel] = done_until.isoformat()
        self.hass.config_entries.async_update_entry(
            self._entry, data={**self._entry.data, CONF_BACKFILL_PROGRESS: progress}
        )

    async def _async_import_fuel(self, fuel: str, full: bool) -> datetime | None:
        """Fetch readings since the last import (with overlap) and write statistics.

        Statistics are written a week at a time. A full re-import also records
        how far it got, so if a request fails part-way the next run carries on
        from there instead of fetching the whole history again.
        """
        consumption_id = statistic_id(self.account_number, fuel, "consumption")
        cost_id = statistic_id(self.account_number, fuel, "cost")
        now = dt_util.utcnow()
        repair_history = (
            self.intervals is not None
            and fuel == "electricity"
            and (
                self._entry.data.get(CONF_INTERVAL_RECOVERY_VERSION, 0)
                < INTERVAL_RECOVERY_VERSION
                or (
                    self.hourly_statistics
                    and self._entry.data.get(CONF_INTERVAL_HOURLY_RECOVERY_VERSION, 0)
                    < INTERVAL_RECOVERY_VERSION
                )
            )
        )
        # A completed Half-hour only repair cannot certify old recorder sums.
        # Separate cursors also make switching modes during a repair safe.
        recovery_progress_key = (
            CONF_INTERVAL_HOURLY_RECOVERY_PROGRESS
            if self.hourly_statistics
            else CONF_INTERVAL_RECOVERY_PROGRESS
        )

        resume_from = None  # pragma: no mutate: None and "" are both falsy
        if full:
            saved = (self._entry.data.get(CONF_BACKFILL_PROGRESS) or {}).get(fuel)
            resume_from = dt_util.parse_datetime(saved) if saved else None

        if not self.hourly_statistics:
            # Recorder is not a cursor for the independent half-hour store.
            status = await self.intervals.async_status(fuel)
            cursor = (
                status.get("readings_through")
                if status.get("complete")
                else status.get("cursor")
            ) or status.get("cursor")
            fetch_from = (
                dt_util.parse_datetime(cursor)
                - timedelta(days=CONSUMPTION_OVERLAP_DAYS)
                if cursor
                else now - timedelta(days=CONSUMPTION_BACKFILL_DAYS)
            )
            fetch_from = _floor_hour(fetch_from)
            bases = {}
        elif resume_from:
            fetch_from = resume_from
            bases = await self._async_sums_before(fetch_from, {consumption_id, cost_id})
            _LOGGER.info("Resuming E.ON Next %s backfill from %s", fuel, fetch_from)
        else:
            last = await get_instance(self.hass).async_add_executor_job(
                get_last_statistics, self.hass, 1, consumption_id, True, {"sum"}
            )
            if last.get(consumption_id) and not full:
                last_start = dt_util.utc_from_timestamp(
                    last[consumption_id][0]["start"]
                )
                fetch_from = last_start - timedelta(days=CONSUMPTION_OVERLAP_DAYS)
                bases = await self._async_sums_before(
                    fetch_from, {consumption_id, cost_id}
                )
            else:
                fetch_from = (now - timedelta(days=CONSUMPTION_BACKFILL_DAYS)).replace(
                    hour=0, minute=0, second=0, microsecond=0
                )
                bases = {}
                _LOGGER.info(
                    "Backfilling E.ON Next %s readings; this can take a minute", fuel
                )

        # The optional store needs its own initial history, even when recorder
        # already has data. Hourly-only imports retain the upstream cursor.
        if self.intervals is not None:
            status = await self.intervals.async_status(fuel)
            # Recorder may have continued for weeks in Hourly only while
            # this store was paused. Its own watermark must close that gap,
            # rather than trusting recorder's much newer three-day overlap.
            cursor = (
                status.get("readings_through")
                if status.get("complete")
                else status.get("cursor")
            ) or status.get("cursor")
            if cursor:
                store_start = dt_util.parse_datetime(cursor)
                if status.get("complete"):
                    store_start -= timedelta(days=CONSUMPTION_OVERLAP_DAYS)
            else:
                store_start = (now - timedelta(days=CONSUMPTION_BACKFILL_DAYS)).replace(
                    hour=0, minute=0, second=0, microsecond=0
                )
            if store_start < fetch_from:
                fetch_from = _floor_hour(store_start)
                bases = (
                    await self._async_sums_before(fetch_from, {consumption_id, cost_id})
                    if self.hourly_statistics
                    else {}
                )

        if repair_history:
            # Existing pre-release stores can contain an October DST gap far
            # outside the normal overlap. Replay once, with a separate resumable
            # cursor, so Both also corrects subsequent recorder cumulative sums.
            saved = self._entry.data.get(recovery_progress_key)
            repair_from = dt_util.parse_datetime(saved) if saved else None
            repair_from = repair_from or (
                now - timedelta(days=CONSUMPTION_BACKFILL_DAYS)
            ).replace(hour=0, minute=0, second=0, microsecond=0)
            if repair_from < fetch_from:
                fetch_from = _floor_hour(repair_from)
                bases = (
                    await self._async_sums_before(fetch_from, {consumption_id, cost_id})
                    if self.hourly_statistics
                    else {}
                )

        sums = {
            consumption_id: bases.get(consumption_id, 0.0),
            cost_id: bases.get(cost_id, 0.0),
        }
        latest: datetime | None = None
        total = uncosted = 0
        days: dict[date, DayTotal] = {}
        async for window_end, readings in self._async_iter_readings(
            fuel, fetch_from, now
        ):
            total += len(readings)
            uncosted += sum(r.cost is None for r in readings)
            _tally_days(days, readings)
            if self.intervals is not None:
                await self.intervals.async_upsert(fuel, readings, window_end)
            if readings:
                if self.hourly_statistics:
                    self._write_statistics(
                        fuel, readings, sums, consumption_id, cost_id
                    )
                    if repair_history:
                        # These writes are queued. Persist them before the
                        # repair cursor can advance or a resumed import can
                        # read its cumulative base from recorder.
                        await get_instance(self.hass).async_block_till_done()
                batch_end = max(r.end for r in readings)
                latest = batch_end if latest is None else max(latest, batch_end)
            if repair_history:
                self.hass.config_entries.async_update_entry(
                    self._entry,
                    data={
                        **self._entry.data,
                        recovery_progress_key: _floor_hour(window_end).isoformat(),
                    },
                )
            if full and self.hourly_statistics:
                # Floor to the hour so a resumed run re-fetches any partial hour
                self._save_backfill_progress(fuel, _floor_hour(window_end))

        if self.intervals is not None:
            await self.intervals.async_complete(fuel, now)
        if repair_history:
            data = {
                **self._entry.data,
                CONF_INTERVAL_RECOVERY_VERSION: INTERVAL_RECOVERY_VERSION,
            }
            data.pop(recovery_progress_key, None)
            if self.hourly_statistics:
                data[CONF_INTERVAL_HOURLY_RECOVERY_VERSION] = INTERVAL_RECOVERY_VERSION
                data.pop(CONF_INTERVAL_RECOVERY_PROGRESS, None)
            self.hass.config_entries.async_update_entry(self._entry, data=data)
        if uncosted:
            _LOGGER.warning(
                "E.ON Next returned %d of %d %s half-hours without a cost; "
                "they are imported with no cost",
                uncosted,
                total,
                fuel,
            )
        # Each import re-reads the last few days, so the latest whole day is
        # always among these readings. If nothing came back, keep the last one
        if previous_day := _latest_complete_day(days):
            self.previous_day[fuel] = previous_day
        if fuel == "electricity" and self.intervals is not None:
            status = await self.intervals.async_status(fuel)
            return (
                dt_util.parse_datetime(status["readings_through"])
                if status.get("readings_through")
                else None
            )
        if latest is None:
            return self.data.get(fuel) if self.data else None
        return latest

    async def async_reconcile_day(self, day: date) -> None:
        """Re-read one selected local day, without writing hourly statistics."""
        if self.intervals is None:
            raise UpdateFailed("Half-hour storage is disabled")
        start = dt_util.as_utc(dt_util.start_of_local_day(day))
        end = dt_util.as_utc(dt_util.start_of_local_day(day + timedelta(days=1)))
        async with self._import_lock:
            async for _window_end, readings in self._async_iter_readings(
                "electricity", start, end
            ):
                await self.intervals.async_upsert("electricity", readings, None)

    def _write_statistics(
        self,
        fuel: str,
        readings: list[Reading],
        sums: dict[str, float],
        consumption_id: str,
        cost_id: str,
    ) -> None:
        """Write one batch of readings as hourly statistics, advancing `sums`."""
        # Long-term statistics are hourly, so add each pair of half-hours together
        hourly_kwh: dict[datetime, float] = defaultdict(float)
        hourly_cost: dict[datetime, float] = defaultdict(float)
        for reading in readings:
            hour = _floor_hour(reading.start)
            hourly_kwh[hour] += reading.kwh
            if reading.cost is not None:
                hourly_cost[hour] += reading.cost

        kwh_rows: list[StatisticData] = []
        cost_rows: list[StatisticData] = []
        for hour in sorted(hourly_kwh):
            sums[consumption_id] += hourly_kwh[hour]
            sums[cost_id] += hourly_cost.get(hour, 0.0)
            kwh_rows.append(
                StatisticData(
                    start=hour,
                    state=round(hourly_kwh[hour], 3),
                    sum=round(sums[consumption_id], 3),
                )
            )
            cost_rows.append(
                StatisticData(
                    start=hour,
                    state=round(hourly_cost.get(hour, 0.0), 4),
                    sum=round(sums[cost_id], 4),
                )
            )

        label = fuel.capitalize()
        async_add_external_statistics(
            self.hass,
            _metadata(
                consumption_id,
                f"E.ON Next {label} Consumption",
                UnitOfEnergy.KILO_WATT_HOUR,
                "energy",
            ),
            kwh_rows,
        )
        async_add_external_statistics(
            self.hass,
            _metadata(cost_id, f"E.ON Next {label} Cost", CURRENCY, None),
            cost_rows,
        )
        _LOGGER.debug(
            "Imported %d hours of E.ON Next %s readings from %s",
            len(kwh_rows),
            fuel,
            kwh_rows[0]["start"],
        )

    async def _async_sums_before(
        self, when: datetime, stat_ids: set[str]
    ) -> dict[str, float]:
        """Return each statistic's running sum just before `when`."""
        rows = await get_instance(self.hass).async_add_executor_job(
            statistics_during_period,
            self.hass,
            when - timedelta(days=30),
            when,
            stat_ids,
            "hour",
            None,
            {"sum"},
        )
        return {
            stat: float(values[-1]["sum"] or 0.0)
            for stat, values in rows.items()
            if values
        }

    async def _async_iter_readings(
        self, fuel: str, start: datetime, end: datetime
    ) -> AsyncIterator[tuple[datetime, list[Reading]]]:
        """Yield (window end, readings) a week at a time, across every property."""
        # Skip straight to the first reading so a backfill doesn't walk
        # through years of empty weeks before supply started
        firsts: dict[str, datetime] = {}
        for property_id in self._tariffs.property_ids:
            first = await self._async_find_first_reading(property_id, fuel, start, end)
            if first:
                firsts[property_id] = first
        if not firsts:
            return

        # Whole hours, so no hour is split between two windows
        chunk_start = _floor_hour(max(start, min(firsts.values())))
        while chunk_start < end:
            chunk_end = min(chunk_start + timedelta(days=MEASUREMENTS_CHUNK_DAYS), end)
            readings: list[Reading] = []
            for property_id, first in firsts.items():
                if first >= chunk_end:
                    continue
                recover_gaps = fuel == "electricity" and self.intervals is not None
                # One adjacent half-hour brackets a hole at a weekly boundary.
                # Filter overlap before tallying/writing, so it is never counted
                # twice. Stay inside the requested overall history window.
                query_start = (
                    max(start, chunk_start - timedelta(minutes=30))
                    if recover_gaps
                    else chunk_start
                )
                query_end = (
                    min(end, chunk_end + timedelta(minutes=30))
                    if recover_gaps
                    else chunk_end
                )
                chunk = await self._async_query_split_on_timeout(
                    property_id, fuel, query_start, query_end, MEASUREMENTS_PAGE_SIZE
                )
                if any(r.cost is None for r in chunk):
                    chunk = await self._async_refetch_by_day(
                        property_id, fuel, query_start, query_end
                    )
                if recover_gaps:
                    chunk = await self._async_recover_interval_gaps(
                        property_id, fuel, chunk
                    )
                    chunk = [r for r in chunk if chunk_start <= r.start < chunk_end]
                readings += [replace(r, property_id=property_id) for r in chunk]
            yield chunk_end, readings
            chunk_start = chunk_end
            if chunk_start < end:
                await asyncio.sleep(1)  # be gentle during a backfill

    async def _async_recover_interval_gaps(
        self, property_id: str, fuel: str, readings: list[Reading]
    ) -> list[Reading]:
        """Recover small internal holes without inventing supply boundaries.

        E.ON can omit the repeated-hour reading from a whole-day response yet
        return it for an exact UTC half-hour request. UTC traversal distinguishes
        both autumn folds and never invents the spring's nonexistent local hour.
        Only bracketed gaps of at most two hours are probed; no broad scans of
        empty days, future data, or the period before/after a property's supply.
        """
        unique = {(r.start, r.end): r for r in readings}
        ordered = sorted(unique.values(), key=lambda r: r.start)
        attempted = 0
        for left, right in pairwise(ordered):
            gap = right.start - left.end
            if not timedelta() < gap <= timedelta(hours=MAX_RECOVERABLE_GAP_HOURS):
                continue
            if gap % timedelta(minutes=30):
                continue
            missing = left.end
            while missing < right.start and attempted < MAX_GAP_RECOVERY_QUERIES:
                end = missing + timedelta(minutes=30)
                attempted += 1
                await asyncio.sleep(1)
                recovered = await self._async_query_split_on_timeout(
                    property_id, fuel, missing, end, 1
                )
                # Some endpoints include neighboring/boundary rows. Accept only
                # the requested interval; leave a genuine absence visibly missing.
                for reading in recovered:
                    if reading.start == missing and reading.end == end:
                        unique[(reading.start, reading.end)] = reading
                missing = end
        return sorted(unique.values(), key=lambda r: r.start)

    async def _async_refetch_by_day(
        self, property_id: str, fuel: str, start: datetime, end: datetime
    ) -> list[Reading]:
        """Fetch a range one day at a time, which Kraken costs even across a tariff change."""
        readings: list[Reading] = []
        day_start = start
        while day_start < end:
            await asyncio.sleep(1)
            day_end = min(day_start + timedelta(days=1), end)
            readings += await self._async_query_split_on_timeout(
                property_id, fuel, day_start, day_end, MEASUREMENTS_PAGE_SIZE
            )
            day_start = day_end
        return readings

    async def _async_find_first_reading(
        self, property_id: str, fuel: str, start: datetime, end: datetime
    ) -> datetime | None:
        """Return the start of the earliest reading between `start` and `end`.

        Asking for the first reading across the whole range in one query makes
        E.ON's gateway time out on a two-year backfill (HTTP 504), so this
        looks one window at a time, oldest first, and stops at the first
        window that has anything in it. If a window times out, the window is
        halved (down to MEASUREMENTS_MIN_SPLIT_HOURS) and kept at that size
        for the rest of the search.
        """
        window = timedelta(days=MEASUREMENTS_PROBE_DAYS)
        smallest = timedelta(hours=MEASUREMENTS_MIN_SPLIT_HOURS)
        window_start = start
        while window_start < end:
            window_end = min(window_start + window, end)
            try:
                first = await self._async_query_measurements(
                    property_id, fuel, window_start, window_end, 1
                )
            except UpdateFailed as err:
                if not _is_gateway_timeout(err) or window / 2 < smallest:
                    raise
                window = timedelta(
                    hours=int(window.total_seconds() // 3600) // 2
                )  # pragma: no mutate: int(x / 3600) == int(x // 3600) for x > 0
                _LOGGER.info(
                    "E.ON Next timed out looking for the first %s reading; "
                    "searching %s at a time instead",
                    fuel,
                    window,
                )
                await asyncio.sleep(2)
                continue
            if first:
                return first[0].start
            window_start = window_end
            if window_start < end:
                await asyncio.sleep(1)  # be gentle during a backfill
        return None

    async def _async_query_split_on_timeout(
        self, property_id: str, fuel: str, start: datetime, end: datetime, limit: int
    ) -> list[Reading]:
        """Query a range, halving it and retrying if E.ON's gateway times out.

        A 502/503/504 here comes from the nginx gateway in front of Kraken
        giving up on a slow query, not from a bad request, so a smaller range
        usually succeeds. Ranges are split on whole hours so no hour is ever
        divided between two queries, down to MEASUREMENTS_MIN_SPLIT_HOURS;
        below that the error is raised and the import tries again later.
        """
        try:
            return await self._async_query_measurements(
                property_id, fuel, start, end, limit
            )
        except UpdateFailed as err:
            if not _is_gateway_timeout(err):
                raise
            half_hours = (
                int((end - start).total_seconds() // 3600) // 2
            )  # pragma: no mutate: int(x / 3600) == int(x // 3600) for x > 0
            if half_hours < MEASUREMENTS_MIN_SPLIT_HOURS:
                raise
            middle = start + timedelta(hours=half_hours)
            _LOGGER.info(
                "E.ON Next timed out on %s readings %s to %s; retrying as two smaller queries",
                fuel,
                start,
                end,
            )
            await asyncio.sleep(2)
            first_half = await self._async_query_split_on_timeout(
                property_id, fuel, start, middle, limit
            )
            await asyncio.sleep(1)
            return first_half + await self._async_query_split_on_timeout(
                property_id, fuel, middle, end, limit
            )

    async def _async_query_measurements(
        self, property_id: str, fuel: str, start: datetime, end: datetime, limit: int
    ) -> list[Reading]:
        """Return up to `limit` readings per page, following pages until done."""
        readings: list[Reading] = []
        after: str | None = None
        while True:
            data = await self._ev.async_graphql_query(
                QUERY_MEASUREMENTS,
                {
                    "propertyId": property_id,
                    "startAt": start.isoformat(),
                    "endAt": end.isoformat(),
                    "filters": [MEASUREMENT_FILTERS[fuel]],
                    "first": limit,
                    "after": after,
                },
            )
            measurements = (data.get("property") or {}).get("measurements") or {}
            for edge in measurements.get("edges") or []:
                if reading := _parse_reading(edge.get("node") or {}):
                    readings.append(reading)
            page = measurements.get("pageInfo") or {}
            if limit == 1 or not page.get("hasNextPage") or not page.get("endCursor"):
                return readings
            after = page["endCursor"]
