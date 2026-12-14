"""Data shared by the platforms of a config entry."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from typing import Any

from homeassistant.config_entries import ConfigEntry

from .cloud import CloudDevice, DataPoint, LedvanceCloud
from .device import LocalDevice
from .discovery import Discovery


@dataclass(slots=True)
class Device:
    """A device as the cloud describes it, and its local connection."""

    info: CloudDevice
    local: LocalDevice
    # Entity type chosen per data point id, see mapping.plan().
    overrides: Mapping[int, str] = field(default_factory=dict)


@dataclass(slots=True)
class RuntimeData:
    """What the platforms need from a config entry."""

    devices: dict[str, Device] = field(default_factory=dict)
    cloud: LedvanceCloud | None = None
    discovery: Discovery | None = None
    # Monotonic time of the last cloud sync, to limit retries on key errors.
    last_sync: float = 0.0
    # Keys the cloud confirmed after a device rejected them, by device id.
    checked_keys: dict[str, str] = field(default_factory=dict)


type LedvanceConfigEntry = ConfigEntry[RuntimeData]


def device_to_dict(device: CloudDevice) -> dict[str, Any]:
    """Return a device in a form config entries can store."""
    data = asdict(device)
    data["data_points"] = [asdict(dp) for dp in device.data_points.values()]
    return data


def device_from_dict(data: dict[str, Any]) -> CloudDevice:
    """Return a device stored by device_to_dict()."""
    data_points = {dp["id"]: DataPoint(**dp) for dp in data["data_points"]}
    return CloudDevice(
        id=data["id"],
        name=data["name"],
        local_key=data["local_key"],
        category=data["category"],
        product_id=data["product_id"],
        mac=data["mac"],
        data_points=data_points,
    )
