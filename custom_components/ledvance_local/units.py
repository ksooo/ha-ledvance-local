"""Units and device classes of value data points."""

from __future__ import annotations

from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import (
    PERCENTAGE,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTemperature,
    UnitOfTime,
)

from .cloud import DataPoint

# Units as Tuya schemas spell them.
_UNITS = {
    "%": PERCENTAGE,
    "s": UnitOfTime.SECONDS,
    "min": UnitOfTime.MINUTES,
    "h": UnitOfTime.HOURS,
    "w": UnitOfPower.WATT,
    "kw": UnitOfPower.KILO_WATT,
    "ma": UnitOfElectricCurrent.MILLIAMPERE,
    "a": UnitOfElectricCurrent.AMPERE,
    "v": UnitOfElectricPotential.VOLT,
    "kwh": UnitOfEnergy.KILO_WATT_HOUR,
    "kw·h": UnitOfEnergy.KILO_WATT_HOUR,
    "wh": UnitOfEnergy.WATT_HOUR,
    "℃": UnitOfTemperature.CELSIUS,
    "°c": UnitOfTemperature.CELSIUS,
}

# Device and state class per unit, for sensors.
_SENSOR_CLASSES: dict[str, tuple[SensorDeviceClass, SensorStateClass]] = {
    UnitOfPower.WATT: (SensorDeviceClass.POWER, SensorStateClass.MEASUREMENT),
    UnitOfPower.KILO_WATT: (SensorDeviceClass.POWER, SensorStateClass.MEASUREMENT),
    UnitOfElectricCurrent.MILLIAMPERE: (
        SensorDeviceClass.CURRENT,
        SensorStateClass.MEASUREMENT,
    ),
    UnitOfElectricCurrent.AMPERE: (
        SensorDeviceClass.CURRENT,
        SensorStateClass.MEASUREMENT,
    ),
    UnitOfElectricPotential.VOLT: (
        SensorDeviceClass.VOLTAGE,
        SensorStateClass.MEASUREMENT,
    ),
    UnitOfEnergy.KILO_WATT_HOUR: (
        SensorDeviceClass.ENERGY,
        SensorStateClass.TOTAL_INCREASING,
    ),
    UnitOfEnergy.WATT_HOUR: (
        SensorDeviceClass.ENERGY,
        SensorStateClass.TOTAL_INCREASING,
    ),
    UnitOfTemperature.CELSIUS: (
        SensorDeviceClass.TEMPERATURE,
        SensorStateClass.MEASUREMENT,
    ),
}


def native_unit(dp: DataPoint) -> str | None:
    """Return Home Assistant's spelling of the unit of a data point."""
    unit = str(dp.spec.get("unit", "")).strip()
    return _UNITS.get(unit.lower(), unit or None)


def sensor_classes(
    unit: str | None,
) -> tuple[SensorDeviceClass | None, SensorStateClass | None]:
    """Return device and state class for a sensor in this unit."""
    if unit in _SENSOR_CLASSES:
        return _SENSOR_CLASSES[unit]
    return None, SensorStateClass.MEASUREMENT if unit else None
