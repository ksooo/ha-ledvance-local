"""Tests for the local device connection."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable, Generator
import queue
from typing import Any, ClassVar
from unittest.mock import MagicMock, patch

import pytest

from custom_components.ledvance_local.device import (
    KeyRejected,
    LocalDevice,
    ReadError,
    read_status,
)
from homeassistant.core import HomeAssistant

DEV_ID = "bf0123456789abcdefghij"
HOST = "192.168.1.23"


class FakeTuya:
    """Stand-in for tinytuya.Device, driven by the test."""

    instances: ClassVar[list[FakeTuya]] = []
    # A status, or a function of the protocol version that returns one.
    status_result: ClassVar[Any] = {}

    def __init__(self, dev_id: str, address: str, local_key: str, **kwargs: Any):
        """Record how the connection was opened."""
        self.address = address
        self.local_key = local_key
        self.version = kwargs["version"]
        self.messages: queue.SimpleQueue[dict[str, Any]] = queue.SimpleQueue()
        self.sent: list[dict[str, Any]] = []
        self.closed = False
        FakeTuya.instances.append(self)

    def status(self, nowait: bool = False) -> dict[str, Any] | None:
        """Answer the first status query."""
        if nowait:
            return None
        result = FakeTuya.status_result
        return result(self.version) if callable(result) else result

    def set_socketTimeout(self, timeout: float) -> None:
        """Accept the timeout."""

    def heartbeat(self, nowait: bool = True) -> None:
        """Accept a heartbeat."""

    def set_multiple_values(self, data: dict[str, Any], nowait: bool = False) -> None:
        """Record a command."""
        self.sent.append(data)

    def receive(self) -> dict[str, Any] | None:
        """Return the next message the test queued."""
        try:
            return self.messages.get(timeout=0.01)
        except queue.Empty:
            return None

    def close(self) -> None:
        """Mark the connection closed."""
        self.closed = True


@pytest.fixture(autouse=True)
def fake_tuya() -> Generator[type[FakeTuya]]:
    """Replace tinytuya's device class."""
    FakeTuya.instances = []
    FakeTuya.status_result = {"dps": {"20": True, "22": 500}}
    with patch("custom_components.ledvance_local.device.tinytuya.Device", FakeTuya):
        yield FakeTuya


async def wait_for(condition: Callable[[], bool]) -> None:
    """Let the thread and the event loop work until condition holds."""
    for _ in range(300):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition not met")


@pytest.fixture
async def device(hass: HomeAssistant) -> AsyncGenerator[LocalDevice]:
    """Return a started device whose address is not known yet."""
    device = LocalDevice(hass, DEV_ID, "0123456789abcdef")
    device.start()
    yield device
    await device.async_stop()


@pytest.fixture
async def connected(device: LocalDevice) -> LocalDevice:
    """Return the device once it is connected."""
    device.set_target(HOST, "3.5")
    await wait_for(lambda: device.available)
    return device


async def test_connects_and_mirrors_status(device: LocalDevice) -> None:
    """The first status fills the data points."""
    listener = MagicMock()
    device.register_listener(listener)

    device.set_target(HOST, "3.5")
    await wait_for(lambda: device.available)

    assert device.dps == {"20": True, "22": 500}
    assert FakeTuya.instances[0].address == HOST
    assert FakeTuya.instances[0].version == 3.5
    listener.assert_called()


async def test_push_updates(connected: LocalDevice) -> None:
    """Data points the device pushes are merged."""
    FakeTuya.instances[0].messages.put({"dps": {"22": 800}})

    await wait_for(lambda: connected.dps.get("22") == 800)
    assert connected.dps["20"] is True


async def test_send(connected: LocalDevice) -> None:
    """Commands reach the device with string keys."""
    connected.send({20: False, "22": 10})

    await wait_for(lambda: bool(FakeTuya.instances[0].sent))
    assert FakeTuya.instances[0].sent == [{"20": False, "22": 10}]


async def test_reconnects_after_error(connected: LocalDevice) -> None:
    """A broken connection makes the device unavailable until it is back."""
    FakeTuya.instances[0].messages.put({"Err": "905", "Error": "offline"})

    await wait_for(lambda: not connected.available)
    assert FakeTuya.instances[0].closed
    await wait_for(lambda: connected.available)
    assert len(FakeTuya.instances) == 2


async def test_new_target_reconnects(connected: LocalDevice) -> None:
    """A new address from discovery opens a new connection."""
    connected.set_target("192.168.1.99", "3.5")

    await wait_for(lambda: len(FakeTuya.instances) == 2 and connected.available)
    assert FakeTuya.instances[1].address == "192.168.1.99"


async def test_key_error(hass: HomeAssistant) -> None:
    """A rejected key is reported so the key can be fetched again."""
    FakeTuya.status_result = {"Err": "914", "Error": "check key or version"}
    on_key_error = MagicMock()
    device = LocalDevice(hass, DEV_ID, "wrong", on_key_error)
    device.start()
    device.set_target(HOST, "3.3")

    await wait_for(lambda: on_key_error.called)

    assert not device.available
    await device.async_stop()


async def test_waits_for_address(device: LocalDevice) -> None:
    """Nothing is opened before discovery found the device."""
    await asyncio.sleep(0.05)

    assert not FakeTuya.instances


async def test_version_detection(hass: HomeAssistant) -> None:
    """Without a version, versions are tried until one works."""
    FakeTuya.status_result = lambda version: (
        {"dps": {"20": True}} if version == 3.4 else {"Err": "914"}
    )
    on_key_error = MagicMock()
    on_version_found = MagicMock()
    device = LocalDevice(
        hass, DEV_ID, "0123456789abcdef", on_key_error, on_version_found
    )
    device.start()
    device.set_target(HOST, None)

    await wait_for(lambda: device.available)

    assert [tuya.version for tuya in FakeTuya.instances] == [3.5, 3.4]
    on_version_found.assert_called_once_with(HOST, "3.4")
    on_key_error.assert_not_called()
    await device.async_stop()


async def test_key_rejected_by_every_version(hass: HomeAssistant) -> None:
    """Only a rejection by every version is reported as a key error."""
    FakeTuya.status_result = {"Err": "914", "Error": "check key or version"}
    on_key_error = MagicMock()
    device = LocalDevice(hass, DEV_ID, "wrong", on_key_error)
    device.start()
    device.set_target(HOST, None)

    await wait_for(lambda: on_key_error.called)

    assert [tuya.version for tuya in FakeTuya.instances][:4] == [3.5, 3.4, 3.3, 3.1]
    await device.async_stop()


def test_read_status_finds_version() -> None:
    """A one-off read tries the versions until one answers."""
    FakeTuya.status_result = lambda version: (
        {"dps": {"20": True}} if version == 3.3 else {"Err": "914"}
    )

    assert read_status(DEV_ID, HOST, "key", None) == ("3.3", {"20": True})
    assert [tuya.version for tuya in FakeTuya.instances] == [3.5, 3.4, 3.3]
    assert all(tuya.closed for tuya in FakeTuya.instances)


def test_read_status_errors() -> None:
    """A key rejected by every version differs from no answer at all."""
    FakeTuya.status_result = {"Err": "914"}
    with pytest.raises(KeyRejected):
        read_status(DEV_ID, HOST, "key", None)

    FakeTuya.status_result = {"Err": "901"}
    with pytest.raises(ReadError):
        read_status(DEV_ID, HOST, "key", "3.3")
    assert FakeTuya.instances[-1].version == 3.3
