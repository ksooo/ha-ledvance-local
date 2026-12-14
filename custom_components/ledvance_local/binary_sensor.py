"""Binary sensors: read-only bool data points."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import LedvanceEntity
from .mapping import plan
from .models import LedvanceConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LedvanceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a binary sensor for every read-only bool data point."""
    async_add_entities(
        LedvanceBinarySensor(device, dp)
        for device in entry.runtime_data.devices.values()
        for dp in plan(device.info, device.overrides).get(Platform.BINARY_SENSOR, [])
    )


class LedvanceBinarySensor(LedvanceEntity, BinarySensorEntity):
    """A read-only bool data point."""

    _platform = Platform.BINARY_SENSOR

    @property
    def is_on(self) -> bool | None:
        """Return the state."""
        value = self.raw_value
        return value if isinstance(value, bool) else None
