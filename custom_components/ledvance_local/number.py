"""Numbers: writable value data points."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .cloud import DataPoint
from .entity import LedvanceEntity, ValueMixin, entity_category
from .mapping import plan
from .models import Device, LedvanceConfigEntry
from .units import native_unit

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LedvanceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a number for every writable value data point."""
    async_add_entities(
        LedvanceNumber(device, dp)
        for device in entry.runtime_data.devices.values()
        for dp in plan(device.info, device.overrides).get(Platform.NUMBER, [])
    )


class LedvanceNumber(ValueMixin, LedvanceEntity, NumberEntity):
    """A writable value data point."""

    _platform = Platform.NUMBER

    _attr_mode = NumberMode.BOX

    def __init__(self, device: Device, dp: DataPoint) -> None:
        """Represent data point dp of device."""
        super().__init__(device, dp)
        self._attr_entity_category = entity_category(dp)
        self._attr_native_min_value = self.to_native(dp.spec.get("min", 0))
        self._attr_native_max_value = self.to_native(dp.spec.get("max", 100))
        self._attr_native_step = self.to_native(dp.spec.get("step", 1))
        self._attr_native_unit_of_measurement = native_unit(dp)

    @property
    def native_value(self) -> float | None:
        """Return the value."""
        return self.to_native(self.raw_value)

    async def async_set_native_value(self, value: float) -> None:
        """Set the value."""
        self.send(self.to_raw(value))
