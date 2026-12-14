"""Find the IP address and protocol version of devices on the LAN."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import json
import logging
import os

from tinytuya import decrypt_udp

_LOGGER = logging.getLogger(__name__)

# 6666 carries plain broadcasts (protocol 3.1), 6667 encrypted ones (3.3+).
PORTS = (6666, 6667)


@dataclass(frozen=True, slots=True)
class Announcement:
    """What a device broadcasts about itself."""

    device_id: str
    host: str
    version: str


def parse_broadcast(data: bytes) -> Announcement | None:
    """Return the announcement in a broadcast, if it is one."""
    try:
        payload = json.loads(decrypt_udp(data))
        return Announcement(
            device_id=payload["gwId"],
            host=payload["ip"],
            version=str(payload["version"]),
        )
    except Exception:
        # Anything else on these ports is noise.
        return None


class Discovery(asyncio.DatagramProtocol):
    """Listens for device broadcasts.

    The ports are opened with SO_REUSEPORT, so other integrations listening
    on them, like localtuya, keep working.
    """

    def __init__(self, on_announcement: Callable[[Announcement], None]) -> None:
        """Report every announcement to the callback."""
        self._on_announcement = on_announcement
        self._transports: list[asyncio.DatagramTransport] = []

    async def async_start(self) -> None:
        """Open the ports."""
        loop = asyncio.get_running_loop()
        reuse = {"reuse_port": True} if os.name != "nt" else {}
        for port in PORTS:
            transport, _ = await loop.create_datagram_endpoint(
                lambda: self, local_addr=("0.0.0.0", port), **reuse
            )
            self._transports.append(transport)

    def close(self) -> None:
        """Close the ports."""
        for transport in self._transports:
            transport.close()
        self._transports.clear()

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        """Handle one broadcast."""
        if announcement := parse_broadcast(data):
            self._on_announcement(announcement)
        else:
            _LOGGER.debug("Ignoring datagram from %s", addr[0])
