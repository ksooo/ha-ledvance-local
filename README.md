# Ledvance Local for Home Assistant

Controls LEDVANCE smart Wi-Fi devices over the local network.
Your LEDVANCE app account is used once to read the devices, their keys and
what they can do; switching and dimming then go straight to the device.

The devices run Tuya firmware, but their keys are only in LEDVANCE's own
Tuya cloud, which Home Assistant's Tuya integration and localtuya's cloud
setup cannot read. Without this integration they have to be entered in
localtuya by hand, data point by data point.

Not affiliated with or endorsed by LEDVANCE GmbH. LEDVANCE is a trademark
of LEDVANCE GmbH.

## Requirements

* Home Assistant 2026.12 or newer
* A LEDVANCE app account with the devices added to it
* Home Assistant in the same network as the devices, able to receive their
  UDP broadcasts on ports 6666 and 6667. In a container this needs host
  networking.

## Installation

With [HACS](https://hacs.xyz): add `https://github.com/ksooo/ha-ledvance-local`
as a custom repository of type *Integration*, install **Ledvance Local** and
restart Home Assistant.

Without HACS: copy `custom_components/ledvance_local` into the
`custom_components` folder of your configuration and restart.

## Setup

*Settings -> Devices & services -> Add integration -> Ledvance Local*, then
enter the e-mail address and password of your LEDVANCE app account and the
region it was created in. All devices of the account are added.

*Configure* offers three things:

* **Add new device**: either a device of the account that is not set up
  yet, fetched from the cloud, or a device added by hand with its ID, IP
  address and local key. A device added by hand is asked for its data
  points, so it must be on. Both ask for the device's name and area.
* **Reconfigure existing device**: IP address, protocol version and local
  key, and the entity type of each data point, see below. A fixed IP
  address in the router helps for devices that do not announce themselves.
* **Manage cloud account**: e-mail address, password and region, or not
  using the cloud at all. Without the cloud, devices are added by hand and
  a new local key is entered under the device.

A device is removed with *Delete* on its device page.

*Download diagnostics* on the integration or on a device lists the stored
data and every data point the devices report, without e-mail address,
password, local keys and MAC addresses. Attach it to bug reports.

## How it works

* **Cloud**: asked for the devices, keys and data points at setup and when
  adding a device of the account, never at startup. LEDVANCE tells the
  account about every login. If a device rejects its key, for example
  after it was paired again, the cloud is asked for a new one, once per
  key and start of the integration and at most every 10 minutes. Devices
  new to the account are not added by this.
* **Finding devices**: most devices announce their address and protocol
  version (3.1 to 3.5) every few seconds. Some do not, such as LEDVANCE
  bulbs with protocol 3.5. Their address comes from Home Assistant's DHCP
  discovery, which recognizes them by the MAC address from the cloud, or
  from *Configure*. Without a known version the integration tries 3.5, 3.4,
  3.3 and 3.1 in turn. Address and version are remembered; a version set
  under *Configure* is kept.
* **Connection**: one connection per device stays open. The device reports
  every change at once, including those made with the app or a switch.
  If the connection drops, the device shows as unavailable and the
  integration reconnects after 1, 2, 4, ... up to 60 seconds.

## Entities

Lights get one light entity with what the product supports: brightness,
color temperature from 2700 to 6500 K, color, and for color lamps Tuya's
preset scenes as effects. Everything else is created from the data points
the product describes:

| Data point | Entity |
| --- | --- |
| on/off, writable | switch; socket outlets as main switch, others as setting |
| on/off, read only | binary sensor |
| number, writable | number, as setting |
| number, read only | sensor, with unit and device class where known |
| list of values, writable | select, as setting |
| list of values, read only | sensor |

Text and raw data points, such as scenes, schedules and music mode, get no
entity, because their content is not described. Neither do the lamp
settings countdown, remote control and do not disturb, which are rarely
needed in Home Assistant.

Under *Configure -> Reconfigure existing device* every data point except
those of the light can get another entity type, or none; this also brings
back the three settings above. Entities that no longer belong to a data
point are removed when the integration starts. A text data point
shown as a sensor reports its raw text.

Devices added by hand have no description of their data points. A device
with an on/off value at data point 20 and a mode at 21 is taken for a
LEDVANCE lamp with the usual data points; any other data point is named
after its number and typed by its value: on/off as switch, numbers as
number, everything else gets no entity.

## Development

Tests and formatting run with [uv](https://docs.astral.sh/uv/):

```sh
uv sync
uv run pytest
uv run ruff format
uv run ruff check
```

On GitHub, every push is checked with the HACS validation and Home
Assistant's hassfest, and once a week again against their latest rules.

See [MAINTENANCE.md](MAINTENANCE.md) for the cloud API and the protocol
details.
