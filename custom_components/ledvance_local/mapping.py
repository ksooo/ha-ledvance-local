"""Decide which entity represents which data point."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
import re
from typing import Any

from homeassistant.const import Platform

from .cloud import CloudDevice, DataPoint

# Data points the light entity handles, in the order of preference per role.
LIGHT_SWITCH = ("switch_led",)
LIGHT_MODE = ("work_mode",)
LIGHT_BRIGHTNESS = ("bright_value_v2", "bright_value")
LIGHT_TEMPERATURE = ("temp_value_v2", "temp_value")
LIGHT_COLOUR = ("colour_data_v2", "colour_data")
LIGHT_SCENE = ("scene_data_v2", "scene_data")
_LIGHT_CODES = frozenset(
    LIGHT_SWITCH
    + LIGHT_MODE
    + LIGHT_BRIGHTNESS
    + LIGHT_TEMPERATURE
    + LIGHT_COLOUR
    + LIGHT_SCENE
)

# Relays of sockets and strips: "switch", "switch_1", "switch_usb1", ...
_RELAY = re.compile(r"switch(_\d+|_usb\d+)?")


def is_relay(code: str) -> bool:
    """Return whether a code switches a socket or outlet."""
    return _RELAY.fullmatch(code) is not None


def find(device: CloudDevice, codes: tuple[str, ...]) -> DataPoint | None:
    """Return the first data point with one of the codes."""
    by_code = {dp.code: dp for dp in device.data_points.values()}
    return next((by_code[code] for code in codes if code in by_code), None)


NO_ENTITY = "none"
# Lamp settings rarely wanted; they get an entity only when chosen.
_OPT_IN_CODES = frozenset({"countdown", "do_not_disturb", "remote_switch"})


def choices(dp: DataPoint) -> list[Platform]:
    """Return the entity types a data point can be shown as."""
    match dp.type:
        case "bool":
            return [Platform.SWITCH, Platform.BINARY_SENSOR]
        case "value":
            return [Platform.NUMBER, Platform.SENSOR]
        case "enum":
            return [Platform.SELECT, Platform.SENSOR]
        case _:
            return [Platform.SENSOR]


def configurable(device: CloudDevice) -> list[DataPoint]:
    """Return the data points whose entity type can be chosen."""
    claimed = _LIGHT_CODES if find(device, LIGHT_SWITCH) else frozenset()
    return [dp for dp in device.data_points.values() if dp.code not in claimed]


def plan(
    device: CloudDevice, overrides: Mapping[int, str] | None = None
) -> dict[Platform, list[DataPoint]]:
    """Assign the data points of a device to platforms.

    A light gets one entity for all its light data points, listed under its
    switch. Without an override, strings, raw data and write-only data
    points get no entity: the schema does not say how to read them. Neither
    do the settings in _OPT_IN_CODES.
    overrides maps data point ids to a platform or NO_ENTITY.
    """
    overrides = overrides or {}
    platforms: dict[Platform, list[DataPoint]] = defaultdict(list)
    if switch := find(device, LIGHT_SWITCH):
        platforms[Platform.LIGHT].append(switch)

    for dp in configurable(device):
        if (choice := overrides.get(dp.id)) is not None:
            if choice != NO_ENTITY:
                platforms[Platform(choice)].append(dp)
            continue
        if dp.mode == "wr" or dp.code in _OPT_IN_CODES:
            continue
        writable = dp.mode == "rw"
        match dp.type:
            case "bool":
                platform = Platform.SWITCH if writable else Platform.BINARY_SENSOR
            case "value":
                platform = Platform.NUMBER if writable else Platform.SENSOR
            case "enum":
                platform = Platform.SELECT if writable else Platform.SENSOR
            case _:
                continue
        platforms[platform].append(dp)
    return dict(platforms)


# Data points of LEDVANCE lamps, by number, as their cloud schema describes
# them. Used for devices added without the cloud.
_LAMP_DATA_POINTS = {
    20: ("switch_led", "rw", "bool", {}),
    21: ("work_mode", "rw", "enum", {"range": ["white", "colour", "scene", "music"]}),
    22: (
        "bright_value",
        "rw",
        "value",
        {"min": 10, "max": 1000, "scale": 0, "step": 1},
    ),
    23: ("temp_value", "rw", "value", {"min": 0, "max": 1000, "scale": 0, "step": 1}),
    24: ("colour_data", "rw", "string", {}),
    25: ("scene_data", "rw", "string", {}),
    26: (
        "countdown",
        "rw",
        "value",
        {"min": 0, "max": 86400, "scale": 0, "step": 1, "unit": "s"},
    ),
    34: ("do_not_disturb", "rw", "bool", {}),
    41: ("remote_switch", "rw", "bool", {}),
}


def guess_data_points(dps: Mapping[str, Any]) -> dict[int, DataPoint]:
    """Return data points for the values a device reports, without a schema.

    A device with a bool at 20 and a work mode at 21 is taken for a lamp.
    Other data points are named after their number and typed by their value.
    """
    lamp = isinstance(dps.get("20"), bool) and "21" in dps
    data_points = {}
    for key, value in dps.items():
        if not key.isdigit():
            continue
        dp_id = int(key)
        if lamp and dp_id in _LAMP_DATA_POINTS:
            code, mode, dp_type, spec = _LAMP_DATA_POINTS[dp_id]
        elif isinstance(value, bool):
            code, mode, dp_type, spec = f"dp_{dp_id}", "rw", "bool", {}
        elif isinstance(value, int):
            spec = {"min": 0, "max": 2**31 - 1, "scale": 0, "step": 1}
            code, mode, dp_type = f"dp_{dp_id}", "rw", "value"
        else:
            code, mode, dp_type, spec = f"dp_{dp_id}", "ro", "string", {}
        data_points[dp_id] = DataPoint(
            id=dp_id, code=code, mode=mode, type=dp_type, spec=spec
        )
    return data_points
