"""Half-hour persistence, DST and disabled-recorder regression tests."""

from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.util import dt as dt_util
from test_energy import FakeKraken, _half_hours, _no_sleep, _setup

from custom_components.eon_next_home.const import DOMAIN
from custom_components.eon_next_home.energy import Reading
from custom_components.eon_next_home.intervals import IntervalStore


@pytest.mark.parametrize(
    ("day", "count"), [(date(2026, 3, 29), 46), (date(2026, 10, 25), 50)]
)
async def test_dst_and_idempotent_reconciliation(hass, day, count):
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/London"))
    start = dt_util.as_utc(dt_util.start_of_local_day(day))
    rows = [
        Reading(
            start + timedelta(minutes=30 * i),
            start + timedelta(minutes=30 * (i + 1)),
            0.5,
            0.0325,
            "p1",
        )
        for i in range(count)
    ]
    store = IntervalStore(hass, "test")
    end = rows[-1].end
    await store.async_upsert("electricity", rows, end)
    await store.async_upsert("electricity", rows, end)
    result = await store.async_query_day(day)
    assert len(result["intervals"]) == count
    assert result["expected_intervals_per_property"] == count
    assert result["missing_intervals"] == {"p1": []}
    assert result["usage_complete"]
    assert result["cost_complete"]
    assert result["kwh"] == count * 0.5
    assert result["cost"] == pytest.approx(count * 0.0325)
    assert all(r["effective_p_per_kwh"] == 6.5 for r in result["intervals"])
    # A newly constructed object recovers persisted data, including both folds.
    restored = await IntervalStore(hass, "test").async_query_day(day)
    assert restored == result
    if count == 50:
        labels = [r["local_start"] for r in result["intervals"]]
        assert any("01:00:00+01:00" in v for v in labels)
        assert any("01:00:00+00:00" in v for v in labels)


async def test_pending_zero_gaps_and_property_identity(hass):
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/London"))
    start = datetime(2026, 12, 8, 8, tzinfo=UTC)
    end = start + timedelta(minutes=30)
    rows = [Reading(start, end, 0, 0, "p1"), Reading(start, end, 1, None, "p2")]
    store = IntervalStore(hass, "test")
    await store.async_upsert("electricity", rows, end)
    result = await store.async_query_day(start.date())
    assert result["cost"] is None
    assert not result["usage_complete"]
    assert not result["cost_complete"]
    assert result["known_cost"] == 0
    assert result["pending_cost_count"] == 1
    assert result["intervals"][0]["effective_p_per_kwh"] is None
    assert len(result["missing_intervals"]["p1"]) == 47
    await store.async_upsert("electricity", [Reading(start, end, 1, 0.065, "p2")], end)
    result = await store.async_query_day(start.date())
    assert len(result["intervals"]) == 2
    assert result["cost"] == 0.065
    assert result["pending_cost_count"] == 0
    empty = await store.async_query_day(date(2025, 11, 25))
    assert empty["has_readings"] is False
    assert empty["kwh"] is None
    assert empty["cost"] is None


@patch("custom_components.eon_next_home.energy.asyncio.sleep", _no_sleep)
async def test_disabled_hourly_keeps_sensors_and_store(
    recorder_mock, hass, enable_custom_integrations, freezer
):
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/London"))
    freezer.move_to("2026-12-08T12:00:00+00:00")
    fake = FakeKraken()
    fake.readings["electricity"] = _half_hours(
        datetime(2026, 12, 6, tzinfo=UTC), 96, 0.5, 6.5
    )
    # Recorder dependency may load, but disabled import must never access it.
    with (
        patch(
            "custom_components.eon_next_home.energy.EonNextConsumptionCoordinator._write_statistics"
        ) as write,
        patch(
            "custom_components.eon_next_home.energy.get_instance",
            side_effect=AssertionError("recorder accessed"),
        ),
    ):
        entry = await _setup(hass, fake, {"hourly_statistics": False})
        data = hass.data[DOMAIN][entry.entry_id]
        assert data.consumption.last_update_success
        assert "statistics_version" not in entry.data
        assert "backfill_progress" not in entry.data
        assert data.consumption.previous_day["electricity"].kwh == 24
        assert (
            hass.states.get(
                "binary_sensor.e_on_next_energy_electricity_readings_stale"
            ).state
            == "off"
        )
        result = await data.consumption.intervals.async_query_day(date(2026, 12, 7))
        assert len(result["intervals"]) == 48
        assert result["readings_through"] == "2026-12-08T00:00:00+00:00"
        assert result["backfill_complete"]
        with patch.object(
            data.ev,
            "async_graphql_query",
            new=lambda q, v=None: fake.query(data.ev, q, v),
        ):
            await data.consumption.async_refresh()
        assert (await data.consumption.intervals.async_query_day(date(2026, 12, 7)))[
            "kwh"
        ] == 24
        write.assert_not_called()


async def test_transaction_rollback_and_cursor(hass):
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/London"))
    store = IntervalStore(hass, "test")
    start = datetime(2026, 12, 8, tzinfo=UTC)
    await store.async_upsert(
        "electricity",
        [Reading(start, start + timedelta(minutes=30), 1, None, "p")],
        start,
    )
    import sqlite3

    with pytest.raises(sqlite3.IntegrityError):
        await store.async_upsert(
            "electricity",
            [Reading(start, start + timedelta(minutes=30), None, None, "p")],
            start + timedelta(days=1),
        )
    status = await store.async_status("electricity")
    assert status["cursor"] == start.isoformat()
    assert (await store.async_query_day(start.date()))["kwh"] == 1


async def test_websocket_query(hass, hass_ws_client, hass_admin_user):
    from types import SimpleNamespace

    from custom_components.eon_next_home.intervals import async_register_interval_query

    store = IntervalStore(hass, "test")
    reconcile = AsyncMock()
    hass.data[DOMAIN] = {
        "test": SimpleNamespace(
            consumption=SimpleNamespace(intervals=store, async_reconcile_day=reconcile)
        )
    }
    async_register_interval_query(hass)
    client = await hass_ws_client(hass)
    await client.send_json(
        {
            "id": 1,
            "type": f"{DOMAIN}/electricity_intervals",
            "config_entry_id": "test",
            "date": "2026-12-08",
            "refresh": True,
        }
    )
    response = await client.receive_json()
    assert response["success"]
    assert response["result"]["has_readings"] is False
    reconcile.assert_awaited_once_with(date(2026, 12, 8))
    await client.send_json(
        {
            "id": 2,
            "type": f"{DOMAIN}/electricity_intervals",
            "config_entry_id": "test",
            "date": "garbage",
        }
    )
    assert (await client.receive_json())["error"]["code"] == "invalid_date"


@pytest.mark.parametrize("amount", [None, "not-a-number", "NaN", "Infinity"])
def test_missing_or_invalid_supplier_cost_is_pending(amount):
    from custom_components.eon_next_home.energy import _parse_reading

    row = _half_hours(datetime(2026, 12, 8, 8, tzinfo=UTC), 1, 0.5, 6.5)[0]
    row["metaData"]["statistics"][1]["costInclTax"]["estimatedAmount"] = amount
    assert _parse_reading(row).cost is None


async def test_non_admin_cannot_refresh(
    hass, hass_ws_client, hass_read_only_access_token
):
    from types import SimpleNamespace

    from custom_components.eon_next_home.intervals import async_register_interval_query

    store = IntervalStore(hass, "test")
    reconcile = AsyncMock()
    hass.data[DOMAIN] = {
        "test": SimpleNamespace(
            consumption=SimpleNamespace(intervals=store, async_reconcile_day=reconcile)
        )
    }
    async_register_interval_query(hass)
    client = await hass_ws_client(hass, access_token=hass_read_only_access_token)
    await client.send_json(
        {
            "id": 1,
            "type": f"{DOMAIN}/electricity_intervals",
            "config_entry_id": "test",
            "date": "2026-12-08",
            "refresh": True,
        }
    )
    result = await client.receive_json()
    assert result["error"]["code"] == "unauthorized"
    reconcile.assert_not_awaited()


async def test_manual_reconciliation_does_not_advance_backfill_cursor(hass):
    store = IntervalStore(hass, "test")
    start = datetime(2025, 11, 26, tzinfo=UTC)
    await store.async_upsert("electricity", [], start)
    future = datetime(2026, 12, 8, 8, tzinfo=UTC)
    await store.async_upsert(
        "electricity",
        [Reading(future, future + timedelta(minutes=30), 1, None, "p")],
        None,
    )
    assert (await store.async_status("electricity"))["cursor"] == start.isoformat()
