# LAUFEN SmartControl for Home Assistant

An **unofficial** Home Assistant custom integration for LAUFEN shower toilets
that are controlled by the **LAUFEN SmartControl** app, including the
**Cleanet SIT** and **SIT LITE**.

> **Status: early community integration / cloud API.** This is not affiliated
> with or endorsed by LAUFEN or Roca. The integration reuses the official app's
> Azure AD B2C public client, login policy and redirect URI, and the cloud API
> exposed by its OpenAPI document. Those are not official third-party API
> contracts; reusing them may breach the vendor's terms, may be blocked at any
> time, and is not suitable for safety-critical use. Review the vendor terms and
> your warranty before using it.

## What it does

- Authenticates with the LAUFEN cloud using the same Azure AD B2C public client
  as the official app.
- Discovers the products on your account.
- Polls the product telemetry endpoint and creates sensors dynamically for the
  KPIs your device returns.
- Exposes a generic `laufen_smartcontrol.send_command` service for cloud-to-device
  commands (`productId`, `smartComponentId`, `businessLabel`, `value`).
- Optionally creates action buttons from the product-type library. This is
  **off by default** because the command catalog is shared across models and a
  wrong command can start a wash, dryer or descaling cycle.
- Redacts tokens in diagnostics.

It does **not** flash firmware, bypass the cloud, or talk to the device over
Bluetooth. The SIT is a cloud-first device; the official app uses Bluetooth for
initial provisioning and Wi-Fi/cloud for normal operation.

## Requirements

- Home Assistant 2024.12 or newer.
- A LAUFEN account that already has the device registered in the official
  LAUFEN SmartControl app.
- The device online and connected to your 2.4 GHz WLAN.
- Internet access from Home Assistant to the LAUFEN cloud.

No Python dependencies beyond what Home Assistant already provides.

## Installation

### HACS (custom repository)

1. HACS → Integrations → three-dot menu → **Custom repositories**.
2. Add `https://github.com/pyraei/ha-laufen-smartcontrol` with category
   **Integration**.
3. Install **LAUFEN SmartControl** and restart Home Assistant.

If this checkout is not published at that GitHub URL yet, use the manual
installation below or create your own repository from this directory.

### Manual

Copy `custom_components/laufen_smartcontrol/` into your Home Assistant
`config/custom_components/` directory and restart.

## Setup

1. **Settings → Devices & services → Add integration → LAUFEN SmartControl**.
2. Choose the API culture (`en` if unsure) and **Sign in through the browser**.
3. The dialog shows a `rgpb2c.b2clogin.com` URL. Open it in a browser, sign in
   with the same account as the official app, and complete any consent prompts.
4. After signing in, the browser may show a **blank page**. This is expected:
   LAUFEN redirects to a native-client URL that has no UI. Copy the **complete
   URL from the address bar** (it contains `code=...` and `state=...`) and paste
   it into the dialog. The state is checked; a bare code without the state is
   rejected.
5. Select the device if your account has more than one.
6. Set the polling interval in the integration options (default 60 seconds).

The integration stores a **refresh token**, not your password. Sign-in codes
expire quickly; if the code exchange fails, start the flow again.

### Refresh-token alternative

If the browser flow is inconvenient, choose **Paste a refresh token**. This is
intended for advanced users who already obtained a token through a procedure
they trust. `tools/laufen_probe.py` accepts a refresh token but never prints or
writes one. Treat a refresh token like a password.

## Entities

Sensors are read-only and are created from the telemetry keys your device
returns, for example water temperature, seat temperature, pressures, error
flags, cleaning state and counters. Names come from the product-type library when possible, otherwise
from the API key. Keys whose names indicate boolean semantics (for example
`*_ON`, `ERROR`, `ALARM`, `PRESENCE`) are exposed as binary sensors; numeric and
status keys remain sensors. A boolean value under a key that does not look
boolean is kept as a regular sensor.

Because the RGP telemetry schema is not documented in detail, the first run may
produce generic names. Enable debug logging and share the diagnostics (tokens
are redacted) if a key needs a better name/unit.

## Services

### `laufen_smartcontrol.send_command`

```yaml
service: laufen_smartcontrol.send_command
data:
  entry_id: 01J...           # optional if only one device is configured
  business_label: REAR_WASH_START
  value: "1"
  # product_id: 12345        # optional override
  # smart_component_id: 0    # optional override
  # refresh: true            # default true
```

The correct `businessLabel` and `value` come from the product-type library. Use
the `tools/laufen_probe.py --dump-library` output or the official app's behavior
to identify them. `send_command` is always registered and is a raw command
surface: it is not gated by **enable_controls**, and any Home Assistant user or
automation allowed to call services can operate the device. The `product_id`
and `smart_component_id` overrides are safety-checked against the configured
product/component, but the business label itself is not verified by the
integration. This service is fire-and-forget: the API accepts the command but
may not return a state change immediately.

### `laufen_smartcontrol.refresh`

Force an immediate telemetry poll.

## Optional writable controls

Enable **Create opt-in action buttons and writable setting controls** in the
integration options to expose:

- action buttons for a curated set of library commands (rear/front wash start
  and stop, drying start/stop, cancel all, self-cleaning, cleaning mode);
- selects for the main level settings (water temperature, seat temperature,
  dryer temperature, rear/front pressure and nozzle position, dryer pressure);
- numbers for the wash/dryer timeouts.

These are **not a safety guarantee**. Verify every control against your model
before using it. Both the controls and `send_command` are write surfaces; the
generic service can send any business label, including ones not exposed as
entities. Action buttons are limited to an explicit allowlist so that factory
reset, firmware update, bootloader and component-unlock commands cannot become
buttons.

## Probe / debugging

`tools/laufen_probe.py` performs the same sign-in and dumps the raw product,
telemetry and product-type library JSON. Run it from a checkout, ideally in the
Home Assistant virtual environment:

```bash
python3 tools/laufen_probe.py --product-id 12345 --dump-library --out laufen.json
```

It only performs GET requests. Do not share the output without checking it for
device identifiers. The script never writes tokens to disk.

Diagnostics are available from the integration's device page. They include
product identifiers, SKU/PUUID, component maps, the product-type library and raw
telemetry; tokens are redacted. Review the file before sharing it publicly.

Enable debug logging:

```yaml
logger:
  logs:
    custom_components.laufen_smartcontrol: debug
```

## Technical notes

- Official app: **LAUFEN SmartControl** (the older "Laufen Cleanet" app only
  covers Cleanet Navia/Riva).
- Cloud API base: `https://azapp-rgpiotcore-webapi-pro.azurewebsites.net/api/v1/{culture}/`
- Public OpenAPI document: `https://azapp-rgpiotcore-webapi-pro.azurewebsites.net/swagger/v1/swagger.json`
  ("RGP API Services", currently 1.68.0).
- Auth: Azure AD B2C public client `82e27c77-216c-43d2-8662-bab03bc7831c`,
  tenant `rgpb2c`, app policy
  `b2c_1a_sisuinvitation_rgp_webapi_laufen_tou`, scope
  `https://rgpb2c.onmicrosoft.com/RGP-WebAPI/read`.
- Endpoints used: `GET products`, `GET products/{id}`,
  `GET products/{id}/telemetry`, `GET products/types/{id}/library`, and
  `POST products/cloud-to-device` with
  `{productId, smartComponentId, businessLabel, value}`.

These are the official app's production values extracted from the app and the
public OpenAPI document. They are not an official third-party API contract.

## Known limitations

- **Cloud dependency:** if the device loses Wi-Fi or LAUFEN's cloud is
  unavailable, control and telemetry stop.
- **Unofficial auth:** the official app uses an Azure AD B2C authorization-code
  flow. The public Swagger document does not describe a turnkey third-party auth
  flow, and the app's client ID/policy may change. The observed app flow uses
  no PKCE; this integration validates the `state` parameter but treats the
  callback URL as a credential. If sign-in breaks, the fallback is a fresh
  browser flow or a refresh token.
- **Telemetry schema:** the OpenAPI response for telemetry is generic. This
  integration normalizes several likely shapes; unknown shapes are logged at
  debug level.
- **Commands:** `cloud-to-device` is fire-and-forget. There is no documented ACK
  or readback contract in the spec. Some devices may ignore unsupported labels.
- **Model differences:** the SmartControl app contains several BLE adapters and
  a shared command catalog across LAUFEN/Roca models. Only commands verified on
  your specific SIT/SIT LITE should be automated.
- **Rate limits** are not documented. Keep polling at 60 seconds or slower
  unless you have a reason.
- **No local BLE path:** see the project notes in the GitHub issues if you want
  to investigate the FABAEE02/CEDAAD00 BLE stacks.

## Security

- Your password is never stored. The B2C authorization code is exchanged once;
  only the refresh token is persisted in the config entry, which Home Assistant
  stores unencrypted in `.storage/core.config_entries` and includes in backups.
- Diagnostics redact the refresh/access tokens but include device identifiers
  and telemetry.
- A refresh token grants access to your LAUFEN account; protect Home Assistant
  `.storage` and backups, not just `configuration.yaml`.
- The browser flow puts the authorization code in browser history/clipboard.
  Use a private window, paste promptly, and do not share screenshots of the URL.
- The integration talks directly to LAUFEN's cloud; no third-party server is
  involved.

## Development

```bash
python3 -m compileall custom_components tools tests
python3 -m unittest discover -s tests -v
```

The tests cover the pure parsing helpers and do not require Home Assistant.

## License

MIT for this integration's code. "LAUFEN" and "Cleanet" are trademarks of their
respective owners. No vendor code or app assets are included.
