# Keeping up with LEDVANCE

Nothing here is documented by LEDVANCE or Tuya. The cloud calls follow
other open implementations of the Tuya mobile API and were checked against
one account with four lamps of three products in December 2026.

## Cloud

`custom_components/ledvance_local/cloud.py`

LEDVANCE runs its own app on the Tuya mobile API, `a1.tuya<region>.com/api.json`
with Tuya's regions `eu`, `us`, `cn` and `in`. Every call is a POST with the
parameters in the query string and the payload as form field `postData`.

| Value | |
| --- | --- |
| client ID | `fx3fvkvusmw45d7jn8xh` |
| app version | `1.1.6`, user agent `TY-UA=APP/Android/1.1.6/SDK/null` |
| country code | `49` for `eu`, `1` for `us`, `86` for `cn`, `91` for `in` |

The signature is HMAC-SHA256 over the signed parameters, sorted, as
`key=value` joined with `||`. `postData` is signed not as is but as its MD5
hex with the halves swapped. The key is the app's secret, the constant
`SECRET`. Only the keys in `_SIGNED_KEYS` are signed. Every call carries the app
parameters in `_APP_PARAMS`; `tuya.m.device.ref.info.my.list` fails
without them.

| Step | Call |
| --- | --- |
| RSA key for the password | `tuya.m.user.email.token.create` |
| Login | `tuya.m.user.email.password.login` |
| Homes | `tuya.m.location.list` |
| Devices of a home, with local keys | `tuya.m.my.group.device.list`, `gid` = home ID |
| Data points of the products | `tuya.m.device.ref.info.my.list` |

The password goes as the MD5 hex of the password, encrypted with the
server's RSA key without padding. The key has 1024 bits, but the server
accepts only a ciphertext of 256 bytes, zero-padded in front. Other
implementations send 64 zeros plus 128 bytes; the server rejects that.

`tuya.m.device.get` fails with `SYSTEM_ERROR` in version 1.0 and has no
data points in 2.0; `tuya.m.device.schema.get` does not exist for this app.
The data points come from `ref.info.my.list` instead, per product ID, as a
JSON string in `schemaInfo.schema`.

A session expires after a while; the cloud then answers
`USER_SESSION_INVALID` and the integration logs in again once.

Each login makes LEDVANCE notify the account. The devices are therefore
stored in the config entry at setup and startup does not log in; see the
README for when the cloud is asked.

## Local protocol

`custom_components/ledvance_local/discovery.py`, `device.py`

The Tuya LAN protocol, handled by [tinytuya](https://github.com/jasonacox/tinytuya):
TCP port 6668 with the device's local key, versions 3.1 to 3.5.

Devices broadcast `{"ip", "gwId", "version", ...}` every few seconds: plain
on UDP 6666 (3.1), encrypted on 6667 with a key every Tuya device shares.
3.5 devices are said to use the `6699` frame there. localtuya listens on the
same ports; both open them with `SO_REUSEPORT`.

The two 3.5 bulbs tested (LDVWIFIA100E27RGBW) never broadcast, with or
without a connection, and did not answer tinytuya's discovery request to
UDP 7000 either. For them:

* `manifest.json` asks for DHCP discovery of `registered_devices`: Home
  Assistant reports devices whose MAC address is in the device registry
  under this integration, from DHCP requests and its periodic network scan.
  The MAC addresses from the cloud are the devices' Wi-Fi MAC addresses.
  DHCP discovery reports an address only once, so setup also takes the
  addresses it already knows (`async_discovered_service_info`).
* The options flow takes an IP address by hand.

Devices added by hand get data points from `mapping.guess_data_points`,
which uses the schema of the tested lamps (see Data points) for data points
20 to 41 and guesses the rest from the values of a single status query
(`device.read_status`).

Without a version, `LocalDevice` tries `VERSIONS` in order and reports the
one that answers the status query. A wrong version mostly fails like a
wrong key, with error `914`, so a key error is reported only if every
version got that answer.

tinytuya blocks, so each device has a thread. It sends a heartbeat every 10
seconds and asks for the status every 30, because only the status answer
proves the connection is alive. After 75 seconds without an answer it
reconnects. Error `914` means wrong key or protocol version and triggers a
cloud sync, once per rejected key and start of the integration.

Two 3.3 bulbs accepted a connection from this integration and localtuya at
the same time.

## Data points

The lamps of all three products tested use the codes without `_v2`, but with
the ranges of `_v2`: brightness 10-1000, temperature 0-1000. The light
reads the range from the schema, never from the code. `temp_value` 0 is the
warmest white. `colour_data` is `hhhhssssvvvv` in hex: hue 0-360,
saturation and value 0-1000. Older devices send `rrggbbhhhhssvv` with 8 bit
saturation and value; the light keeps whichever format the device sent.

The schemas give no Kelvin range. 2700-6500 K is assumed, not measured.

The schemas give no scenes either. Color lamps get the presets of Tuya's
lighting instruction set (`scenes.py`) as effects, the same ones localtuya
offers. A scene set by the LEDVANCE app that is none of them shows as no
effect.
Music mode is left out: in it the app drives the lamp through `music_data`
from the phone's microphone.

Codes that get a translated name are in `entity.TRANSLATED_CODES`, with
the platform they are named on; they need an entry under that platform in
both translation files. Shown on another platform, they are named after
their code.
