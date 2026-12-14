"""Config flow: log in to the Ledvance account; options: devices and account."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
import ipaddress
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import (
    ATTR_AREA_ID,
    CONF_DEVICE,
    CONF_EMAIL,
    CONF_HOST,
    CONF_NAME,
    CONF_PASSWORD,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.selector import (
    AreaSelector,
    BooleanSelector,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo

from . import async_dhcp_addresses, async_set_address
from .cloud import (
    REGIONS,
    CannotConnect,
    CloudDevice,
    DataPoint,
    InvalidAuth,
    LedvanceCloud,
    LedvanceCloudError,
)
from .const import CONF_CLOUD_DISABLED, CONF_DEVICES, CONF_REGION, DOMAIN
from .device import VERSIONS, KeyRejected, ReadError, read_status
from .entity import MANUFACTURER
from .mapping import NO_ENTITY, choices, configurable, guess_data_points
from .models import LedvanceConfigEntry, device_from_dict, device_to_dict

_LOGGER = logging.getLogger(__name__)

CONF_PROTOCOL = "protocol"
CONF_LOCAL_KEY = "local_key"
CONF_DEVICE_ID = "device_id"
AUTO = "auto"

_PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
_USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL): TextSelector(
            TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="username")
        ),
        vol.Required(CONF_PASSWORD): _PASSWORD,
        vol.Required(CONF_REGION, default="eu"): SelectSelector(
            SelectSelectorConfig(
                options=list(REGIONS),
                translation_key=CONF_REGION,
                mode=SelectSelectorMode.DROPDOWN,
            )
        ),
    }
)


def _cloud(hass: HomeAssistant, data: Mapping[str, Any]) -> LedvanceCloud:
    return LedvanceCloud(
        async_get_clientsession(hass),
        data[CONF_EMAIL],
        data[CONF_PASSWORD],
        data[CONF_REGION],
    )


async def _async_ask[T](
    call: Callable[[], Awaitable[T]], errors: dict[str, str]
) -> T | None:
    """Return the cloud's answer, or fill errors."""
    try:
        return await call()
    except InvalidAuth:
        errors["base"] = "invalid_auth"
    except CannotConnect:
        errors["base"] = "cannot_connect"
    except LedvanceCloudError:
        _LOGGER.exception("Unexpected answer from the Ledvance cloud")
        errors["base"] = "unknown"
    return None


class LedvanceConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add a Ledvance account."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the account."""
        errors: dict[str, str] = {}
        if user_input is not None:
            cloud = _cloud(self.hass, user_input)
            uid = await _async_ask(cloud.async_login, errors)
            if uid:
                await self.async_set_unique_id(uid)
                self._abort_if_unique_id_configured()
                devices = await _async_ask(cloud.async_get_devices, errors)
                if devices is not None:
                    return self.async_create_entry(
                        title=user_input[CONF_EMAIL],
                        data={
                            **user_input,
                            CONF_DEVICES: {
                                device.id: device_to_dict(device) for device in devices
                            },
                        },
                    )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(_USER_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_dhcp(
        self, discovery_info: DhcpServiceInfo
    ) -> ConfigFlowResult:
        """Learn the address of a known device from its MAC address."""
        mac = format_mac(discovery_info.macaddress)
        for entry in self._async_current_entries(include_ignore=False):
            for device_id, device in entry.data.get(CONF_DEVICES, {}).items():
                if device.get("mac") and format_mac(device["mac"]) == mac:
                    async_set_address(
                        self.hass, entry, device_id, discovery_info.ip, None
                    )
        return self.async_abort(reason="already_configured")

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start asking for the new password."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the new password."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**entry.data, CONF_PASSWORD: user_input[CONF_PASSWORD]}
            uid = await _async_ask(_cloud(self.hass, data).async_login, errors)
            if uid:
                await self.async_set_unique_id(uid)
                self._abort_if_unique_id_mismatch(reason="wrong_account")
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): _PASSWORD}),
            description_placeholders={"email": entry.data[CONF_EMAIL]},
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(entry: LedvanceConfigEntry) -> LedvanceOptionsFlow:
        """Return the options flow."""
        return LedvanceOptionsFlow()


class LedvanceOptionsFlow(OptionsFlow):
    """Add devices, change one, or change the cloud account."""

    def __init__(self) -> None:
        """Start without a device chosen."""
        # Devices about to be added, in the form they are stored in.
        self._new: dict[str, dict[str, Any]] = {}
        self._to_name: list[str] = []
        self._names: dict[str, dict[str, Any]] = {}
        # The device being changed or added by hand, as it will be stored.
        self._device: dict[str, Any] = {}

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask what to change."""
        return self.async_show_menu(
            step_id="init", menu_options=["add_device", "reconfigure", "cloud"]
        )

    async def async_step_add_device(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask whether to add a device of the account or one by hand."""
        if self.config_entry.data.get(CONF_CLOUD_DISABLED):
            return await self.async_step_add_manual()
        return self.async_show_menu(
            step_id="add_device", menu_options=["add_cloud", "add_manual"]
        )

    async def async_step_add_cloud(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer the devices of the account that are not set up yet."""
        entry = self.config_entry
        if user_input is not None:
            self._to_name = list(user_input[CONF_DEVICES])
            return await self.async_step_name_device()
        errors: dict[str, str] = {}
        devices = await _async_ask(
            _cloud(self.hass, entry.data).async_get_devices, errors
        )
        if devices is None:
            if errors["base"] == "invalid_auth":
                entry.async_start_reauth(self.hass)
            return self.async_abort(reason=errors["base"])
        known = entry.data.get(CONF_DEVICES, {})
        addresses = async_dhcp_addresses(self.hass)
        for device in devices:
            if device.id in known:
                continue
            data = device_to_dict(device)
            mac = device.mac.replace(":", "").lower() if device.mac else None
            if host := addresses.get(mac):
                data["host"] = host
            self._new[device.id] = data
        if not self._new:
            return self.async_abort(reason="no_new_devices")
        options = sorted(
            (
                SelectOptionDict(
                    value=device_id,
                    label=f"{data['name']} ({data.get('host') or device_id})",
                )
                for device_id, data in self._new.items()
            ),
            key=lambda option: option["label"].casefold(),
        )
        return self.async_show_form(
            step_id="add_cloud",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_DEVICES): SelectSelector(
                        SelectSelectorConfig(
                            options=options,
                            multiple=True,
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
        )

    async def async_step_add_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a device's id, address and key, then read its data points."""
        errors: dict[str, str] = {}
        if user_input is not None:
            device_id = user_input[CONF_DEVICE_ID].strip()
            host = user_input[CONF_HOST].strip()
            key = user_input[CONF_LOCAL_KEY].strip()
            protocol = _protocol(user_input)
            if device_id in self.config_entry.data.get(CONF_DEVICES, {}):
                errors[CONF_DEVICE_ID] = "device_exists"
            elif not _is_ip(host):
                errors[CONF_HOST] = "invalid_host"
            else:
                try:
                    version, dps = await self.hass.async_add_executor_job(
                        read_status, device_id, host, key, protocol
                    )
                except KeyRejected:
                    errors["base"] = "invalid_key"
                except ReadError:
                    errors["base"] = "device_not_answering"
                else:
                    info = CloudDevice(
                        id=device_id,
                        name=user_input[CONF_NAME].strip() or device_id,
                        local_key=key,
                        category="",
                        product_id="",
                        mac=None,
                        data_points=guess_data_points(dps),
                    )
                    self._device = {
                        **device_to_dict(info),
                        "host": host,
                        "version": version,
                        "protocol": protocol,
                    }
                    return await self.async_step_entities()
        schema = vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): TextSelector(),
                vol.Optional(CONF_NAME): TextSelector(),
                vol.Required(CONF_HOST): TextSelector(),
                vol.Required(CONF_LOCAL_KEY): TextSelector(),
                vol.Required(CONF_PROTOCOL, default=AUTO): _PROTOCOL_SELECTOR,
            }
        )
        return self.async_show_form(
            step_id="add_manual",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )

    async def async_step_name_device(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the name and area of each new device."""
        if user_input is not None:
            self._names[self._to_name.pop(0)] = user_input
        if self._to_name:
            name = self._new[self._to_name[0]]["name"]
            schema = vol.Schema(
                {
                    vol.Required(CONF_NAME, default=name): TextSelector(),
                    vol.Optional(ATTR_AREA_ID): AreaSelector(),
                }
            )
            return self.async_show_form(
                step_id="name_device",
                data_schema=schema,
                description_placeholders={"device": name},
            )

        entry = self.config_entry
        devices = dict(entry.data.get(CONF_DEVICES, {}))
        registry = dr.async_get(self.hass)
        for device_id, settings in self._names.items():
            data = devices[device_id] = self._new[device_id]
            # Created here so that the entities get their ids from this name.
            device_entry = registry.async_get_or_create(
                config_entry_id=entry.entry_id,
                identifiers={(DOMAIN, device_id)},
                name=data["name"],
                manufacturer=MANUFACTURER,
                model_id=data["product_id"] or None,
            )
            name = settings[CONF_NAME].strip()
            registry.async_update_device(
                device_entry.id,
                name_by_user=name if name and name != data["name"] else None,
                area_id=settings.get(ATTR_AREA_ID),
            )
        self.hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_DEVICES: devices}
        )
        self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return self.async_create_entry(data=dict(entry.options))

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which device to change."""
        devices = self.config_entry.data.get(CONF_DEVICES, {})
        if user_input is not None:
            self._device = dict(devices[user_input[CONF_DEVICE]])
            return await self.async_step_device()
        if not devices:
            return self.async_abort(reason="no_devices")
        options = sorted(
            (
                SelectOptionDict(
                    value=device_id,
                    label=f"{device['name']} ({device.get('host') or '-'})",
                )
                for device_id, device in devices.items()
            ),
            key=lambda option: option["label"].casefold(),
        )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_DEVICE): SelectSelector(
                        SelectSelectorConfig(
                            options=options, mode=SelectSelectorMode.DROPDOWN
                        )
                    )
                }
            ),
        )

    async def async_step_device(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for address, protocol version and local key."""
        device = self._device
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input.get(CONF_HOST, "").strip()
            if host and not _is_ip(host):
                errors[CONF_HOST] = "invalid_host"
            else:
                protocol = _protocol(user_input)
                if protocol:
                    device["version"] = protocol
                elif host != device.get("host") or device.get("protocol"):
                    device["version"] = None
                device["host"] = host or None
                device["protocol"] = protocol
                device["local_key"] = user_input[CONF_LOCAL_KEY].strip()
                if configurable(device_from_dict(device)):
                    return await self.async_step_entities()
                return self._async_save_device()
        schema = vol.Schema(
            {
                vol.Optional(CONF_HOST): TextSelector(),
                vol.Required(CONF_PROTOCOL): _PROTOCOL_SELECTOR,
                vol.Required(CONF_LOCAL_KEY): TextSelector(),
            }
        )
        suggested = user_input or {
            CONF_HOST: device.get("host") or "",
            CONF_PROTOCOL: _option(device.get("protocol")),
            CONF_LOCAL_KEY: device["local_key"],
        }
        return self.async_show_form(
            step_id="device",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            description_placeholders={"device": device["name"]},
            errors=errors,
        )

    async def async_step_entities(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which entity type each data point gets."""
        device = self._device
        fields = {_field(dp): dp for dp in configurable(device_from_dict(device))}
        if user_input is not None:
            device["entities"] = {
                str(dp.id): user_input[name]
                for name, dp in fields.items()
                if user_input.get(name, AUTO) != AUTO
            }
            if device["id"] in self.config_entry.data.get(CONF_DEVICES, {}):
                return self._async_save_device()
            self._new = {device["id"]: device}
            self._to_name = [device["id"]]
            return await self.async_step_name_device()
        current = device.get("entities", {})
        schema = vol.Schema(
            {
                vol.Required(name, default=current.get(str(dp.id), AUTO)): (
                    SelectSelector(
                        SelectSelectorConfig(
                            options=[AUTO, NO_ENTITY, *choices(dp)],
                            translation_key="entity_type",
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    )
                )
                for name, dp in fields.items()
            }
        )
        return self.async_show_form(
            step_id="entities",
            data_schema=schema,
            description_placeholders={"device": device["name"]},
        )

    @callback
    def _async_save_device(self) -> ConfigFlowResult:
        """Store the changed device and reload."""
        entry = self.config_entry
        devices = entry.data[CONF_DEVICES]
        new = self._device
        self.hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_DEVICES: {**devices, new["id"]: new}}
        )
        self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return self.async_create_entry(data=dict(entry.options))

    async def async_step_cloud(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the account, or whether to use the cloud at all."""
        entry = self.config_entry
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**entry.data, **user_input}
            if not user_input[CONF_CLOUD_DISABLED]:
                uid = await _async_ask(_cloud(self.hass, data).async_login, errors)
                if uid and uid != entry.unique_id:
                    errors["base"] = "wrong_account"
            if not errors:
                self.hass.config_entries.async_update_entry(
                    entry, data=data, title=data[CONF_EMAIL]
                )
                self.hass.config_entries.async_schedule_reload(entry.entry_id)
                return self.async_create_entry(data=dict(entry.options))
        schema = _USER_SCHEMA.extend(
            {vol.Required(CONF_CLOUD_DISABLED, default=False): BooleanSelector()}
        )
        return self.async_show_form(
            step_id="cloud",
            data_schema=self.add_suggested_values_to_schema(
                schema, user_input or entry.data
            ),
            errors=errors,
        )


def _option(protocol: str | None) -> str:
    """Return the selector option of a protocol version."""
    return protocol.replace(".", "_") if protocol else AUTO


# Translation keys allow no dots, so the options spell versions with "_".
_PROTOCOL_SELECTOR = SelectSelector(
    SelectSelectorConfig(
        options=[AUTO, *(_option(version) for version in VERSIONS)],
        translation_key=CONF_PROTOCOL,
        mode=SelectSelectorMode.DROPDOWN,
    )
)


def _protocol(user_input: Mapping[str, Any]) -> str | None:
    """Return the chosen protocol version, or None to find it out."""
    option = user_input[CONF_PROTOCOL]
    return None if option == AUTO else option.replace("_", ".")


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def _field(dp: DataPoint) -> str:
    """Return the form field of a data point, shown as its label."""
    return f"{dp.id} {dp.code}"
