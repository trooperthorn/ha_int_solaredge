# Changelog

## Unreleased

- Added a device for every power optimizer in use, and a Fault binary sensor on
  every inverter, meter, battery, and optimizer. Fault is on while SolarEdge has
  an open alert for that device and lists the alerts in its `alerts` attribute.
  Neither uses extra API credits, and both work with per-device telemetry off.
  SolarEdge's V2 API offers no per-panel power or energy.
- Added an Optimizers sensor with the number in use, and an `alerts` attribute
  on the Open alerts sensor. The notification blueprint now names each alert.
- Fixed Site Access setup, reauthentication, and reconfiguration never
  finishing. SolarEdge Connect redirects back with `code` and `site_id` but no
  `state`, so Home Assistant's automatic OAuth return cannot resume the flow.
  The flow now offers a step where you paste the address SolarEdge redirected
  to; the automatic return is still available. The Site ID is still asked for
  and checked with `GET /sites/{id}`. Stored entry data is unchanged.
- Fixed setup failing with HTTP 400 `Failed to convert [...] to required type
  [Instant] for field [from]`. The V2 API requires `from`/`to` as instants with
  a zone; window bounds are still computed in site wall-clock time but are now
  sent as UTC (`...Z`).
- Added tests proving that the API key, access token, refresh token, and
  client secret never reach a log line, an error message, or a request URL
  when the site call or the token refresh fails. Prompted by the core V1
  `solaredge` integration writing its API key to the log on a 503; see
  docs/security.md (Logs) and docs/decisions.md.
- Test fixture `mock_api` accepts an exception to fail a route at the
  transport level.
- Added tests for the properties docs/security.md and docs/protocol.md
  described as tested without an assertion behind them: the API client never
  calls `raise_for_status()`, a 429 retries after its `Retry-After` and a
  spent monthly quota after six hours with no earlier attempt, a token refresh
  keeps the refresh token and client secret out of the request URL, and every
  documented query parameter and the `MW` power unit is checked.
- The suite runs on Home Assistant 2026.11.1 with the `pytest-homeassistant`
  harness, replacing `pytest-homeassistant-custom-component`; see
  docs/decisions.md.
- Requires Home Assistant 2026.12.0 or later. The suite runs on 2026.12.0, and
  CI also fails on Python older than 3.14.2, which that release requires.
- When SolarEdge cannot be reached (timeout, connection error, or a token
  refresh that gets no response), the outage is logged once at info level
  instead of error, through core's `UpdateFailedUnreachable`. An error answer
  from the API, and a TLS failure such as a certificate that fails
  verification, are still logged once at error level.
- The manifest declares the Marketplace category `energy.solar_batteries` and
  the connectivity `cloud`, the values of the core `solaredge` integration.
  The README installs through the Marketplace instead of HACS, which Home
  Assistant blocks from 2026.11, and marks the GitHub-only install steps so
  the Marketplace page leaves them out.

## 2026.09.29.2

- First release. Reads a SolarEdge site through the Monitoring API v2 with
  Site Access (OAuth 2.0) or Fleet Access (App API Key), replacing the V1 API
  that SolarEdge switches off on November 3, 2026.
