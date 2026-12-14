"""Tests for the LAN discovery."""

import json
from unittest.mock import MagicMock

from tinytuya import UDP_NEW, TuyaMessage, pack_message, udpkey
from tinytuya.core.udp_helper import encrypt

from custom_components.ledvance_local.discovery import (
    Announcement,
    Discovery,
    parse_broadcast,
)

DEV_ID = "bf0123456789abcdefghij"


def payload(version: str) -> bytes:
    """Return what a device announces about itself."""
    return json.dumps(
        {"ip": "192.168.1.23", "gwId": DEV_ID, "active": 2, "version": version}
    ).encode()


def framed(data: bytes, prefix: int = 0x55AA, hmac_key: bytes | None = None) -> bytes:
    """Return data in a Tuya message frame as devices send it."""
    if prefix == 0x55AA:
        # Frames from devices carry a return code before the payload.
        data = bytes(4) + data
    message = TuyaMessage(0, UDP_NEW, 0, data, 0, True, prefix, None)
    return pack_message(message, hmac_key=hmac_key)


def test_plain_broadcast() -> None:
    """Protocol 3.1 devices broadcast unencrypted JSON."""
    assert parse_broadcast(framed(payload("3.1"))) == Announcement(
        DEV_ID, "192.168.1.23", "3.1"
    )


def test_encrypted_broadcast() -> None:
    """Protocol 3.3 devices encrypt the JSON with a well-known key."""
    data = framed(encrypt(payload("3.3"), udpkey))
    assert parse_broadcast(data) == Announcement(DEV_ID, "192.168.1.23", "3.3")


def test_protocol_35_broadcast() -> None:
    """Protocol 3.5 devices use the 6699 frame."""
    data = framed(payload("3.5"), prefix=0x6699, hmac_key=udpkey)
    assert parse_broadcast(data) == Announcement(DEV_ID, "192.168.1.23", "3.5")


def test_noise_is_ignored() -> None:
    """Datagrams that are not announcements yield nothing."""
    assert parse_broadcast(b"hello") is None
    assert parse_broadcast(framed(b'{"no": "device"}')) is None


def test_datagram_reaches_callback() -> None:
    """Announcements are passed on, noise is not."""
    on_announcement = MagicMock()
    discovery = Discovery(on_announcement)

    discovery.datagram_received(b"hello", ("192.168.1.2", 6667))
    discovery.datagram_received(framed(payload("3.4")), ("192.168.1.23", 6666))

    on_announcement.assert_called_once_with(Announcement(DEV_ID, "192.168.1.23", "3.4"))
