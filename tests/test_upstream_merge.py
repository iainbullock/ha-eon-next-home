"""Integration checks at the boundary between upstream 1.7 and fork modes."""

import copy
import time
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from test_energy import ACCOUNT, TARIFFS, FakeKraken, _half_hours, _no_sleep
from test_energy_units import _consumption
from test_no_plan import _data

from custom_components.eon_next_home.const import DOMAIN


class ElectricityEV(FakeKraken):
    async def query(self, owner, query, variables=None):
        if "GetEVData" in query:
            return {**_data(), "flexPlannedDispatches": []}
        if "GetDispatches" in query:
            return {"flexPlannedDispatches": []}
        if "GetTariffs" in query:
            tariffs = copy.deepcopy(TARIFFS)
            tariffs["account"]["gasAgreements"] = []
            return tariffs
        if any(
            name in query
            for name in ("GetChargingHistory", "GetMeterInfo", "GetDataPreferences")
        ):
            return {}
        return await super().query(owner, query, variables)


@patch("custom_components.eon_next_home.energy.asyncio.sleep", _no_sleep)
async def test_half_hour_only_keeps_existing_ids_and_new_no_plan_sensor(
    recorder_mock, hass, enable_custom_integrations, freezer
):
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/London"))
    freezer.move_to("2026-12-04T22:00:00Z")
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=ACCOUNT,
        options={"consumption_storage": "half_hourly"},
        data={
            "api_key": "test",
            "token": "t",
            "token_expiry": int(time.time()) + 365 * 86400,
            "account_number": ACCOUNT,
        },
    )
    entry.add_to_hass(hass)
    old_device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, f"{ACCOUNT}_energy")},
        name="E.ON Next Energy",
    )
    registry = er.async_get(hass)
    old_rate = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{ACCOUNT}_electricity_current_rate",
        config_entry=entry,
        device_id=old_device.id,
        suggested_object_id="house_e_on_next_energy_electricity_current_rate",
    )
    fake = ElectricityEV()
    fake.readings["electricity"] = _half_hours(
        datetime(2026, 12, 3, tzinfo=UTC), 48, 0.5, 6.5
    )
    with (
        patch(
            "custom_components.eon_next_home.coordinator.EonNextEVCoordinator.async_graphql_query",
            new=lambda self, q, v=None: fake.query(self, q, v),
        ),
        patch(
            "custom_components.eon_next_home.energy.get_instance",
            side_effect=AssertionError("half-hour import accessed recorder"),
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        data = hass.data[DOMAIN][entry.entry_id]
        assert entry.options["consumption_storage"] == "half_hourly"
        assert not data.consumption.hourly_statistics
        assert (
            await data.consumption.intervals.async_query_day(
                datetime(2026, 12, 3).date()
            )
        )["kwh"] == 24
        assert registry.async_get(old_rate.entity_id).entity_id == old_rate.entity_id
        assert registry.async_get(old_rate.entity_id).device_id != old_device.id
        assert hass.states.get(old_rate.entity_id) is not None
        ids = [
            e.unique_id
            for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        ]
        assert not any("_gas_" in name for name in ids)
        no_plan = registry.async_get_entity_id(
            "binary_sensor", DOMAIN, f"{ACCOUNT}_no_plan"
        )
        battery = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{ACCOUNT}_battery_level"
        )
        assert hass.states.get(no_plan).state == "off"
        assert float(hass.states.get(battery).state) == 65
        freezer.move_to("2026-12-04T22:15:01Z")
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done(wait_background_tasks=True)
        assert hass.states.get(no_plan).state == "on"


async def test_store_failure_is_not_hidden_as_a_rate_limit(hass):
    coord = _consumption(hass)
    coord._async_import_fuel = AsyncMock(side_effect=OSError("test storage failure"))
    await coord.async_refresh()
    assert not coord.last_update_success
    assert coord.import_failed
    assert "statistics_version" not in coord._entry.data
    assert coord.update_interval == timedelta(minutes=60)
