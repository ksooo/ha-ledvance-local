"""Tests for setting up the Ledvance Local integration."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ledvance_local import (
    async_remove_config_entry_device,
    async_set_address,
)
from custom_components.ledvance_local.cloud import CannotConnect, InvalidAuth
from custom_components.ledvance_local.const import CONF_DEVICES, DOMAIN
from custom_components.ledvance_local.discovery import Announcement
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo

from .conftest import DEVICE_ID, FakeLocal, cloud_device


async def test_setup_and_unload(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    local: FakeLocal,
    discovery: MagicMock,
) -> None:
    """Setup stores the devices, connects and adds entities."""
    entry = init_integration
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data[CONF_DEVICES][DEVICE_ID]["local_key"] == "key1"
    local.devices[DEVICE_ID].start.assert_called_once()
    discovery.async_start.assert_awaited_once()

    light = hass.states.get("light.desk_lamp")
    assert light is not None
    assert light.state == "on"

    await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED
    local.devices[DEVICE_ID].async_stop.assert_awaited_once()
    discovery.close.assert_called_once()


async def test_known_devices_without_cloud(
    hass: HomeAssistant, init_integration: MockConfigEntry, cloud: MagicMock
) -> None:
    """Once the devices are stored, starting does not ask the cloud."""
    cloud.async_get_devices.side_effect = CannotConnect("down")

    await hass.config_entries.async_reload(init_integration.entry_id)

    assert init_integration.state is ConfigEntryState.LOADED
    assert hass.states.get("light.desk_lamp") is not None
    assert cloud.async_get_devices.await_count == 1


async def test_cloud_down_first_time(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    cloud: MagicMock,
    local: FakeLocal,
    discovery: MagicMock,
) -> None:
    """Without the cloud and without known devices, setup is retried."""
    cloud.async_get_devices.side_effect = CannotConnect("down")

    await hass.config_entries.async_setup(config_entry.entry_id)

    assert config_entry.state is ConfigEntryState.SETUP_RETRY
    assert not local.devices


async def test_wrong_password(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    cloud: MagicMock,
    local: FakeLocal,
    discovery: MagicMock,
) -> None:
    """A rejected password asks for a new one."""
    cloud.async_get_devices.side_effect = InvalidAuth("wrong")

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


async def test_announcement(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    local: FakeLocal,
    discovery: MagicMock,
) -> None:
    """An announced address is used and remembered for the next start."""
    discovery.callback(Announcement(DEVICE_ID, "192.168.1.23", "3.5"))
    discovery.callback(Announcement("bfunknown", "192.168.1.24", "3.3"))

    local.devices[DEVICE_ID].set_target.assert_called_once_with("192.168.1.23", "3.5")
    stored = init_integration.data[CONF_DEVICES][DEVICE_ID]
    assert (stored["host"], stored["version"]) == ("192.168.1.23", "3.5")

    await hass.config_entries.async_reload(init_integration.entry_id)
    local.devices[DEVICE_ID].set_target.assert_called_once_with("192.168.1.23", "3.5")
    assert init_integration.data[CONF_DEVICES][DEVICE_ID]["host"] == "192.168.1.23"


async def test_version_found(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    local: FakeLocal,
) -> None:
    """A version found by trying is remembered without reconnecting."""
    async_set_address(hass, init_integration, DEVICE_ID, "192.168.1.85", None)
    local.devices[DEVICE_ID].set_target.assert_called_once_with("192.168.1.85", None)

    local.version_callbacks[DEVICE_ID]("192.168.1.85", "3.5")

    stored = init_integration.data[CONF_DEVICES][DEVICE_ID]
    assert (stored["host"], stored["version"]) == ("192.168.1.85", "3.5")
    local.devices[DEVICE_ID].set_target.assert_called_once()

    async_set_address(hass, init_integration, DEVICE_ID, "192.168.1.85", None)
    local.devices[DEVICE_ID].set_target.assert_called_with("192.168.1.85", "3.5")


async def test_known_dhcp_address(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    cloud: MagicMock,
    local: FakeLocal,
    discovery: MagicMock,
) -> None:
    """A device DHCP discovery has already seen gets that address at setup."""
    hass.config.components.add("dhcp")
    known = [
        DhcpServiceInfo(ip="192.168.1.85", hostname="wlan0", macaddress="aabbccddeeff")
    ]
    dhcp = MagicMock(async_discovered_service_info=MagicMock(return_value=known))
    with patch.dict("sys.modules", {"homeassistant.components.dhcp": dhcp}):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    local.devices[DEVICE_ID].set_target.assert_called_once_with("192.168.1.85", None)
    assert config_entry.data[CONF_DEVICES][DEVICE_ID]["host"] == "192.168.1.85"


async def test_key_rejected(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    cloud: MagicMock,
    local: FakeLocal,
) -> None:
    """A rejected key is checked with the cloud once; a new key reloads."""
    runtime = init_integration.runtime_data

    local.key_error_callbacks[DEVICE_ID]()
    await hass.async_block_till_done()
    assert cloud.async_get_devices.await_count == 2

    runtime.last_sync = float("-inf")
    local.key_error_callbacks[DEVICE_ID]()
    await hass.async_block_till_done()
    assert cloud.async_get_devices.await_count == 2

    runtime.checked_keys.clear()
    runtime.last_sync = float("-inf")
    cloud.async_get_devices.return_value = [cloud_device(local_key="key2")]
    local.key_error_callbacks[DEVICE_ID]()
    await hass.async_block_till_done()

    assert cloud.async_get_devices.await_count == 3
    assert init_integration.data[CONF_DEVICES][DEVICE_ID]["local_key"] == "key2"
    assert local.devices[DEVICE_ID].local_key == "key2"


async def test_key_rejected_wrong_password(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    cloud: MagicMock,
    local: FakeLocal,
) -> None:
    """A password changed meanwhile asks for the new one."""
    cloud.async_get_devices.side_effect = InvalidAuth("wrong")

    local.key_error_callbacks[DEVICE_ID]()
    await hass.async_block_till_done()

    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


async def test_stale_device_removed(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    cloud: MagicMock,
    local: FakeLocal,
    discovery: MagicMock,
) -> None:
    """Devices no longer configured are removed at startup."""
    registry = dr.async_get(hass)
    registry.async_get_or_create(
        config_entry_id=config_entry.entry_id, identifiers={(DOMAIN, "bfgone")}
    )

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    devices = dr.async_entries_for_config_entry(registry, config_entry.entry_id)
    assert [device.identifiers for device in devices] == [{(DOMAIN, DEVICE_ID)}]


async def test_remove_device(
    hass: HomeAssistant, init_integration: MockConfigEntry, local: FakeLocal
) -> None:
    """A device deleted by the user is forgotten."""
    registry = dr.async_get(hass)
    device = registry.async_get_device_by_identifier(
        (DOMAIN, DEVICE_ID), init_integration.entry_id
    )

    assert await async_remove_config_entry_device(hass, init_integration, device)
    await hass.async_block_till_done()

    assert init_integration.data[CONF_DEVICES] == {}
    assert init_integration.state is ConfigEntryState.LOADED
    assert (
        registry.async_get_device_by_identifier(
            (DOMAIN, DEVICE_ID), init_integration.entry_id
        )
        is None
    )


async def test_new_account_device_not_added(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    cloud: MagicMock,
    local: FakeLocal,
) -> None:
    """A key check takes new keys but no new devices of the account."""
    cloud.async_get_devices.return_value = [
        cloud_device(local_key="key2"),
        cloud_device("bf9876543210zyxwvutsrq"),
    ]
    init_integration.runtime_data.last_sync = float("-inf")

    local.key_error_callbacks[DEVICE_ID]()
    await hass.async_block_till_done()

    assert set(init_integration.data[CONF_DEVICES]) == {DEVICE_ID}
    assert local.devices[DEVICE_ID].local_key == "key2"


async def test_stale_entity_removed(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    cloud: MagicMock,
    local: FakeLocal,
    discovery: MagicMock,
) -> None:
    """Entities whose data point no longer gets one are removed at startup."""
    registry = er.async_get(hass)
    stale = registry.async_get_or_create(
        "switch", DOMAIN, f"{DEVICE_ID}_41", config_entry=config_entry
    )

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    assert registry.async_get(stale.entity_id) is None
    assert hass.states.get("light.desk_lamp") is not None
