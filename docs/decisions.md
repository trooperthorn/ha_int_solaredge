# Decisions

## 2026-12-06: Unreachable means SolarEdge gave no answer

Core 2026.12 adds `UpdateFailedUnreachable`, a subclass of `UpdateFailed` that
the coordinator logs at info level instead of error, to raise when the device
or service cannot be reached
(https://contributors.home-assistant.io/blog/2026/11/13/update-failed-unreachable/).
The translator raises it only when no reply came back: a timeout or aiohttp
transport error on an API call (`SolarEdgeConnectionError`), or a token
refresh that got no response. An HTTP error status, a 429, a TLS failure, or
a body that cannot be parsed means SolarEdge answered, so those stay
`UpdateFailed`, and auth failures stay `ConfigEntryAuthFailed`.

A TLS failure, a certificate that fails verification included, means the
host answered and could not be trusted. It has to stay visible at error
level, not become one info line that the default log level (WARNING) leaves
out. aiohttp raises a `ClientSSLError` for it
(`ClientConnectorCertificateError` for a certificate). The client wraps that
in `SolarEdgeConnectionError`, and core wraps it in
`OAuth2TokenRequestConnectionError` for the token endpoint, so the
translator checks the cause of both for `ClientSSLError` or `ssl.SSLError`.

Core raises `OAuth2TokenRequestConnectionError` both when the token request
got no response and when the response had no usable token or expiry; only
the first has an aiohttp `ClientError` as its cause, so the translator
checks the cause. Messages are unchanged: "Error communicating with the
SolarEdge API" is still true on every path.

Rejected: treating every `OAuth2TokenRequestConnectionError` as unreachable,
which would log a malformed token response at info level as if SolarEdge
were down; and treating a TLS failure as unreachable, which would hide a
certificate that fails verification.

## 2026-11-23: Test harness is `pytest-homeassistant`

`pytest-homeassistant-custom-component` stopped at 0.13.375, which pins core
2026.10.4; its README points to `pytest-homeassistant`, published from
home-assistant/core. Core 2026.11 aliases httpx to httpx2 at import, and the
old plugin fails to load against it ("httpx was already imported"), so the
suite could not run on 2026.11 at all. The suite now uses
`pytest-homeassistant==2026.11.1` with core 2026.11.1. Following the package
README: imports renamed to `pytest_homeassistant`, `-p no:respx` and a
function-scoped asyncio fixture loop set in `pytest.ini`, and the autouse
`enable_custom_integrations` wrapper removed because `hass` enables custom
integrations by default. The new harness does not depend on `pytest-cov`, so
it is pinned in `requirements-dev.txt` to keep the 100 percent coverage gate.
The harness pins its core exactly, so the harness pin, the core pin, and the
static version assert in `test.yml` move together; Dependabot groups the two
packages so one pull request bumps both. Rejected: staying on core 2026.10,
which leaves the suite on an unsupported core; computing the asserted version
from the requirements file, which would make the guard agree with any drift.

## 2026-10-08: Minimum Home Assistant is 2026.10.0, schemas use probatio

Core 2026.10 types flow, service and websocket schemas as probatio, so the
voluptuous schemas failed mypy (developer blog 2026-09-30, "Probatio is our
validation engine"). The integration now imports `probatio` directly, as core
does; runtime behavior is unchanged because core has validated with probatio
since 2026.9. The suite runs on core 2026.10.0 and `hacs.json` follows the
tested core. Setup also stops translating OAuth2 implementation errors itself:
since 2026.10 core raises `ConfigEntryNotReady` when the implementation is
temporarily unavailable and `ConfigEntryAuthFailed` when it is gone (developer
blog 2026-09-07), where the old `except ValueError` turned both into a reauth.
Rejected: aliasing `probatio as vol`, which core's lint config bans.

## 2026-09-29: New domain `solaredge_v2` instead of overriding `solaredge`

Rejected: shipping the custom integration under the core domain `solaredge`.
A custom integration with a core domain replaces the core one entirely, which
would also remove core's web-login module statistics, and the old entries
(V1 key, site ID) cannot be migrated anyway because V2 needs new credentials.
A separate domain lets both run side by side until V1 stops on
November 3, 2026.

## 2026-09-29: Own the V2 client in-tree

Rejected: depending on `aiosolaredge` (V1 only) or waiting for a V2 package.
No V2 client is on PyPI. An in-tree asyncio client that takes the shared
session closes `async-dependency`, `inject-websession`, `strict-typing`, and
`dependency-transparency` together, following the ha_int_elkm1 precedent.

## 2026-09-29: Support both Site Access and Fleet Access

Homeowners can only use Site Access (OAuth); SolarEdge says Fleet Access needs
an installer profile. Installers who already hold an account key would lose
their path if only OAuth were offered, and the API key path costs little
extra code. Rejected: OAuth only.

## 2026-09-29: Ask for the Site ID after OAuth

SolarEdge returns `site_id` on the callback, but Home Assistant's callback view
forwards only `code`, `state`, and `error` to the flow, and `GET /sites`
refuses OAuth tokens. Rejected: registering a custom callback view, which
would duplicate core's state verification. The flow asks for the ID and
proves access with `GET /sites/{id}` before creating the entry.

## 2026-09-29: Poll for the Free tier by default

Default interval 60 minutes and device telemetry off, so a single site fits
in 2,000 credits a month (1,860 used). Rejected: the core integration's
cadence, which polls overview, power flow, and energy details every 15 minutes
(its const.py); at one credit per call those three alone would be 8,640
credits in 30 days and need a paid tier.

## 2026-09-29: Explicit windows, HOUR for device telemetry, YEAR for lifetime

The API rejects more than 12 hours of 15-minute data, and every time-series
endpoint defaults to midnight-to-now, so relying on defaults fails every call
made after noon. Device telemetry uses `HOUR` from midnight to keep "today"
totals correct in one call; the alternative (two calls, one for power at 15
minutes and one for totals) doubles the telemetry cost. Lifetime energy sums
`YEAR` buckets because `TOTAL` has no documented span limit and `YEAR` is the
only resolution documented as unlimited.

## 2026-12-31: Optimizer inventory and faults, still no portal data

Optimizers come from the inventory call and their faults from the open-alerts
call, both already made, so each optimizer is a device with one Fault sensor.
This narrows the 2026-09-29 decision below: V2 still has no optimizer
telemetry, and the portal is still not read, for the reasons given there.
Rejected: a separate option to turn optimizer devices on, because they cost
nothing; and a string or panel measurement derived from alerts, because an
alert is a judgement by SolarEdge and not a reading.

## 2026-09-29: No optimizer data

The V2 Monitoring API exposes no optimizer telemetry. The web portal endpoints
that core's `solaredge_web` and the solaredgeoptimizers integration scrape are
not part of the V1 shutdown, so panel-level data stays with those. Rejected:
scraping the portal here, which would bring back username and password
storage and an unversioned, unstable surface.

## 2026-09-29: Scanner review findings that do not apply

- `oauth-clientresponseerror` in `application_credentials.py`: that code is
  the token implementation that raises `OAuth2TokenRequestReauthError` and
  `OAuth2TokenRequestTransientError`; it catches `ClientResponseError` from
  `raise_for_status()` only to translate it, exactly as the core helper does.
- `update-listener-plus-reload` in `config_flow.py`: the entry registers no
  update listener. Option changes reload through `OptionsFlowWithReload`, so
  `async_update_reload_and_abort` in reauth and reconfigure is the supported
  path.

## 2026-10-09: Core V1 key-leak remediation applied as tests, not code

The core `solaredge` integration logged its V1 site API key on a 503 (key in
the query string, `ClientResponseError` printing the URL, generic coordinator
logging `str(err)`, coordinator named by object repr, no backoff). Checked
each remediation item against this integration:

- Never interpolate an error that carries the URL: V2 credentials are header
  only, and the client builds its own error text from status and problem
  detail, so there is nothing to change.
- Stable coordinator name: already `solaredge_v2 <site id>`.
- Log once per outage: core's coordinator logs only on the success-to-failure
  transition, and 429 responses already carry `retry_after`. Rejected: adding
  a second backoff layer for 5xx, which would hide recovery and save no
  credits that a 503 is known to cost.
- Negative test: added `tests/test_secrets.py`, which fails the site call
  and the token refresh with a 503 and a transport error for both access
  types and asserts no credential reaches a log record, the coordinator's
  `last_exception`, or a request URL. The test was verified against a
  deliberate header leak in the client before the leak was reverted.

The property is now enforced by test rather than by review; see
[security.md](security.md).

## 2026-12-14: Complete Site Access by pasting the redirect address

Users report that SolarEdge Connect redirects with `code` and `site_id` and
no `state`. Core's callback view and my.home-assistant.io both refuse a
redirect without `state`, so the flow could not finish (issue 6). After
choosing the implementation the flow now shows a menu: paste the address
SolarEdge redirected to, or core's external step. The paste step takes only
`code` from the address and hands it to core's `async_step_creation` with the
`redirect_uri` that was put in the authorize URL, so token exchange, entry
data, and error handling are core's.

- Rejected: a paste-only form in place of the external step. Core validates
  input against the current step's schema, so the callback's `state` and
  `code` would be refused if SolarEdge starts echoing `state`.
- Rejected: an unauthenticated view that resumes the one pending flow.
  Anyone who can reach Home Assistant could inject or burn a code.
- Not done: a callback keyed on SolarEdge's `external_id`. It needs an
  instance-specific Redirect URI and the echo is unverified.
- The `site_id` in the pasted address is neither used nor prefilled, so the
  2026-09-29 decision to ask for the Site ID stands.

Not verified against the live service.
