"""Lights."""

from __future__ import annotations

import colorsys
from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_EFFECT,
    ATTR_HS_COLOR,
    EFFECT_OFF,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .cloud import DataPoint
from .entity import LedvanceEntity
from .mapping import (
    LIGHT_BRIGHTNESS,
    LIGHT_COLOUR,
    LIGHT_MODE,
    LIGHT_SCENE,
    LIGHT_TEMPERATURE,
    find,
    plan,
)
from .models import Device, LedvanceConfigEntry
from .scenes import SCENES_RGB, SCENES_RGBW

PARALLEL_UPDATES = 0

# The schema gives no Kelvin range; this one is assumed.
MIN_KELVIN = 2700
MAX_KELVIN = 6500


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LedvanceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a light for every device with light data points."""
    async_add_entities(
        LedvanceLight(device, dp)
        for device in entry.runtime_data.devices.values()
        for dp in plan(device.info, device.overrides).get(Platform.LIGHT, [])
    )


def decode_colour(raw: str) -> tuple[float, float, float] | None:
    """Return hue (0-360), saturation and value (0-1) of colour data.

    Current devices send "hhhhssssvvvv" with saturation and value up to 1000,
    older ones "rrggbbhhhhssvv" with saturation and value up to 255.
    """
    try:
        if len(raw) == 12:
            return (
                int(raw[0:4], 16),
                int(raw[4:8], 16) / 1000,
                int(raw[8:12], 16) / 1000,
            )
        if len(raw) == 14:
            return (
                int(raw[6:10], 16),
                int(raw[10:12], 16) / 255,
                int(raw[12:14], 16) / 255,
            )
    except ValueError:
        pass
    return None


def encode_colour(hue: float, saturation: float, value: float, legacy: bool) -> str:
    """Return colour data in the format decode_colour() reads."""
    if not legacy:
        return (
            f"{round(hue):04x}{round(saturation * 1000):04x}{round(value * 1000):04x}"
        )
    rgb = colorsys.hsv_to_rgb(hue / 360, saturation, value)
    return "".join(f"{round(c * 255):02x}" for c in rgb) + (
        f"{round(hue):04x}{round(saturation * 255):02x}{round(value * 255):02x}"
    )


class LedvanceLight(LedvanceEntity, LightEntity):
    """A light, made of the switch_led data point and its companions."""

    _platform = Platform.LIGHT

    _attr_min_color_temp_kelvin = MIN_KELVIN
    _attr_max_color_temp_kelvin = MAX_KELVIN
    _attr_translation_key = "light"

    def __init__(self, device: Device, dp: DataPoint) -> None:
        """Represent the light of device; dp is its switch."""
        super().__init__(device, dp)
        self._attr_name = None
        self._mode = find(device.info, LIGHT_MODE)
        self._brightness = find(device.info, LIGHT_BRIGHTNESS)
        self._temperature = find(device.info, LIGHT_TEMPERATURE)
        self._colour = find(device.info, LIGHT_COLOUR)
        if self._colour and self._temperature:
            modes = {ColorMode.HS, ColorMode.COLOR_TEMP}
        elif self._colour:
            modes = {ColorMode.HS}
        elif self._temperature:
            modes = {ColorMode.COLOR_TEMP}
        elif self._brightness:
            modes = {ColorMode.BRIGHTNESS}
        else:
            modes = {ColorMode.ONOFF}
        self._attr_supported_color_modes = modes
        self._scene = find(device.info, LIGHT_SCENE)
        self._scenes = self._preset_scenes()
        if self._scenes:
            self._attr_supported_features = LightEntityFeature.EFFECT
            self._attr_effect_list = [EFFECT_OFF, *self._scenes]

    def _preset_scenes(self) -> dict[str, str]:
        """Return the presets this light can play, by effect name."""
        if (
            self._scene is None
            or self._colour is None
            or self._mode is None
            or "scene" not in self._mode.spec.get("range", ())
            or self._legacy_colour()
        ):
            return {}
        return SCENES_RGBW if self._temperature else SCENES_RGB

    def _value(self, dp: DataPoint | None) -> Any:
        return self._device.local.dps.get(str(dp.id)) if dp else None

    def _range(self, dp: DataPoint) -> tuple[int, int]:
        return int(dp.spec.get("min", 0)), int(dp.spec.get("max", 1000))

    def _hsv(self) -> tuple[float, float, float] | None:
        raw = self._value(self._colour)
        return decode_colour(raw) if isinstance(raw, str) else None

    def _legacy_colour(self) -> bool:
        raw = self._value(self._colour)
        if isinstance(raw, str):
            return len(raw) == 14
        return self._brightness is not None and self._range(self._brightness)[1] <= 255

    @property
    def is_on(self) -> bool | None:
        """Return whether the light is on."""
        value = self.raw_value
        return value if isinstance(value, bool) else None

    @property
    def color_mode(self) -> ColorMode:
        """Return the mode the light is in."""
        modes = self._attr_supported_color_modes
        if len(modes) == 1:
            return next(iter(modes))
        return (
            ColorMode.HS
            if self._value(self._mode) == "colour"
            else ColorMode.COLOR_TEMP
        )

    @property
    def effect(self) -> str | None:
        """Return the preset playing; None for a scene that is no preset."""
        if not self._scenes:
            return None
        if self._value(self._mode) != "scene":
            return EFFECT_OFF
        data = self._value(self._scene)
        return next(
            (name for name, preset in self._scenes.items() if preset == data), None
        )

    @property
    def brightness(self) -> int | None:
        """Return the brightness, 1-255."""
        if self.color_mode == ColorMode.HS:
            hsv = self._hsv()
            return max(1, round(hsv[2] * 255)) if hsv else None
        raw = self._value(self._brightness)
        if not isinstance(raw, int) or self._brightness is None:
            return None
        return max(1, min(255, round(raw * 255 / self._range(self._brightness)[1])))

    @property
    def color_temp_kelvin(self) -> int | None:
        """Return the color temperature; Tuya counts from the warmest."""
        raw = self._value(self._temperature)
        if not isinstance(raw, int) or self._temperature is None:
            return None
        low, high = self._range(self._temperature)
        share = (raw - low) / (high - low)
        return round(MIN_KELVIN + share * (MAX_KELVIN - MIN_KELVIN))

    @property
    def hs_color(self) -> tuple[float, float] | None:
        """Return hue and saturation (0-100)."""
        hsv = self._hsv()
        return (hsv[0], hsv[1] * 100) if hsv else None

    def _brightness_raw(self, brightness: int) -> int:
        assert self._brightness
        low, high = self._range(self._brightness)
        return max(low, min(high, round(brightness * high / 255)))

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the light on, optionally changing it."""
        dps: dict[int, Any] = {self._dp.id: True}
        brightness: int | None = kwargs.get(ATTR_BRIGHTNESS)
        effect = kwargs.get(ATTR_EFFECT)

        if effect in self._scenes and self._scene:
            self._set_mode(dps, "scene")
            dps[self._scene.id] = self._scenes[effect]
        elif ATTR_HS_COLOR in kwargs and self._colour:
            hue, saturation = kwargs[ATTR_HS_COLOR]
            if brightness is not None:
                value = brightness / 255
            else:
                value = hsv[2] if (hsv := self._hsv()) else 1.0
            self._set_mode(dps, "colour")
            dps[self._colour.id] = encode_colour(
                hue, saturation / 100, max(value, 0.01), self._legacy_colour()
            )
        elif ATTR_COLOR_TEMP_KELVIN in kwargs and self._temperature:
            low, high = self._range(self._temperature)
            kelvin = min(MAX_KELVIN, max(MIN_KELVIN, kwargs[ATTR_COLOR_TEMP_KELVIN]))
            share = (kelvin - MIN_KELVIN) / (MAX_KELVIN - MIN_KELVIN)
            self._set_mode(dps, "white")
            dps[self._temperature.id] = round(low + share * (high - low))
            if brightness is not None and self._brightness:
                dps[self._brightness.id] = self._brightness_raw(brightness)
        elif brightness is not None:
            if self.color_mode == ColorMode.HS and self._colour:
                hue, saturation, _ = self._hsv() or (0, 0, 0)
                dps[self._colour.id] = encode_colour(
                    hue, saturation, max(brightness / 255, 0.01), self._legacy_colour()
                )
            elif self._brightness:
                dps[self._brightness.id] = self._brightness_raw(brightness)
        if (
            effect == EFFECT_OFF
            and self._mode
            and self._mode.id not in dps
            and self._value(self._mode) == "scene"
        ):
            self._set_mode(dps, "white")

        self._device.local.send(dps)

    def _set_mode(self, dps: dict[int, Any], mode: str) -> None:
        if self._mode:
            dps[self._mode.id] = mode

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the light off."""
        self.send(False)
