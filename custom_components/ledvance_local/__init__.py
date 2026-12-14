"""The Ledvance Local integration."""

from __future__ import annotations

import logging
import time
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .cloud import CloudDevice, InvalidAuth, LedvanceCloud, LedvanceCloudError
from .const import CONF_CLOUD_DISABLED, CONF_DEVICES, CONF_REGION, DOMAIN
from .device import LocalDevice
from .discovery import Discovery
from .mapping import plan
from .models import (
    Device,
    LedvanceConfigEntry,
    RuntimeData,
    device_from_dict,
    device_to_dict,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.LIGHT,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]

# A rejected key triggers a cloud sync at most this often (seconds).
_RESYNC_INTERVAL = 600

# Stored per device besides what the cloud says about it.
_LOCAL_SETTINGS = ("host", "version", "protocol", "entities")


async def async_setup_entry(hass: HomeAssistant, entry: LedvanceConfigEntry) -> bool:
    """Connect to the stored devices; fetch them from the cloud the first time."""
    cloud = None
    if not entry.data.get(CONF_CLOUD_DISABLED):
        cloud = LedvanceCloud(
            async_get_clientsession(hass),
            entry.data[CONF_EMAIL],
            entry.data[CONF_PASSWORD],
            entry.data[CONF_REGION],
        )
    runtime = RuntimeData(cloud=cloud)
    # The cloud reports every login to the account's owner, so the devices
    # stored at setup are used and the cloud is asked only when needed.
    if cloud and CONF_DEVICES not in entry.data:
        try:
            _async_add_devices(hass, entry, await cloud.async_get_devices())
        except InvalidAuth as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except LedvanceCloudError as err:
            raise ConfigEntryNotReady(str(err)) from err

    dhcp_addresses = async_dhcp_addresses(hass)
    for device_id, data in entry.data.get(CONF_DEVICES, {}).items():
        info = device_from_dict(data)
        mac = info.mac.replace(":", "").lower() if info.mac else None
        if not data.get("host") and (host := dhcp_addresses.get(mac)):
            _async_store_address(hass, entry, device_id, host, None)
            data = entry.data[CONF_DEVICES][device_id]
        local = LocalDevice(
            hass,
            device_id,
            info.local_key,
            on_key_error=lambda device_id=device_id: _async_key_rejected(
                hass, entry, device_id
            ),
            on_version_found=lambda host, version, device_id=device_id: (
                _async_store_address(hass, entry, device_id, host, version)
            ),
        )
        if data.get("host"):
            local.set_target(data["host"], data.get("protocol") or data.get("version"))
        overrides = {int(dp): choice for dp, choice in data.get("entities", {}).items()}
        runtime.devices[device_id] = Device(info, local, overrides)

    entry.runtime_data = runtime
    _async_remove_stale_entities(hass, entry)
    runtime.discovery = Discovery(
        lambda found: async_set_address(
            hass, entry, found.device_id, found.host, found.version
        )
    )
    try:
        await runtime.discovery.async_start()
    except OSError as err:
        # Devices whose address is known from before still work.
        _LOGGER.warning("Cannot listen for Tuya broadcasts: %s", err)

    _async_remove_stale_devices(hass, entry)
    for device in runtime.devices.values():
        device.local.start()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: LedvanceConfigEntry) -> bool:
    """Disconnect from the devices."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    runtime = entry.runtime_data
    if runtime.discovery:
        runtime.discovery.close()
    for device in runtime.devices.values():
        await device.local.async_stop()
    return True


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: LedvanceConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Forget a device the user deletes."""
    devices = dict(entry.data.get(CONF_DEVICES, {}))
    for domain, device_id in device_entry.identifiers:
        if domain == DOMAIN:
            devices.pop(device_id, None)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_DEVICES: devices}
    )
    hass.config_entries.async_schedule_reload(entry.entry_id)
    return True


@callback
def _async_remove_stale_devices(
    hass: HomeAssistant, entry: LedvanceConfigEntry
) -> None:
    """Remove devices that are no longer configured."""
    registry = dr.async_get(hass)
    for device_entry in dr.async_entries_for_config_entry(registry, entry.entry_id):
        if not any(
            domain == DOMAIN and device_id in entry.runtime_data.devices
            for domain, device_id in device_entry.identifiers
        ):
            registry.async_update_device(
                device_entry.id, remove_config_entry_id=entry.entry_id
            )


@callback
def _async_remove_stale_entities(
    hass: HomeAssistant, entry: LedvanceConfigEntry
) -> None:
    """Remove entities whose data point no longer gets one of their type."""
    expected = {
        (platform, f"{device.info.id}_{dp.id}")
        for device in entry.runtime_data.devices.values()
        for platform, data_points in plan(device.info, device.overrides).items()
        for dp in data_points
    }
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if (entity.domain, entity.unique_id) not in expected:
            registry.async_remove(entity.entity_id)


@callback
def _async_add_devices(
    hass: HomeAssistant, entry: LedvanceConfigEntry, devices: list[CloudDevice]
) -> None:
    stored = dict(entry.data.get(CONF_DEVICES, {}))
    for device in devices:
        stored[device.id] = device_to_dict(device)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_DEVICES: stored}
    )


@callback
def _async_update_devices(
    hass: HomeAssistant, entry: LedvanceConfigEntry, devices: list[CloudDevice]
) -> bool:
    """Update keys and schemas of stored devices; return whether any changed."""
    known: dict[str, Any] = entry.data.get(CONF_DEVICES, {})
    stored = dict(known)
    for device in devices:
        if (old := known.get(device.id)) is None:
            continue
        data = device_to_dict(device)
        data.update({key: old[key] for key in _LOCAL_SETTINGS if key in old})
        stored[device.id] = data
    if stored == known:
        return False
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_DEVICES: stored}
    )
    return True


@callback
def async_dhcp_addresses(hass: HomeAssistant) -> dict[str, str]:
    """Return the IP addresses DHCP discovery knows, by MAC address.

    DHCP discovery reports a device only once per address, so a device set up
    after that would otherwise wait for its next DHCP request.
    """
    if "dhcp" not in hass.config.components:
        return {}
    # Imported here: the dhcp integration needs packages that are installed
    # only when it is loaded.
    from homeassistant.components.dhcp import async_discovered_service_info

    return {info.macaddress: info.ip for info in async_discovered_service_info(hass)}


@callback
def async_set_address(
    hass: HomeAssistant,
    entry: LedvanceConfigEntry,
    device_id: str,
    host: str,
    version: str | None,
) -> None:
    """Connect to a device at this address and remember it.

    A version set by the user wins. Without a version, the one known for
    this host is kept; if there is none, the connection finds it out.
    """
    stored = entry.data.get(CONF_DEVICES, {}).get(device_id)
    if stored is None:
        return
    if stored.get("protocol"):
        version = stored["protocol"]
    elif version is None and stored.get("host") == host:
        version = stored.get("version")
    if entry.state is ConfigEntryState.LOADED and (
        device := entry.runtime_data.devices.get(device_id)
    ):
        device.local.set_target(host, version)
    _async_store_address(hass, entry, device_id, host, version)


@callback
def _async_store_address(
    hass: HomeAssistant,
    entry: LedvanceConfigEntry,
    device_id: str,
    host: str,
    version: str | None,
) -> None:
    devices = entry.data[CONF_DEVICES]
    stored = devices[device_id]
    if (stored.get("host"), stored.get("version")) != (host, version):
        updated = {**stored, "host": host, "version": version}
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_DEVICES: {**devices, device_id: updated}}
        )


@callback
def _async_key_rejected(
    hass: HomeAssistant, entry: LedvanceConfigEntry, device_id: str
) -> None:
    """Fetch the keys again; devices get a new one when paired again.

    Each rejected key is checked with the cloud only once, as every check is
    a login the account's owner is told about.
    """
    runtime = entry.runtime_data
    key = runtime.devices[device_id].info.local_key
    if (
        runtime.cloud is None
        or runtime.checked_keys.get(device_id) == key
        or time.monotonic() - runtime.last_sync < _RESYNC_INTERVAL
    ):
        return
    runtime.last_sync = time.monotonic()
    cloud = runtime.cloud

    async def resync() -> None:
        try:
            devices = await cloud.async_get_devices()
        except InvalidAuth:
            entry.async_start_reauth(hass)
            return
        except LedvanceCloudError as err:
            _LOGGER.warning("Cannot fetch new keys from the Ledvance cloud: %s", err)
            return
        if _async_update_devices(hass, entry, devices):
            hass.config_entries.async_schedule_reload(entry.entry_id)
        else:
            runtime.checked_keys[device_id] = key

    entry.async_create_background_task(hass, resync(), "ledvance_local resync")
