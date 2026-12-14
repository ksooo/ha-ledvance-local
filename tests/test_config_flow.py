"""Tests for the Ledvance Local config flow."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import MagicMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ledvance_local.cloud import (
    CannotConnect,
    InvalidAuth,
    LedvanceCloudError,
)
from custom_components.ledvance_local.const import (
    CONF_CLOUD_DISABLED,
    CONF_DEVICES,
    DOMAIN,
)
from custom_components.ledvance_local.device import KeyRejected, ReadError
from custom_components.ledvance_local.models import device_to_dict
from homeassistant.config_entries import SOURCE_DHCP, SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_DEVICE, CONF_HOST, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResult, FlowResultType
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo

from .conftest import DEVICE_ID, EMAIL, ENTRY_DATA, UID, FakeLocal, cloud_device

SETUP = "custom_components.ledvance_local.async_setup_entry"
READ_STATUS = "custom_components.ledvance_local.config_flow.read_status"
NEW_ID = "bf9876543210zyxwvutsrq"


async def open_options(
    hass: HomeAssistant, entry: MockConfigEntry, *steps: str
) -> FlowResult:
    """Open the options and follow menu entries."""
    result = await hass.config_entries.options.async_init(entry.entry_id)
    for step in steps:
        assert result["type"] is FlowResultType.MENU
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": step}
        )
    return result


async def test_user_flow(hass: HomeAssistant, cloud: MagicMock) -> None:
    """Logging in adds the account."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM

    with patch(SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], ENTRY_DATA
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == EMAIL
    assert result["data"] == {
        **ENTRY_DATA,
        CONF_DEVICES: {DEVICE_ID: device_to_dict(cloud_device())},
    }
    assert result["result"].unique_id == UID
    cloud.async_login.assert_awaited_once()


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (InvalidAuth("wrong"), "invalid_auth"),
        (CannotConnect("down"), "cannot_connect"),
        (LedvanceCloudError("odd"), "unknown"),
    ],
)
async def test_user_flow_errors(
    hass: HomeAssistant, cloud: MagicMock, error: Exception, reason: str
) -> None:
    """Login errors are shown, and a later attempt can succeed."""
    cloud.async_login.side_effect = error
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], ENTRY_DATA
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": reason}

    cloud.async_login.side_effect = None
    with patch(SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], ENTRY_DATA
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_already_configured(
    hass: HomeAssistant, config_entry: MockConfigEntry, cloud: MagicMock
) -> None:
    """An account is added only once."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], ENTRY_DATA
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth(
    hass: HomeAssistant, config_entry: MockConfigEntry, cloud: MagicMock
) -> None:
    """A new password replaces the old one."""
    result = await config_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"

    with patch(SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_PASSWORD: "new"}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert config_entry.data[CONF_PASSWORD] == "new"


async def test_reauth_other_account(
    hass: HomeAssistant, config_entry: MockConfigEntry, cloud: MagicMock
) -> None:
    """The password must belong to the configured account."""
    cloud.async_login.return_value = "eu1799999999999zzzzzz"
    result = await config_entry.start_reauth_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_account"
    assert config_entry.data[CONF_PASSWORD] == "secret"


async def test_dhcp(
    hass: HomeAssistant, init_integration: MockConfigEntry, local: FakeLocal
) -> None:
    """A device seen on the network by its MAC address gets that address."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_DHCP},
        data=DhcpServiceInfo(
            ip="192.168.1.85", hostname="wlan0", macaddress="aabbccddeeff"
        ),
    )

    assert result["type"] is FlowResultType.ABORT
    local.devices[DEVICE_ID].set_target.assert_called_once_with("192.168.1.85", None)
    assert init_integration.data[CONF_DEVICES][DEVICE_ID]["host"] == "192.168.1.85"


async def test_add_from_cloud(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    cloud: MagicMock,
    local: FakeLocal,
) -> None:
    """A device of the account is added with the name and area given."""
    new = replace(cloud_device(NEW_ID), mac="aa:bb:cc:dd:ee:00")
    cloud.async_get_devices.return_value = [cloud_device(), new]
    area = ar.async_get(hass).async_create("Hall")

    result = await open_options(hass, init_integration, "add_device", "add_cloud")
    assert result["step_id"] == "add_cloud"
    options = result["data_schema"].schema[CONF_DEVICES].config["options"]
    assert [option["value"] for option in options] == [NEW_ID]

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_DEVICES: [NEW_ID]}
    )
    assert result["step_id"] == "name_device"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"name": "Hall lamp", "area_id": area.id}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert set(init_integration.data[CONF_DEVICES]) == {DEVICE_ID, NEW_ID}
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, NEW_ID), init_integration.entry_id
    )
    assert device.name_by_user == "Hall lamp"
    assert device.area_id == area.id
    # Entity ids start with the area.
    assert hass.states.get("light.hall_hall_lamp") is not None
    assert set(local.devices) == {DEVICE_ID, NEW_ID}


async def test_add_from_cloud_nothing_new(
    hass: HomeAssistant, init_integration: MockConfigEntry, cloud: MagicMock
) -> None:
    """With every device of the account set up, there is nothing to offer."""
    result = await open_options(hass, init_integration, "add_device", "add_cloud")

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_new_devices"


async def test_add_from_cloud_wrong_password(
    hass: HomeAssistant, init_integration: MockConfigEntry, cloud: MagicMock
) -> None:
    """A rejected password asks for the new one."""
    cloud.async_get_devices.side_effect = InvalidAuth("wrong")

    result = await open_options(hass, init_integration, "add_device", "add_cloud")
    await hass.async_block_till_done()

    assert result["reason"] == "invalid_auth"
    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == ["reauth"]


MANUAL_INPUT = {
    "device_id": NEW_ID,
    "name": "Hall lamp",
    CONF_HOST: "192.168.1.90",
    "local_key": "key9",
    "protocol": "auto",
}


async def test_add_manually_without_cloud(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    cloud: MagicMock,
    local: FakeLocal,
) -> None:
    """Without the cloud, a device is added by hand from what it reports."""
    hass.config_entries.async_update_entry(
        init_integration, data={**init_integration.data, CONF_CLOUD_DISABLED: True}
    )
    dps = {"20": True, "21": "white", "22": 500, "26": 0, "41": False, "50": "x"}

    result = await open_options(hass, init_integration, "add_device")
    assert result["step_id"] == "add_manual"
    with patch(READ_STATUS, return_value=("3.3", dps)) as read_status:
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], MANUAL_INPUT
        )
    read_status.assert_called_once_with(NEW_ID, "192.168.1.90", "key9", None)
    assert result["step_id"] == "entities"
    assert set(result["data_schema"].schema) == {
        "26 countdown",
        "41 remote_switch",
        "50 dp_50",
    }

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"26 countdown": "auto", "41 remote_switch": "switch", "50 dp_50": "sensor"},
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"name": "Hall lamp"}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    stored = init_integration.data[CONF_DEVICES][NEW_ID]
    assert (stored["host"], stored["version"], stored["protocol"]) == (
        "192.168.1.90",
        "3.3",
        None,
    )
    assert stored["entities"] == {"41": "switch", "50": "sensor"}
    assert hass.states.get("light.hall_lamp") is not None
    assert hass.states.get("switch.hall_lamp_remote_control") is not None
    assert hass.states.get("sensor.hall_lamp_dp_50") is not None
    assert hass.states.get("number.hall_lamp_countdown") is None
    local.devices[NEW_ID].set_target.assert_called_once_with("192.168.1.90", "3.3")
    cloud.async_get_devices.assert_awaited_once()


@pytest.mark.parametrize(
    ("change", "side_effect", "errors"),
    [
        ({"device_id": DEVICE_ID}, None, {"device_id": "device_exists"}),
        ({CONF_HOST: "lamp"}, None, {CONF_HOST: "invalid_host"}),
        ({}, KeyRejected, {"base": "invalid_key"}),
        ({}, ReadError, {"base": "device_not_answering"}),
    ],
)
async def test_add_manually_errors(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    change: dict[str, str],
    side_effect: type[Exception] | None,
    errors: dict[str, str],
) -> None:
    """Wrong input or a device that does not answer is reported."""
    result = await open_options(hass, init_integration, "add_device", "add_manual")
    with patch(READ_STATUS, side_effect=side_effect):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {**MANUAL_INPUT, **change}
        )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == errors


async def test_reconfigure(
    hass: HomeAssistant, init_integration: MockConfigEntry, local: FakeLocal
) -> None:
    """Address, protocol, key and entity types of a device can be changed."""
    entity_registry = er.async_get(hass)
    assert entity_registry.async_get("switch.desk_lamp_remote_control") is None

    result = await open_options(hass, init_integration, "reconfigure")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_DEVICE: DEVICE_ID}
    )
    assert result["step_id"] == "device"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_HOST: "lamp", "protocol": "3_4", "local_key": "key2"},
    )
    assert result["errors"] == {CONF_HOST: "invalid_host"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_HOST: "192.168.1.90", "protocol": "3_4", "local_key": "key2"},
    )
    assert result["step_id"] == "entities"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"41 remote_switch": "switch"}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    stored = init_integration.data[CONF_DEVICES][DEVICE_ID]
    assert stored["protocol"] == stored["version"] == "3.4"
    assert stored["local_key"] == "key2"
    assert stored["entities"] == {"41": "switch"}
    assert local.devices[DEVICE_ID].local_key == "key2"
    local.devices[DEVICE_ID].set_target.assert_called_once_with("192.168.1.90", "3.4")
    assert hass.states.get("switch.desk_lamp_remote_control") is not None


async def test_fixed_protocol_beats_announcement(
    hass: HomeAssistant, init_integration: MockConfigEntry, local: FakeLocal
) -> None:
    """A protocol version set by hand stays when the device announces another."""
    result = await open_options(hass, init_integration, "reconfigure")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_DEVICE: DEVICE_ID}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_HOST: "192.168.1.90", "protocol": "3_3", "local_key": "key1"},
    )
    await hass.config_entries.options.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()

    await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_DHCP},
        data=DhcpServiceInfo(
            ip="192.168.1.91", hostname="wlan0", macaddress="aabbccddeeff"
        ),
    )

    local.devices[DEVICE_ID].set_target.assert_called_with("192.168.1.91", "3.3")


async def test_cloud_account(
    hass: HomeAssistant, init_integration: MockConfigEntry, cloud: MagicMock
) -> None:
    """The account can be changed; another account is refused."""
    new = {**ENTRY_DATA, CONF_PASSWORD: "new", CONF_CLOUD_DISABLED: False}
    cloud.async_login.return_value = "someone else"
    result = await open_options(hass, init_integration, "cloud")
    result = await hass.config_entries.options.async_configure(result["flow_id"], new)
    assert result["errors"] == {"base": "wrong_account"}

    cloud.async_login.return_value = UID
    result = await hass.config_entries.options.async_configure(result["flow_id"], new)
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert init_integration.data[CONF_PASSWORD] == "new"
    assert init_integration.state is ConfigEntryState.LOADED


async def test_cloud_disabled(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    cloud: MagicMock,
    local: FakeLocal,
) -> None:
    """Without the cloud, nothing logs in, not even for a rejected key."""
    result = await open_options(hass, init_integration, "cloud")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**ENTRY_DATA, CONF_CLOUD_DISABLED: True}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert init_integration.state is ConfigEntryState.LOADED

    init_integration.runtime_data.last_sync = float("-inf")
    local.key_error_callbacks[DEVICE_ID]()
    await hass.async_block_till_done()

    cloud.async_login.assert_not_awaited()
    cloud.async_get_devices.assert_awaited_once()
