"""Sensors: read-only data points."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .cloud import DataPoint
from .entity import LedvanceEntity, ValueMixin
from .mapping import plan
from .models import Device, LedvanceConfigEntry
from .units import native_unit, sensor_classes

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LedvanceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a sensor for every read-only data point."""
    async_add_entities(
        LedvanceSensor(device, dp)
        for device in entry.runtime_data.devices.values()
        for dp in plan(device.info, device.overrides).get(Platform.SENSOR, [])
    )


class LedvanceSensor(ValueMixin, LedvanceEntity, SensorEntity):
    """A read-only data point."""

    _platform = Platform.SENSOR

    def __init__(self, device: Device, dp: DataPoint) -> None:
        """Represent data point dp of device."""
        super().__init__(device, dp)
        if dp.type == "enum":
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_options = [str(option) for option in dp.spec.get("range", [])]
            return
        if dp.type != "value":
            return
        unit = native_unit(dp)
        self._attr_native_unit_of_measurement = unit
        self._attr_device_class, self._attr_state_class = sensor_classes(unit)

    @property
    def native_value(self) -> Any:
        """Return the value."""
        value = self.raw_value
        match self._dp.type:
            case "enum":
                return value if value in (self._attr_options or []) else None
            case "value":
                return self.to_native(value)
            case _:
                return None if value is None else str(value)
