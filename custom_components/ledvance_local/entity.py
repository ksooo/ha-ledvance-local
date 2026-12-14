"""Base class of all entities."""

from __future__ import annotations

from typing import Any

from homeassistant.const import EntityCategory, Platform
from homeassistant.helpers.device_registry import (
    CONNECTION_NETWORK_MAC,
    DeviceInfo,
    format_mac,
)
from homeassistant.helpers.entity import Entity

from .cloud import DataPoint
from .const import DOMAIN
from .mapping import is_relay
from .models import Device

MANUFACTURER = "LEDVANCE"

# Codes with a name in the translations of this platform; others, and these
# on another platform, are named after their code.
TRANSLATED_CODES = {
    "add_ele": Platform.SENSOR,
    "child_lock": Platform.SWITCH,
    "countdown": Platform.NUMBER,
    "cur_current": Platform.SENSOR,
    "cur_power": Platform.SENSOR,
    "cur_voltage": Platform.SENSOR,
    "do_not_disturb": Platform.SWITCH,
    "relay_status": Platform.SELECT,
    "remote_switch": Platform.SWITCH,
}


class LedvanceEntity(Entity):
    """An entity fed by one device's local connection."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _platform: Platform

    def __init__(self, device: Device, dp: DataPoint) -> None:
        """Represent data point dp of device."""
        self._device = device
        self._dp = dp
        info = device.info
        self._attr_unique_id = f"{info.id}_{dp.id}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, info.id)},
            connections=(
                {(CONNECTION_NETWORK_MAC, format_mac(info.mac))} if info.mac else set()
            ),
            name=info.name,
            manufacturer=MANUFACTURER,
            model_id=info.product_id,
        )
        if TRANSLATED_CODES.get(dp.code) == self._platform:
            self._attr_translation_key = dp.code
        else:
            self._attr_name = dp.code.replace("_", " ").capitalize()

    @property
    def available(self) -> bool:
        """Return whether the device is connected."""
        return self._device.local.available

    @property
    def raw_value(self) -> Any:
        """Return the value of the data point as the device reports it."""
        return self._device.local.dps.get(str(self._dp.id))

    def send(self, value: Any) -> None:
        """Set the data point."""
        self._device.local.send({self._dp.id: value})

    async def async_added_to_hass(self) -> None:
        """Follow the device."""
        self.async_on_remove(
            self._device.local.register_listener(self.async_write_ha_state)
        )


class ValueMixin:
    """Converts between the integers of a value data point and real numbers."""

    _dp: DataPoint

    @property
    def _factor(self) -> float:
        return 10 ** -int(self._dp.spec.get("scale", 0))

    def to_native(self, raw: Any) -> float | None:
        """Return the real number for a raw value."""
        if not isinstance(raw, int | float):
            return None
        return raw * self._factor if self._factor != 1 else raw

    def to_raw(self, value: float) -> int:
        """Return the raw value for a real number."""
        return round(value / self._factor)


def entity_category(dp: DataPoint) -> EntityCategory | None:
    """Return the category of a data point that is not the device's purpose."""
    if is_relay(dp.code):
        return None
    return EntityCategory.CONFIG if dp.mode == "rw" else None
