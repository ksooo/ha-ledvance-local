"""Switches: relays of sockets and writable on/off settings."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .cloud import DataPoint
from .entity import LedvanceEntity, entity_category
from .mapping import is_relay, plan
from .models import Device, LedvanceConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LedvanceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a switch for every writable bool data point."""
    async_add_entities(
        LedvanceSwitch(device, dp)
        for device in entry.runtime_data.devices.values()
        for dp in plan(device.info, device.overrides).get(Platform.SWITCH, [])
    )


class LedvanceSwitch(LedvanceEntity, SwitchEntity):
    """A writable bool data point."""

    _platform = Platform.SWITCH

    def __init__(self, device: Device, dp: DataPoint) -> None:
        """Represent data point dp of device."""
        super().__init__(device, dp)
        self._attr_entity_category = entity_category(dp)
        if is_relay(dp.code):
            self._attr_device_class = SwitchDeviceClass.OUTLET
            if dp.code == "switch":
                self._attr_name = None

    @property
    def is_on(self) -> bool | None:
        """Return the state."""
        value = self.raw_value
        return value if isinstance(value, bool) else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Switch on."""
        self.send(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Switch off."""
        self.send(False)
