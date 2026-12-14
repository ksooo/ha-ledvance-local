"""Tests for the diagnostics."""

from __future__ import annotations

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ledvance_local.const import DOMAIN
from custom_components.ledvance_local.diagnostics import (
    async_get_config_entry_diagnostics,
    async_get_device_diagnostics,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .conftest import DEVICE_ID, EMAIL


async def test_diagnostics(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Diagnostics show the reported values but no secrets."""
    result = await async_get_config_entry_diagnostics(hass, init_integration)

    assert result["data"]["password"] == "**REDACTED**"
    assert result["data"]["email"] == "**REDACTED**"
    device = result["devices"][0]
    assert device["stored"]["local_key"] == "**REDACTED**"
    assert device["stored"]["mac"] == "**REDACTED**"
    assert device["connection"]["dps"] == {"20": True, "22": 1000, "41": False}
    assert EMAIL not in str(result)

    registry_device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, DEVICE_ID), init_integration.entry_id
    )
    assert (
        await async_get_device_diagnostics(hass, init_integration, registry_device)
        == device
    )
