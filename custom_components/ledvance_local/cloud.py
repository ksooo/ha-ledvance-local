"""Client for the Ledvance app's cloud, a Tuya mobile app API.

Used only to log in and to fetch devices, local keys and data point schemas.
Devices are controlled on the LAN.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
import hmac
import json
import logging
import time
from typing import Any
import uuid

import aiohttp

_LOGGER = logging.getLogger(__name__)

# Credentials of the Ledvance Android app, as other clients of this API use
# them. The secret joins the app's certificate hash, BMP key and app secret.
CLIENT_ID = "fx3fvkvusmw45d7jn8xh"
SECRET = "A_armptsqyfpxa4ftvtc739ardncett3uy_cgqx3ku34mh5qdesd7fcaru3gx7tyurr"
USER_AGENT = "TY-UA=APP/Android/1.1.6/SDK/null"
DEVICE_ID = "5fe5abb36728cce7b9cd2185625edccbd6d9bd787e40"

REGIONS = {
    "eu": ("https://a1.tuyaeu.com/api.json", "49"),
    "us": ("https://a1.tuyaus.com/api.json", "1"),
    "cn": ("https://a1.tuyacn.com/api.json", "86"),
    "in": ("https://a1.tuyain.com/api.json", "91"),
}

# The server rejects some actions with SYSTEM_ERROR unless the request carries
# these app parameters, and checks the signature over this subset only.
_APP_PARAMS = {
    "appVersion": "1.1.6",
    "appRnVersion": "5.14",
    "channel": "oem",
    "deviceId": DEVICE_ID,
    "et": "0.0.1",
    "lang": "en",
    "os": "Android",
    "osSystem": "9",
    "platform": "Linux",
    "sdkVersion": "3.10.0",
    "timeZoneId": "Europe/Berlin",
    "ttid": f"sdk_tuya@{CLIENT_ID}",
}
_SIGNED_KEYS = frozenset(
    {
        "a", "v", "lat", "lon", "lang", "deviceId", "imei", "imsi",
        "appVersion", "ttid", "isH5", "h5Token", "os", "clientId", "postData",
        "time", "requestId", "n4h5", "sid", "sp", "et",
    }
)  # fmt: skip

_TIMEOUT = aiohttp.ClientTimeout(total=20)


class LedvanceCloudError(Exception):
    """The cloud failed or rejected a request."""


class CannotConnect(LedvanceCloudError):
    """The cloud is not reachable."""


class InvalidAuth(LedvanceCloudError):
    """E-mail address or password is wrong."""


class _SessionExpired(LedvanceCloudError):
    """The session ID is no longer valid."""


@dataclass(frozen=True, slots=True)
class DataPoint:
    """A data point as the product schema describes it."""

    id: int
    code: str
    # "rw", "ro" or "wr" (write only)
    mode: str
    # bool, value, enum, string, raw or bitmap
    type: str
    # Range of the type, e.g. min, max, scale and step for value.
    spec: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class CloudDevice:
    """A device of the account."""

    id: str
    name: str
    local_key: str
    category: str
    product_id: str
    mac: str | None
    data_points: Mapping[int, DataPoint]


def mobile_hash(data: str) -> str:
    """Return the shuffled MD5 the API signs instead of the post data."""
    digest = hashlib.md5(data.encode()).hexdigest()
    return digest[8:16] + digest[0:8] + digest[24:32] + digest[16:24]


def string_to_sign(params: Mapping[str, str]) -> str:
    """Return the string the request signature covers."""
    parts = []
    for key in sorted(params):
        value = params[key]
        if key not in _SIGNED_KEYS or not value:
            continue
        if key == "postData":
            value = mobile_hash(value)
        parts.append(f"{key}={value}")
    return "||".join(parts)


def encrypt_password(password: str, modulus: str, exponent: str) -> str:
    """Encrypt the password's MD5 with the server's key, without padding."""
    message = hashlib.md5(password.encode()).hexdigest().encode()
    cipher = pow(int.from_bytes(message), int(exponent), int(modulus))
    # The server sends a 1024 bit key but accepts only 256 byte ciphertexts.
    return cipher.to_bytes(256).hex()


def parse_schema(schema: str) -> dict[int, DataPoint]:
    """Return the data points of a product schema."""
    data_points = {}
    for item in json.loads(schema):
        spec = item.get("property") or {}
        data_points[int(item["id"])] = DataPoint(
            id=int(item["id"]),
            code=item.get("code", ""),
            mode=item.get("mode", "rw"),
            type=spec.get("type", item.get("type", "")),
            spec=spec,
        )
    return data_points


class LedvanceCloud:
    """Logged-in access to a Ledvance account."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        email: str,
        password: str,
        region: str,
    ) -> None:
        """Prepare access; nothing is sent before a request."""
        self._session = session
        self._email = email
        self._password = password
        self._endpoint, self._country_code = REGIONS[region]
        self._sid: str | None = None

    async def async_login(self) -> str:
        """Log in and return the account's user ID.

        The Ledvance app may notify about a login from a new device.
        """
        token = await self._api(
            "tuya.m.user.email.token.create",
            {"countryCode": self._country_code, "email": self._email},
            needs_session=False,
        )
        result = await self._api(
            "tuya.m.user.email.password.login",
            {
                "countryCode": self._country_code,
                "email": self._email,
                "ifencrypt": 1,
                "options": '{"group": 1}',
                "passwd": encrypt_password(
                    self._password, token["publicKey"], token["exponent"]
                ),
                "token": token["token"],
            },
            needs_session=False,
        )
        self._sid = result["sid"]
        return result["uid"]

    async def async_get_devices(self) -> list[CloudDevice]:
        """Return the devices of all homes with their schemas."""
        if self._sid is None:
            await self.async_login()
        try:
            return await self._async_get_devices()
        except _SessionExpired:
            _LOGGER.debug("Session expired, logging in again")
            await self.async_login()
            return await self._async_get_devices()

    async def _async_get_devices(self) -> list[CloudDevice]:
        raw_devices: dict[str, dict[str, Any]] = {}
        for home in await self._api("tuya.m.location.list"):
            for device in await self._api(
                "tuya.m.my.group.device.list", extra={"gid": str(home["groupId"])}
            ):
                raw_devices[device["devId"]] = device

        schemas = {
            product["id"]: parse_schema(product["schemaInfo"]["schema"])
            for product in await self._api("tuya.m.device.ref.info.my.list")
            if product.get("schemaInfo", {}).get("schema")
        }

        return [
            CloudDevice(
                id=dev_id,
                name=device.get("name", dev_id),
                local_key=device["localKey"],
                category=device.get("category", ""),
                product_id=device.get("productId", ""),
                mac=device.get("mac"),
                data_points=schemas.get(device.get("productId"), {}),
            )
            for dev_id, device in raw_devices.items()
        ]

    async def _api(
        self,
        action: str,
        payload: Mapping[str, Any] | None = None,
        *,
        extra: Mapping[str, str] | None = None,
        needs_session: bool = True,
    ) -> Any:
        params = {
            **_APP_PARAMS,
            "a": action,
            "clientId": CLIENT_ID,
            "requestId": str(uuid.uuid4()),
            "time": str(int(time.time())),
            "v": "1.0",
            **(extra or {}),
        }
        if needs_session:
            if self._sid is None:
                raise _SessionExpired("Not logged in")
            params["sid"] = self._sid
        data = {}
        if payload is not None:
            data["postData"] = json.dumps(payload, separators=(",", ":"))
        params["sign"] = hmac.new(
            SECRET.encode(),
            string_to_sign({**params, **data}).encode(),
            hashlib.sha256,
        ).hexdigest()

        try:
            async with self._session.post(
                self._endpoint,
                params=params,
                data=data,
                headers={"User-Agent": USER_AGENT},
                timeout=_TIMEOUT,
            ) as response:
                response.raise_for_status()
                result = await response.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError) as err:
            raise CannotConnect(f"{action}: {err}") from err

        if result.get("success"):
            return result["result"]
        code = result.get("errorCode")
        message = f"{action}: {result.get('errorMsg')} ({code})"
        if code == "USER_SESSION_INVALID":
            self._sid = None
            raise _SessionExpired(message)
        if code in ("USER_PASSWD_WRONG", "USER_EMAIL_ILLEGAL"):
            raise InvalidAuth(message)
        raise LedvanceCloudError(message)
