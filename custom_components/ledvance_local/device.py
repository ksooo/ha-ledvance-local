"""Local connection to one device over the Tuya LAN protocol."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from enum import Enum, auto
import logging
import queue
import threading
import time
from typing import Any

import tinytuya

from homeassistant.core import HomeAssistant, callback

_LOGGER = logging.getLogger(__name__)

# tinytuya blocks, so every device gets its own thread. receive() waits this
# long for a message before the thread looks at queued commands again, which
# bounds the delay of a command.
_RECEIVE_TIMEOUT = 0.1
_CONNECT_TIMEOUT = 5
_HEARTBEAT_INTERVAL = 10
# Devices answer a status query with all data points; the answer proves the
# connection is alive even when nothing changes.
_STATUS_INTERVAL = 30
_SILENCE_LIMIT = 75
_MAX_BACKOFF = 60
# Tried in this order when the protocol version is unknown.
VERSIONS = ("3.5", "3.4", "3.3", "3.1")

type Listener = Callable[[], None]


class _Outcome(Enum):
    CONNECTED = auto()
    KEY_REJECTED = auto()
    FAILED = auto()


class LocalDevice:
    """Keeps a connection to a device open and mirrors its data points."""

    def __init__(
        self,
        hass: HomeAssistant,
        device_id: str,
        local_key: str,
        on_key_error: Callable[[], None] | None = None,
        on_version_found: Callable[[str, str], None] | None = None,
    ) -> None:
        """Prepare the connection; start() opens it once an address is known.

        on_version_found gets host and version once a connection works that
        was started without knowing the version.
        """
        self.hass = hass
        self.device_id = device_id
        self.dps: dict[str, Any] = {}
        self.available = False
        self._local_key = local_key
        self._on_key_error = on_key_error
        self._on_version_found = on_version_found
        self._target: tuple[str, str | None] | None = None
        self._listeners: list[Listener] = []
        self._commands: queue.SimpleQueue[dict[str, Any]] = queue.SimpleQueue()
        self._wake = threading.Event()
        self._stopping = False
        self._thread: threading.Thread | None = None

    @property
    def host(self) -> str | None:
        """Return the address in use."""
        return self._target[0] if self._target else None

    def set_target(self, host: str, version: str | None) -> None:
        """Connect to this address; without a version, find it out."""
        if self._target != (host, version):
            _LOGGER.debug("%s: target %s, protocol %s", self.device_id, host, version)
            self._target = (host, version)
            self._wake.set()

    def set_local_key(self, local_key: str) -> None:
        """Use a new local key, e.g. after the device was paired again."""
        if local_key != self._local_key:
            self._local_key = local_key
            self._wake.set()

    @callback
    def register_listener(self, listener: Listener) -> Callable[[], None]:
        """Call listener on every change of data points or availability."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def start(self) -> None:
        """Start the connection thread."""
        self._thread = threading.Thread(
            target=self._run, name=f"ledvance_local {self.device_id}", daemon=True
        )
        self._thread.start()

    async def async_stop(self) -> None:
        """Close the connection and end the thread."""
        self._stopping = True
        self._wake.set()
        if self._thread:
            await self.hass.async_add_executor_job(self._thread.join)

    def send(self, dps: Mapping[int | str, Any]) -> None:
        """Queue data points to set; the device confirms with an update."""
        self._commands.put({str(dp): value for dp, value in dps.items()})
        self._wake.set()

    @callback
    def _async_publish(self, dps: Mapping[str, Any] | None, available: bool) -> None:
        if dps:
            self.dps.update(dps)
        elif self.available == available:
            return
        self.available = available
        for listener in list(self._listeners):
            listener()

    def _publish(self, dps: Mapping[str, Any] | None, available: bool) -> None:
        self.hass.loop.call_soon_threadsafe(self._async_publish, dps, available)

    def _run(self) -> None:
        backoff = 1
        while not self._stopping:
            target = self._target
            if target is None:
                self._wake.wait()
                self._wake.clear()
                continue
            # Commands issued while disconnected are stale by now.
            while not self._commands.empty():
                self._commands.get_nowait()
            version = target[1]
            outcomes = []
            for candidate in (version,) if version else VERSIONS:
                if self._stopping or self._target != target:
                    break
                try:
                    outcome = self._session(target, candidate, self._local_key)
                except Exception:
                    _LOGGER.exception("%s: connection failed", self.device_id)
                    outcome = _Outcome.FAILED
                outcomes.append(outcome)
                if outcome is _Outcome.CONNECTED:
                    break
            self._publish(None, False)
            if self._stopping:
                break
            # Without a known version every other version is rejected too, so
            # only a rejection by all of them points at the key.
            if (
                outcomes
                and all(outcome is _Outcome.KEY_REJECTED for outcome in outcomes)
                and self._on_key_error
            ):
                self.hass.loop.call_soon_threadsafe(self._on_key_error)
            connected = _Outcome.CONNECTED in outcomes
            backoff = 1 if connected else min(backoff * 2, _MAX_BACKOFF)
            self._wake.wait(backoff)
            self._wake.clear()

    def _session(
        self, target: tuple[str, str | None], version: str, local_key: str
    ) -> _Outcome:
        """Run one connection with this version until it ends."""
        host, known_version = target
        device = tinytuya.Device(
            self.device_id,
            host,
            local_key,
            version=float(version),
            persist=True,
            connection_timeout=_CONNECT_TIMEOUT,
            connection_retry_limit=1,
            send_retry_limit=0,
        )
        try:
            status = device.status()
            if not status or "Err" in status:
                _LOGGER.debug("%s: protocol %s: %s", self.device_id, version, status)
                if status and status.get("Err") == str(tinytuya.ERR_KEY_OR_VER):
                    return _Outcome.KEY_REJECTED
                return _Outcome.FAILED
            if known_version is None and self._on_version_found:
                self.hass.loop.call_soon_threadsafe(
                    self._on_version_found, host, version
                )
            self._publish(status.get("dps"), True)

            device.set_socketTimeout(_RECEIVE_TIMEOUT)
            now = time.monotonic()
            last_heartbeat = last_query = last_heard = now
            while (
                not self._stopping
                and self._target == target
                and self._local_key == local_key
            ):
                self._wake.clear()
                while not self._commands.empty():
                    result = device.set_multiple_values(
                        self._commands.get_nowait(), nowait=True
                    )
                    if result and "Err" in result:
                        _LOGGER.debug("%s: %s", self.device_id, result)
                        return _Outcome.CONNECTED

                now = time.monotonic()
                if now - last_heard > _SILENCE_LIMIT:
                    _LOGGER.debug("%s: no answer, reconnecting", self.device_id)
                    return _Outcome.CONNECTED
                if now - last_query >= _STATUS_INTERVAL:
                    device.status(nowait=True)
                    last_query = last_heartbeat = now
                elif now - last_heartbeat >= _HEARTBEAT_INTERVAL:
                    device.heartbeat(nowait=True)
                    last_heartbeat = now

                message = device.receive()
                if message is None:
                    continue
                if "Err" in message:
                    _LOGGER.debug("%s: %s", self.device_id, message)
                    return _Outcome.CONNECTED
                last_heard = time.monotonic()
                if dps := message.get("dps"):
                    self._publish(dps, True)
            return _Outcome.CONNECTED
        finally:
            device.close()


class ReadError(Exception):
    """The device did not answer."""


class KeyRejected(ReadError):
    """The device rejected the key with every protocol version tried."""


def read_status(
    device_id: str, host: str, local_key: str, version: str | None
) -> tuple[str, dict[str, Any]]:
    """Return the protocol version that works and the device's data points.

    Blocks; without a version, all are tried.
    """
    rejected = True
    for candidate in (version,) if version else VERSIONS:
        device = tinytuya.Device(
            device_id,
            host,
            local_key,
            version=float(candidate),
            connection_timeout=_CONNECT_TIMEOUT,
            connection_retry_limit=1,
        )
        try:
            status = device.status()
        finally:
            device.close()
        if status and "Err" not in status and isinstance(status.get("dps"), dict):
            return candidate, status["dps"]
        _LOGGER.debug("%s: protocol %s: %s", device_id, candidate, status)
        if not status or status.get("Err") != str(tinytuya.ERR_KEY_OR_VER):
            rejected = False
    raise KeyRejected if rejected else ReadError
