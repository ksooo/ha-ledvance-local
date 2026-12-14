"""Diagnostics: stored devices and the data points they report."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntry

from .const import CONF_DEVICES, DOMAIN
from .models import LedvanceConfigEntry

TO_REDACT = {CONF_EMAIL, CONF_PASSWORD, "local_key", "mac"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: LedvanceConfigEntry
) -> dict[str, Any]:
    """Return all devices of the entry."""
    return {
        "data": async_redact_data(
            {key: value for key, value in entry.data.items() if key != CONF_DEVICES},
            TO_REDACT,
        ),
        "devices": [
            _device(entry, device_id) for device_id in entry.data.get(CONF_DEVICES, {})
        ],
    }


async def async_get_device_diagnostics(
    hass: HomeAssistant, entry: LedvanceConfigEntry, device: DeviceEntry
) -> dict[str, Any]:
    """Return one device."""
    device_id = next(
        identifier for domain, identifier in device.identifiers if domain == DOMAIN
    )
    return _device(entry, device_id)


def _device(entry: LedvanceConfigEntry, device_id: str) -> dict[str, Any]:
    result: dict[str, Any] = {
        "stored": async_redact_data(entry.data[CONF_DEVICES][device_id], TO_REDACT)
    }
    if device := entry.runtime_data.devices.get(device_id):
        result["connection"] = {
            "available": device.local.available,
            "host": device.local.host,
            "dps": device.local.dps,
        }
    return result
