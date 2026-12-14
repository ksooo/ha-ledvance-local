"""Tests for the Ledvance cloud client."""

import asyncio
from collections.abc import AsyncGenerator
import hashlib
import hmac
import json
from typing import Any

from aiohttp import ClientSession
from cryptography.hazmat.primitives.asymmetric import rsa
import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

from custom_components.ledvance_local.cloud import (
    SECRET,
    CannotConnect,
    DataPoint,
    InvalidAuth,
    LedvanceCloud,
    LedvanceCloudError,
    encrypt_password,
    mobile_hash,
    parse_schema,
    string_to_sign,
)

ENDPOINT = "https://a1.tuyaeu.com/api.json"
EMAIL = "user@example.com"
PASSWORD = "secret"
UID = "eu1234567890abcdef"
DEV_ID = "bf0123456789abcdefghij"
PRODUCT_ID = "yy0mpo6vahmhhnyx"

# Schema of a Ledvance desk lamp with warm and cool white, as the cloud sends it.
LAMP_SCHEMA = json.dumps(
    [
        {"id": 20, "code": "switch_led", "mode": "rw", "type": "obj",
         "property": {"type": "bool"}},
        {"id": 21, "code": "work_mode", "mode": "rw", "type": "obj",
         "property": {"type": "enum", "range": ["white", "colour", "scene", "music"]}},
        {"id": 22, "code": "bright_value", "mode": "rw", "type": "obj",
         "property": {"type": "value", "min": 10, "max": 1000, "scale": 0, "step": 1}},
        {"id": 28, "code": "control_data", "mode": "wr", "type": "obj",
         "property": {"type": "string", "maxlen": 255}},
        {"id": 30, "code": "rhythm_mode", "mode": "rw", "type": "raw",
         "property": {"type": "raw", "maxlen": 255}},
    ]
)  # fmt: skip


class FakeServer:
    """Answers API actions and checks every request's signature."""

    def __init__(self) -> None:
        """Start with a working account."""
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=1024)
        self.sessions_issued = 0
        self.expire_next_device_list = False
        self.requests: list[dict[str, Any]] = []
        self.overrides: dict[str, dict[str, Any]] = {}

    async def handle(
        self, method: str, url: URL, data: Any
    ) -> AiohttpClientMockResponse:
        """Return the answer to one request."""
        params = dict(url.query)
        form = dict(data or {})
        signed = {k: v for k, v in params.items() if k != "sign"} | form
        expected = hmac.new(
            SECRET.encode(), string_to_sign(signed).encode(), hashlib.sha256
        ).hexdigest()
        assert params["sign"] == expected
        payload = json.loads(form["postData"]) if "postData" in form else None
        self.requests.append({"params": params, "payload": payload})

        action = params["a"]
        body = self.overrides.get(action) or self._answer(action, params, payload)
        return AiohttpClientMockResponse(method, url, json=body)

    def _answer(
        self, action: str, params: dict[str, str], payload: dict[str, Any] | None
    ) -> dict[str, Any]:
        numbers = self.key.private_numbers()
        if action == "tuya.m.user.email.token.create":
            return ok(
                {
                    "publicKey": str(numbers.public_numbers.n),
                    "exponent": str(numbers.public_numbers.e),
                    "token": "tok",
                }
            )
        if action == "tuya.m.user.email.password.login":
            assert payload is not None
            cipher = int(payload["passwd"], 16)
            md5 = pow(cipher, numbers.d, numbers.public_numbers.n)
            if md5.to_bytes(32).decode() != hashlib.md5(PASSWORD.encode()).hexdigest():
                return error("USER_PASSWD_WRONG")
            self.sessions_issued += 1
            return ok({"sid": f"sid{self.sessions_issued}", "uid": UID})
        if params.get("sid") != f"sid{self.sessions_issued}":
            return error("USER_SESSION_INVALID")
        if action == "tuya.m.location.list":
            return ok([{"groupId": 42, "name": "Home"}])
        if action == "tuya.m.my.group.device.list":
            if self.expire_next_device_list:
                self.expire_next_device_list = False
                return error("USER_SESSION_INVALID")
            assert params["gid"] == "42"
            return ok(
                [
                    {
                        "devId": DEV_ID,
                        "name": "Desk lamp",
                        "localKey": "0123456789abcdef",
                        "category": "dj",
                        "productId": PRODUCT_ID,
                        "mac": "aa:bb:cc:dd:ee:ff",
                    }
                ]
            )
        if action == "tuya.m.device.ref.info.my.list":
            return ok([{"id": PRODUCT_ID, "schemaInfo": {"schema": LAMP_SCHEMA}}])
        raise AssertionError(f"unexpected action {action}")


def ok(result: Any) -> dict[str, Any]:
    """Return a successful API answer."""
    return {"success": True, "result": result}


def error(code: str) -> dict[str, Any]:
    """Return a failed API answer."""
    return {"success": False, "errorCode": code, "errorMsg": code.lower()}


@pytest.fixture
def server(aioclient_mock: AiohttpClientMocker) -> FakeServer:
    """Serve the API endpoint."""
    fake = FakeServer()
    aioclient_mock.post(ENDPOINT, side_effect=fake.handle)
    return fake


@pytest.fixture
async def session(
    aioclient_mock: AiohttpClientMocker,
) -> AsyncGenerator[ClientSession]:
    """Return a session whose requests go to the mocker."""
    session = aioclient_mock.create_session(asyncio.get_running_loop())
    yield session
    await session.close()


@pytest.fixture
def cloud(session: ClientSession) -> LedvanceCloud:
    """Return a client for the EU region."""
    return LedvanceCloud(session, EMAIL, PASSWORD, "eu")


def test_mobile_hash() -> None:
    """The MD5 halves are swapped pairwise."""
    # md5("abc") = 900150983cd24fb0 d6963f7d28e17f72
    assert mobile_hash("abc") == "3cd24fb09001509828e17f72d6963f7d"


def test_string_to_sign_skips_unsigned_and_empty() -> None:
    """Only the signed keys with a value count, in key order."""
    params = {
        "v": "1.0",
        "a": "tuya.m.location.list",
        "gid": "42",
        "channel": "oem",
        "lat": "",
        "postData": "abc",
    }
    assert string_to_sign(params) == (
        "a=tuya.m.location.list||postData=3cd24fb09001509828e17f72d6963f7d||v=1.0"
    )


def test_encrypt_password() -> None:
    """The server can recover the password's MD5."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=1024)
    numbers = key.private_numbers()
    encrypted = encrypt_password(
        PASSWORD, str(numbers.public_numbers.n), str(numbers.public_numbers.e)
    )
    assert len(encrypted) == 512
    md5 = pow(int(encrypted, 16), numbers.d, numbers.public_numbers.n)
    assert md5.to_bytes(32).decode() == hashlib.md5(PASSWORD.encode()).hexdigest()


def test_parse_schema() -> None:
    """The property's type wins over the outer type."""
    data_points = parse_schema(LAMP_SCHEMA)
    assert data_points[22] == DataPoint(
        id=22,
        code="bright_value",
        mode="rw",
        type="value",
        spec={"type": "value", "min": 10, "max": 1000, "scale": 0, "step": 1},
    )
    assert data_points[28].mode == "wr"
    assert data_points[30].type == "raw"


async def test_get_devices(server: FakeServer, cloud: LedvanceCloud) -> None:
    """Devices come with local key and the schema of their product."""
    devices = await cloud.async_get_devices()

    assert len(devices) == 1
    device = devices[0]
    assert device.id == DEV_ID
    assert device.name == "Desk lamp"
    assert device.local_key == "0123456789abcdef"
    assert device.category == "dj"
    assert device.mac == "aa:bb:cc:dd:ee:ff"
    assert set(device.data_points) == {20, 21, 22, 28, 30}
    login = server.requests[0]
    assert login["params"]["a"] == "tuya.m.user.email.token.create"
    assert login["payload"] == {"countryCode": "49", "email": EMAIL}


async def test_login_returns_uid(server: FakeServer, cloud: LedvanceCloud) -> None:
    """The user ID identifies the account."""
    assert await cloud.async_login() == UID


async def test_wrong_password(server: FakeServer, session: ClientSession) -> None:
    """A wrong password is reported as such."""
    cloud = LedvanceCloud(session, EMAIL, "wrong", "eu")
    with pytest.raises(InvalidAuth):
        await cloud.async_login()


async def test_expired_session_logs_in_again(
    server: FakeServer, cloud: LedvanceCloud
) -> None:
    """An expired session is renewed once."""
    await cloud.async_login()
    server.expire_next_device_list = True

    devices = await cloud.async_get_devices()

    assert [device.id for device in devices] == [DEV_ID]
    assert server.sessions_issued == 2


async def test_other_error(server: FakeServer, cloud: LedvanceCloud) -> None:
    """Unknown errors carry the server's code."""
    server.overrides["tuya.m.user.email.token.create"] = error("SYSTEM_ERROR")
    with pytest.raises(LedvanceCloudError, match="SYSTEM_ERROR"):
        await cloud.async_login()


async def test_cannot_connect(
    aioclient_mock: AiohttpClientMocker, cloud: LedvanceCloud
) -> None:
    """Network errors are reported as unreachable."""
    aioclient_mock.post(ENDPOINT, exc=TimeoutError)
    with pytest.raises(CannotConnect):
        await cloud.async_login()
