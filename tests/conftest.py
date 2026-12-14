"""Fixtures for the Ledvance Local tests."""

from __future__ import annotations

from collections.abc import Callable, Generator
from dataclasses import dataclass, field
import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ledvance_local.cloud import CloudDevice, parse_schema
from custom_components.ledvance_local.const import CONF_REGION, DOMAIN
from custom_components.ledvance_local.device import LocalDevice
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant

UID = "eu1700000000000abcdef"
EMAIL = "user@example.com"
DEVICE_ID = "bf0123456789abcdefghij"
ENTRY_DATA = {CONF_EMAIL: EMAIL, CONF_PASSWORD: "secret", CONF_REGION: "eu"}

LIGHT_SCHEMA = json.dumps(
    [
        {"id": 20, "code": "switch_led", "mode": "rw", "property": {"type": "bool"}},
        {
            "id": 22,
            "code": "bright_value",
            "mode": "rw",
            "property": {"type": "value", "min": 10, "max": 1000, "scale": 0},
        },
        {"id": 41, "code": "remote_switch", "mode": "rw", "property": {"type": "bool"}},
    ]
)


def cloud_device(device_id: str = DEVICE_ID, local_key: str = "key1") -> CloudDevice:
    """Return a dimmable lamp as the cloud lists it."""
    return CloudDevice(
        id=device_id,
        name="Desk lamp",
        local_key=local_key,
        category="dj",
        product_id="yy0mpo6vahmhhnyx",
        mac="aa:bb:cc:dd:ee:ff",
        data_points=parse_schema(LIGHT_SCHEMA),
    )


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load the integration from custom_components."""


@pytest.fixture
def cloud() -> Generator[MagicMock]:
    """Replace the Ledvance cloud."""
    instance = MagicMock()
    instance.async_login = AsyncMock(return_value=UID)
    instance.async_get_devices = AsyncMock(return_value=[cloud_device()])
    with (
        patch("custom_components.ledvance_local.LedvanceCloud", return_value=instance),
        patch(
            "custom_components.ledvance_local.config_flow.LedvanceCloud",
            return_value=instance,
        ),
    ):
        yield instance


@dataclass
class FakeLocal:
    """Records the local connections the integration opens."""

    devices: dict[str, MagicMock] = field(default_factory=dict)
    key_error_callbacks: dict[str, Callable[[], None]] = field(default_factory=dict)
    version_callbacks: dict[str, Callable[[str, str], None]] = field(
        default_factory=dict
    )

    def create(
        self,
        hass: HomeAssistant,
        device_id: str,
        local_key: str,
        on_key_error: Callable[[], None],
        on_version_found: Callable[[str, str], None],
    ) -> MagicMock:
        """Stand in for LocalDevice()."""
        device = MagicMock(spec=LocalDevice)
        device.device_id = device_id
        device.local_key = local_key
        device.dps = {"20": True, "22": 1000, "41": False}
        device.available = True
        device.async_stop = AsyncMock()
        device.register_listener.return_value = lambda: None
        self.devices[device_id] = device
        self.key_error_callbacks[device_id] = on_key_error
        self.version_callbacks[device_id] = on_version_found
        return device


@pytest.fixture
def local() -> Generator[FakeLocal]:
    """Replace the local connections."""
    fake = FakeLocal()
    with patch("custom_components.ledvance_local.LocalDevice", side_effect=fake.create):
        yield fake


@pytest.fixture
def discovery() -> Generator[MagicMock]:
    """Replace the broadcast listener; .callback reports announcements."""
    instance = MagicMock()
    instance.async_start = AsyncMock()

    def create(callback: Callable[[Any], None]) -> MagicMock:
        instance.callback = callback
        return instance

    with patch("custom_components.ledvance_local.Discovery", side_effect=create):
        yield instance


@pytest.fixture
def config_entry(hass: HomeAssistant) -> MockConfigEntry:
    """Return a configured account."""
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=UID, title=EMAIL, data=dict(ENTRY_DATA)
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def init_integration(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    cloud: MagicMock,
    local: FakeLocal,
    discovery: MagicMock,
) -> MockConfigEntry:
    """Set up the integration."""
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return config_entry
