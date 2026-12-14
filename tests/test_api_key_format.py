"""Tests for the API key format check in the config flow."""

from unittest.mock import AsyncMock, patch

import pytest

from custom_components.eon_next_home.config_flow import (
    EonNextHomeConfigFlow,
    normalise_api_key,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("sk_live_abc123", "sk_live_abc123"),
        ("  sk_live_abc123\n", "sk_live_abc123"),
        ('"sk_live_abc123"', "sk_live_abc123"),
        ("'sk_live_abc123' ", "sk_live_abc123"),
    ],
)
def test_normalise_api_key(raw: str, expected: str) -> None:
    """Whitespace and quotes picked up when copying are removed."""
    assert normalise_api_key(raw) == expected


@pytest.mark.parametrize(
    "bad_key",
    [
        "",
        "A-1234ABCD",
        "eyJhbGciOiJSUzI1NiJ9.e30.sig",
        "Bearer eyJhbGci",
        "sk_test_abc",
    ],
)
async def test_wrong_format_is_rejected_without_calling_eon(hass, bad_key: str) -> None:
    """A value that isn't an sk_live_ key gets a field error and no API call."""
    flow = EonNextHomeConfigFlow()
    flow.hass = hass
    errors: dict[str, str] = {}
    with patch(
        "custom_components.eon_next_home.config_flow.async_obtain_token",
        new=AsyncMock(),
    ) as obtain:
        assert await flow._try_authenticate(bad_key, errors) is None
    obtain.assert_not_called()
    assert errors == {"api_key": "invalid_key_format"}


async def test_masked_key_gets_its_own_error(hass) -> None:
    """The hidden form E.ON shows for an existing key is called out clearly."""
    flow = EonNextHomeConfigFlow()
    flow.hass = hass
    errors: dict[str, str] = {}
    assert await flow._try_authenticate("sk_live_AbCd" + "*" * 28, errors) is None
    assert errors == {"api_key": "masked_key"}


async def test_valid_format_goes_to_eon(hass) -> None:
    """A tidy sk_live_ key is passed on to E.ON Next, trimmed."""
    flow = EonNextHomeConfigFlow()
    flow.hass = hass
    errors: dict[str, str] = {}
    with (
        patch(
            "custom_components.eon_next_home.config_flow.async_obtain_token",
            new=AsyncMock(return_value=("token", 123)),
        ) as obtain,
        patch(
            "custom_components.eon_next_home.config_flow.async_get_account_numbers",
            new=AsyncMock(return_value=["A-1"]),
        ),
    ):
        data = await flow._try_authenticate(' "sk_live_abc" ', errors)
    assert errors == {}
    assert data["api_key"] == "sk_live_abc"
    assert obtain.await_args.args[1] == "sk_live_abc"


async def test_reconfigure_with_badly_formatted_stored_key_aborts_invalid_auth(
    recorder_mock, hass, enable_custom_integrations
) -> None:
    """Reconfigure reports invalid_auth, not unknown, for an unusable stored key."""
    from homeassistant import config_entries
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.eon_next_home.const import DOMAIN

    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="A-1",
        data={"account_number": "A-1", "api_key": ""},
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": config_entries.SOURCE_RECONFIGURE,
            "entry_id": entry.entry_id,
        },
    )
    assert result["type"] == "abort"
    assert result["reason"] == "invalid_auth"
