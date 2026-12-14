"""Selects: writable enum data points."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .cloud import DataPoint
from .entity import LedvanceEntity, entity_category
from .mapping import plan
from .models import Device, LedvanceConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LedvanceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a select for every writable enum data point."""
    async_add_entities(
        LedvanceSelect(device, dp)
        for device in entry.runtime_data.devices.values()
        for dp in plan(device.info, device.overrides).get(Platform.SELECT, [])
    )


class LedvanceSelect(LedvanceEntity, SelectEntity):
    """A writable enum data point."""

    _platform = Platform.SELECT

    def __init__(self, device: Device, dp: DataPoint) -> None:
        """Represent data point dp of device."""
        super().__init__(device, dp)
        self._attr_entity_category = entity_category(dp)
        self._attr_options = [str(option) for option in dp.spec.get("range", [])]

    @property
    def current_option(self) -> str | None:
        """Return the selected option."""
        value = self.raw_value
        return value if value in self._attr_options else None

    async def async_select_option(self, option: str) -> None:
        """Select an option."""
        self.send(option)
