"""Tests for the entities built from product schemas."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock

import pytest

from custom_components.ledvance_local import light
from custom_components.ledvance_local.cloud import CloudDevice, parse_schema
from custom_components.ledvance_local.device import LocalDevice
from custom_components.ledvance_local.light import (
    LedvanceLight,
    decode_colour,
    encode_colour,
)
from custom_components.ledvance_local.mapping import guess_data_points, plan
from custom_components.ledvance_local.models import Device, RuntimeData
from custom_components.ledvance_local.number import LedvanceNumber
from custom_components.ledvance_local.scenes import SCENES_RGBW
from custom_components.ledvance_local.select import LedvanceSelect
from custom_components.ledvance_local.sensor import LedvanceSensor
from custom_components.ledvance_local.switch import LedvanceSwitch
from homeassistant.components.light import EFFECT_OFF, ColorMode, LightEntityFeature
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import EntityCategory, Platform, UnitOfPower
from homeassistant.core import HomeAssistant


def dp(dp_id: int, code: str, dp_type: str, mode: str = "rw", **spec: Any) -> dict:
    """Return a schema entry."""
    return {
        "id": dp_id,
        "code": code,
        "mode": mode,
        "property": {"type": dp_type, **spec},
    }


LIGHT_COMMON = [
    dp(20, "switch_led", "bool"),
    dp(21, "work_mode", "enum", range=["white", "colour", "scene", "music"]),
    dp(22, "bright_value", "value", min=10, max=1000, scale=0, step=1),
    dp(25, "scene_data", "string", maxlen=255),
    dp(26, "countdown", "value", unit="s", min=0, max=86400, scale=0, step=1),
    dp(28, "control_data", "string", "wr", maxlen=255),
    dp(30, "rhythm_mode", "raw", maxlen=255),
    dp(41, "remote_switch", "bool"),
]
TEMPERATURE = dp(23, "temp_value", "value", min=0, max=1000, scale=0, step=1)

# Schemas of the products in the account the integration was developed with.
FILAMENT = LIGHT_COMMON
DESK_LAMP = [*LIGHT_COMMON, TEMPERATURE]
RGBW = [
    *LIGHT_COMMON,
    TEMPERATURE,
    dp(24, "colour_data", "string", maxlen=255),
    dp(27, "music_data", "string", "wr", maxlen=255),
    dp(34, "do_not_disturb", "bool"),
]
SOCKET = [
    dp(1, "switch_1", "bool"),
    dp(9, "countdown_1", "value", min=0, max=86400, scale=0, step=1),
    dp(18, "cur_current", "value", "ro", unit="mA", min=0, max=30000, scale=0),
    dp(19, "cur_power", "value", "ro", unit="W", min=0, max=50000, scale=1),
    dp(20, "cur_voltage", "value", "ro", unit="V", min=0, max=5000, scale=1),
    dp(17, "add_ele", "value", "ro", unit="kwh", min=0, max=50000, scale=3),
    dp(38, "relay_status", "enum", range=["power_off", "power_on", "last"]),
    dp(41, "child_lock", "bool"),
    dp(42, "fault", "bitmap", "ro", label=["ov_cr"]),
]


def make_device(schema: list[dict], dps: dict[str, Any] | None = None) -> Device:
    """Return a connected device with this schema and these values."""
    info = CloudDevice(
        id="bf0123456789abcdefghij",
        name="Lamp",
        local_key="0123456789abcdef",
        category="dj",
        product_id="product",
        mac="aa:bb:cc:dd:ee:ff",
        data_points=parse_schema(json.dumps(schema)),
    )
    local = MagicMock(spec=LocalDevice)
    local.dps = dict(dps or {})
    local.available = True
    return Device(info, local)


def ids(device: Device) -> dict[Platform, list[int]]:
    """Return the data point ids per platform."""
    return {
        platform: [dp.id for dp in dps] for platform, dps in plan(device.info).items()
    }


def test_plan_light() -> None:
    """Light data points form one light; the lamp's other ones get nothing."""
    assert ids(make_device(RGBW)) == {Platform.LIGHT: [20]}


def test_plan_overrides() -> None:
    """Entity types chosen by the user replace the automatic ones.

    The lamp's own data points stay with the light.
    """
    device = make_device(RGBW)
    platforms = plan(
        device.info, {26: "number", 34: "binary_sensor", 41: "none", 25: "sensor"}
    )

    assert {p: [dp.id for dp in dps] for p, dps in platforms.items()} == {
        Platform.LIGHT: [20],
        Platform.NUMBER: [26],
        Platform.BINARY_SENSOR: [34],
    }


def test_guess_lamp() -> None:
    """A lamp added without the cloud gets its usual data points."""
    data_points = guess_data_points(
        {"20": True, "21": "white", "22": 500, "24": "", "26": 0, "7": 3, "8": "a"}
    )

    assert {dp.id: (dp.code, dp.type) for dp in data_points.values()} == {
        20: ("switch_led", "bool"),
        21: ("work_mode", "enum"),
        22: ("bright_value", "value"),
        24: ("colour_data", "string"),
        26: ("countdown", "value"),
        7: ("dp_7", "value"),
        8: ("dp_8", "string"),
    }


def test_guess_other_device() -> None:
    """Without a lamp's data points, numbers 20 and up are not taken for one."""
    data_points = guess_data_points({"20": True, "22": 5})

    assert [dp.code for dp in data_points.values()] == ["dp_20", "dp_22"]


def test_plan_socket() -> None:
    """Data points without a light become entities by type and mode."""
    assert ids(make_device(SOCKET)) == {
        Platform.SWITCH: [1, 41],
        Platform.NUMBER: [9],
        Platform.SENSOR: [18, 19, 20, 17],
        Platform.SELECT: [38],
    }


@pytest.mark.parametrize(
    ("schema", "modes"),
    [
        (FILAMENT, {ColorMode.BRIGHTNESS}),
        (DESK_LAMP, {ColorMode.COLOR_TEMP}),
        (RGBW, {ColorMode.HS, ColorMode.COLOR_TEMP}),
    ],
)
def test_color_modes(schema: list[dict], modes: set[ColorMode]) -> None:
    """The color modes follow the data points of the product."""
    device = make_device(schema)
    entity = LedvanceLight(device, device.info.data_points[20])
    assert entity.supported_color_modes == modes


def rgbw(dps: dict[str, Any]) -> tuple[Device, LedvanceLight]:
    """Return an RGBW lamp in this state and its light."""
    device = make_device(RGBW, dps)
    return device, LedvanceLight(device, device.info.data_points[20])


def test_white_state() -> None:
    """In white mode brightness and temperature come from their data points."""
    _, entity = rgbw({"20": True, "21": "white", "22": 1000, "23": 0})

    assert entity.is_on
    assert entity.color_mode == ColorMode.COLOR_TEMP
    assert entity.brightness == 255
    assert entity.color_temp_kelvin == 2700
    assert entity.unique_id == "bf0123456789abcdefghij_20"
    assert entity.name is None


def test_colour_state() -> None:
    """In colour mode the colour data carries hue, saturation and brightness."""
    _, entity = rgbw({"20": True, "21": "colour", "24": "0078032001f4"})

    assert entity.color_mode == ColorMode.HS
    assert entity.hs_color == (120, 80)
    assert entity.brightness == 128


async def test_turn_on_colour() -> None:
    """Choosing a colour switches to colour mode."""
    device, entity = rgbw({"20": False, "21": "white"})

    await entity.async_turn_on(hs_color=(240, 100), brightness=128)

    device.local.send.assert_called_once_with(
        {20: True, 21: "colour", 24: "00f003e801f6"}
    )


async def test_turn_on_temperature() -> None:
    """Choosing a temperature switches to white mode; 0 is the warmest."""
    device, entity = rgbw({"20": True, "21": "colour"})

    await entity.async_turn_on(color_temp_kelvin=6500, brightness=255)

    device.local.send.assert_called_once_with(
        {20: True, 21: "white", 23: 1000, 22: 1000}
    )


async def test_dim_in_colour_mode() -> None:
    """Dimming a colour keeps hue and saturation."""
    device, entity = rgbw({"20": True, "21": "colour", "24": "0078032003e8"})

    await entity.async_turn_on(brightness=51)

    device.local.send.assert_called_once_with({20: True, 24: "0078032000c8"})


async def test_dim_white_respects_minimum() -> None:
    """Brightness never goes below the minimum of the data point."""
    device, entity = rgbw({"20": True, "21": "white"})

    await entity.async_turn_on(brightness=1)

    device.local.send.assert_called_once_with({20: True, 22: 10})


async def test_turn_off() -> None:
    """Turning off only touches the switch."""
    device, entity = rgbw({"20": True})

    await entity.async_turn_off()

    device.local.send.assert_called_once_with({20: False})


def test_effects() -> None:
    """Lamps with colour and a scene data point offer Tuya's presets."""
    _, entity = rgbw({"20": True, "21": "scene", "25": SCENES_RGBW["forest"]})
    assert entity.supported_features == LightEntityFeature.EFFECT
    assert entity.effect_list == [EFFECT_OFF, *SCENES_RGBW]
    assert entity.effect == "forest"

    _, entity = rgbw({"20": True, "21": "scene", "25": "0a0e0d0000000000000000c80000"})
    assert entity.effect is None

    _, entity = rgbw({"20": True, "21": "white"})
    assert entity.effect == EFFECT_OFF

    desk_lamp = make_device(DESK_LAMP)
    entity = LedvanceLight(desk_lamp, desk_lamp.info.data_points[20])
    assert entity.effect_list is None
    assert entity.effect is None


async def test_turn_on_effect() -> None:
    """Choosing a preset switches to scene mode; off goes back to white."""
    device, entity = rgbw({"20": False, "21": "white"})
    await entity.async_turn_on(effect="night_1")
    device.local.send.assert_called_once_with(
        {20: True, 21: "scene", 25: SCENES_RGBW["night_1"]}
    )

    device, entity = rgbw({"20": True, "21": "scene"})
    await entity.async_turn_on(effect=EFFECT_OFF)
    device.local.send.assert_called_once_with({20: True, 21: "white"})

    device, entity = rgbw({"20": True, "21": "scene"})
    await entity.async_turn_on(effect=EFFECT_OFF, hs_color=(0, 100))
    assert device.local.send.call_args.args[0][21] == "colour"


def test_legacy_colour_format() -> None:
    """Older devices prefix the colour with RGB and use 8 bit values."""
    encoded = encode_colour(0, 1.0, 1.0, legacy=True)
    assert encoded == "ff00000000ffff"
    assert decode_colour(encoded) == (0, 1.0, 1.0)
    assert decode_colour("bogus") is None


def test_sensor_scales_and_classifies() -> None:
    """Scale and unit of the schema give value and device class."""
    device = make_device(SOCKET, {"19": 1234})
    entity = LedvanceSensor(device, device.info.data_points[19])

    assert entity.native_value == pytest.approx(123.4)
    assert entity.native_unit_of_measurement == UnitOfPower.WATT
    assert entity.device_class == SensorDeviceClass.POWER


async def test_number() -> None:
    """Numbers are settings and write raw integers."""
    device = make_device(DESK_LAMP, {"26": 0})
    entity = LedvanceNumber(device, device.info.data_points[26])

    await entity.async_set_native_value(60)

    assert entity.entity_category == EntityCategory.CONFIG
    assert entity.native_max_value == 86400
    device.local.send.assert_called_once_with({26: 60})


async def test_select() -> None:
    """Selects offer the range of the enum."""
    device = make_device(SOCKET, {"38": "last"})
    entity = LedvanceSelect(device, device.info.data_points[38])

    assert entity.current_option == "last"
    await entity.async_select_option("power_on")
    device.local.send.assert_called_once_with({38: "power_on"})


async def test_relay_switch() -> None:
    """Relays are the device's purpose, other switches are settings."""
    device = make_device(SOCKET, {"1": True})
    relay = LedvanceSwitch(device, device.info.data_points[1])
    lock = LedvanceSwitch(device, device.info.data_points[41])

    assert relay.is_on
    assert relay.entity_category is None
    assert lock.entity_category == EntityCategory.CONFIG
    await relay.async_turn_off()
    device.local.send.assert_called_once_with({1: False})


def test_string_sensor() -> None:
    """A string data point shown as a sensor reports its text."""
    device = make_device(RGBW, {"25": "abc"})
    sensor = LedvanceSensor(device, device.info.data_points[25])

    assert sensor.native_value == "abc"
    assert sensor.native_unit_of_measurement is None


def test_unavailable() -> None:
    """Entities follow the connection."""
    device, entity = rgbw({})
    device.local.available = False
    assert not entity.available


async def test_setup_entry(hass: HomeAssistant) -> None:
    """Every device with a light gets one light entity."""
    entry = MagicMock()
    entry.runtime_data = RuntimeData({"a": make_device(RGBW), "b": make_device(SOCKET)})
    added: list = []

    await light.async_setup_entry(hass, entry, added.extend)

    assert [type(entity) for entity in added] == [LedvanceLight]
