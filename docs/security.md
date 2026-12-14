# Security

## Trust boundaries

| Boundary | What crosses it | Control | Enforced or not |
| --- | --- | --- | --- |
| Home Assistant to `monitoringapi.solaredge.com` | API key or bearer token, site ID | HTTPS through Home Assistant's shared aiohttp session with certificate verification; credentials only in headers | Enforced by the client: no code path puts a credential in a URL, and tests assert that neither credential appears in any request URL, log line, or error message (see Logs below) |
| Browser to `connect.solaredge.com` | The user's mySolarEdge sign-in | SolarEdge's consent screen; Home Assistant never sees the password | Enforced by SolarEdge |
| OAuth callback to Home Assistant (automatic return) | Authorization code and signed `state` | Home Assistant verifies the JWT `state` before accepting a code | Enforced by core |
| Redirect address pasted into the flow | Authorization code | Only a signed-in Home Assistant user who holds the flow can submit it; nothing binds the code to the flow cryptographically, so a user can be talked into pasting someone else's address. The `site_id` in the address is ignored: a new entry asks for the Site ID and reauthentication uses the stored one, both checked with `GET /sites/{id}`. No unauthenticated endpoint is added. | Enforced by the flow, tested |
| Config entry storage | API key, access and refresh tokens, client secret (in application credentials) | `.storage` files readable by anything running as the Home Assistant user | Not protected against other code in the same process or on the same host |

## Credential scope

- A Fleet Access key carries every scope for every site associated with the
  account; SolarEdge applies no scope filter to API keys (documented). Treat
  it as account-wide read access.
- A Site Access token is limited to the approved site and the scopes chosen
  on the consent screen. Requesting only `SITE_DATA` narrows it further at the
  cost of device telemetry.
- Neither credential can change anything: the Basic Monitoring API is read
  only.

## Logs

On 2026-10-09 the core `solaredge` integration (V1 API) wrote its site API key
to the Home Assistant log: V1 carries the key in the query string, aiohttp's
`ClientResponseError` prints the full request URL, and the generic coordinator
logs `str(err)` when an update fails. This integration stays clear of that
path by construction. `tests/test_secrets.py` pins each property below,
except where an item names `tests/test_coordinator.py`:

- Credentials travel only in headers (`X-API-Key` or `Authorization`), so a
  URL in any error text carries no secret.
- The Monitoring API client (`api/client.py`) never calls
  `raise_for_status()`, neither directly nor by asking aiohttp to, on success
  or on any error status. It builds its own error text from the HTTP status
  and the problem detail the API returns, so header values are never part of
  an exception string. The token request in `application_credentials.py` is
  the one place that does call it, as core's OAuth2 helper does, because core
  maps the resulting aiohttp error to a retry or a reauth; the last item
  covers what that error can carry.
- The coordinator is named `solaredge_v2 <site id>`, so a failure log line
  identifies the site instead of printing an object address.
- The coordinator logs one line when an outage starts and nothing further
  until the next success (core behavior): at info level when SolarEdge gave
  no answer, at error level when it answered with an error. A TLS failure,
  including a certificate that fails verification on the API or the token
  endpoint, counts as an answer and logs at error level, so it is not hidden
  below the default WARNING level (`tests/test_coordinator.py` pins both
  paths). A 429 carries SolarEdge's `Retry-After` into the next attempt and a
  spent monthly quota waits six hours, with no attempt before either wait is
  over (`tests/test_coordinator.py` pins both waits).
- A failed token refresh raises an aiohttp error whose text names only the
  token URL; the refresh token and client secret stay in the JSON body. The
  test checks the refresh request itself, because the aiohttp error the test
  harness raises names a placeholder URL instead of the one requested.

The tests set the capture level to DEBUG, fail the site call with a 503 and
with a transport error, fail the token refresh the same two ways, and assert
that the API key, access token, refresh token, and client secret appear in no
captured record, in no `last_exception`, and in no request URL, that the
refresh request goes to the bare token URL with both secrets in its body, and
that the integration logged exactly one line at info level or above: error
for the 503, info for the transport error. They were
checked against a deliberate leak (interpolating the request headers into the
client's error text), which they catch.

## Diagnostics

Diagnostics redact `api_key`, `token`, `access_token`, and `refresh_token`.
They keep the site ID, site name, device serial numbers, and alert details,
which identify the installation; review a diagnostics file before sharing it
publicly.

## Revocation

Rotating or deleting the application in the SolarEdge developer console
invalidates its credentials. A single Site Access token can be revoked with
`POST /v2/oauth2/revoke-token`. The integration does not call revocation on
removal; that is listed in [backlog.md](backlog.md).
