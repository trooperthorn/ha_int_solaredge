"""Tests for polling cadence, error handling, repair issues, and stale devices."""

from __future__ import annotations

from datetime import timedelta
import logging
import ssl
import time
from typing import Any

from aiohttp import ClientConnectionError, ClientConnectorCertificateError
from aiohttp.client_reqrep import ConnectionKey
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    OAuth2TokenRequestConnectionError,
    OAuth2TokenRequestTransientError,
)
from homeassistant.helpers import device_registry as dr, issue_registry as ir
from homeassistant.helpers.update_coordinator import UpdateFailed, UpdateFailedUnreachable
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.solaredge_v2.const import (
    CONF_DEVICE_TELEMETRY,
    CONF_SCAN_INTERVAL_MINUTES,
    DOMAIN,
    ISSUE_CREDIT_LIMIT,
    ISSUE_SCOPE_MISSING,
    LOGGER,
    OAUTH2_TOKEN,
)

from .conftest import SITE, MockApi, load

POWER = "sensor.example_home_current_power"


def _calls(aioclient_mock: AiohttpClientMocker, suffix: str) -> int:
    return sum(1 for c in aioclient_mock.mock_calls if str(c[1]).split("?")[0] == f"{SITE}{suffix}")


def _records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """Records the coordinator logged at info level or above."""
    return [r for r in caplog.records if r.name == LOGGER.name and r.levelno >= logging.INFO]


def _certificate_error() -> ClientConnectorCertificateError:
    """The error aiohttp raises when the server certificate fails verification."""
    key = ConnectionKey("monitoringapi.solaredge.com", 443, True, True, None, None, None)
    return ClientConnectorCertificateError(
        key, ssl.SSLCertVerificationError(1, "certificate verify failed: unable to get local issuer certificate")
    )


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _tick(hass: HomeAssistant, freezer: FrozenDateTimeFactory, minutes: int) -> None:
    freezer.tick(timedelta(minutes=minutes))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_credit_budget_cadence(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_api: MockApi,
    aioclient_mock: AiohttpClientMocker,
    api_key_entry: MockConfigEntry,
) -> None:
    """Fast data every interval, slow data every six hours, inventory every twelve."""
    await _setup(hass, api_key_entry)
    assert _calls(aioclient_mock, "") == 2
    assert _calls(aioclient_mock, "/devices") == 1
    assert _calls(aioclient_mock, "/overview") == 1
    for _ in range(5):
        await _tick(hass, freezer, 60)
    assert _calls(aioclient_mock, "/overview") == 6
    assert _calls(aioclient_mock, "/alerts") == 1
    await _tick(hass, freezer, 60)
    assert _calls(aioclient_mock, "/alerts") == 2
    assert _calls(aioclient_mock, "/energy") == 2
    assert _calls(aioclient_mock, "/devices") == 1
    for _ in range(6):
        await _tick(hass, freezer, 60)
    assert _calls(aioclient_mock, "/devices") == 2


async def test_telemetry_off_skips_device_calls(
    hass: HomeAssistant, mock_api: MockApi, aioclient_mock: AiohttpClientMocker, api_key_entry: MockConfigEntry
) -> None:
    """With telemetry off, only site endpoints are called and no device sensors exist."""
    hass.config_entries.async_update_entry(
        api_key_entry, options={CONF_DEVICE_TELEMETRY: False, CONF_SCAN_INTERVAL_MINUTES: 30}
    )
    await _setup(hass, api_key_entry)
    assert _calls(aioclient_mock, "/inverters/telemetry") == 0
    assert hass.states.get("sensor.inverter_1_ac_power") is None
    assert api_key_entry.runtime_data.update_interval == timedelta(minutes=30)


async def test_credit_limit_raises_issue(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_api: MockApi,
    aioclient_mock: AiohttpClientMocker,
    api_key_entry: MockConfigEntry,
) -> None:
    """Exhausted credits raise a repair issue and hold the next attempt for six hours.

    The polling interval is 60 minutes, so an attempt before the six hours are up
    would spend credits the quota no longer has. The issue clears on the next success.
    """
    await _setup(hass, api_key_entry)
    issue_id = f"{ISSUE_CREDIT_LIMIT}_{api_key_entry.entry_id}"
    mock_api(headers={"x-ratelimit-remaining-minute": "3"}, overview=429)
    await _tick(hass, freezer, 60)
    assert hass.states.get(POWER).state == STATE_UNAVAILABLE
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None

    mock_api()
    await _tick(hass, freezer, 6 * 60 - 1)
    assert _calls(aioclient_mock, "/overview") == 0
    assert hass.states.get(POWER).state == STATE_UNAVAILABLE
    await _tick(hass, freezer, 2)
    assert _calls(aioclient_mock, "/overview") == 1
    assert hass.states.get(POWER).state == "4310.7"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_rate_limit_waits_for_retry_after(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_api: MockApi,
    aioclient_mock: AiohttpClientMocker,
    api_key_entry: MockConfigEntry,
) -> None:
    """A per-minute 429 retries when SolarEdge's Retry-After says, not at the next interval.

    Retrying earlier would hit the same per-minute limit, and waiting for the
    60-minute interval would leave the entities unavailable for an hour.
    """
    await _setup(hass, api_key_entry)
    mock_api(headers={"x-ratelimit-remaining-minute": "0", "retry-after": "300"}, overview=429)
    await _tick(hass, freezer, 60)
    assert hass.states.get(POWER).state == STATE_UNAVAILABLE

    mock_api()
    await _tick(hass, freezer, 4)
    assert _calls(aioclient_mock, "/overview") == 0
    await _tick(hass, freezer, 2)
    assert _calls(aioclient_mock, "/overview") == 1
    assert hass.states.get(POWER).state == "4310.7"


async def test_rate_limit_and_transport_errors(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_api: MockApi,
    api_key_entry: MockConfigEntry,
) -> None:
    """Per-minute limits and server errors make entities unavailable until recovery."""
    await _setup(hass, api_key_entry)
    mock_api(headers={"x-ratelimit-remaining-minute": "0", "retry-after": "60"}, overview=429)
    await _tick(hass, freezer, 60)
    assert hass.states.get(POWER).state == STATE_UNAVAILABLE
    mock_api(headers={"x-ratelimit-remaining-minute": "0"}, overview=429)
    await _tick(hass, freezer, 60)
    mock_api(power=500)
    await _tick(hass, freezer, 60)
    assert hass.states.get(POWER).state == STATE_UNAVAILABLE
    mock_api()
    await _tick(hass, freezer, 60)
    assert hass.states.get(POWER).state == "4310.7"


@pytest.mark.parametrize(
    ("override", "unreachable"),
    [
        pytest.param(ClientConnectionError("Cannot connect"), True, id="connection"),
        pytest.param(TimeoutError(), True, id="timeout"),
        pytest.param(_certificate_error(), False, id="certificate"),
        pytest.param(503, False, id="server_error"),
        pytest.param(403, False, id="forbidden"),
        pytest.param(429, False, id="rate_limited"),
    ],
)
async def test_unreachable_only_when_the_api_gave_no_answer(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    mock_api: MockApi,
    api_key_entry: MockConfigEntry,
    override: int | Exception,
    unreachable: bool,
) -> None:
    """A timeout or transport error logs at info level; an HTTP error status or a TLS failure is an answer."""
    await _setup(hass, api_key_entry)
    caplog.set_level(logging.INFO)
    caplog.clear()
    mock_api(overview=override)
    await _tick(hass, freezer, 60)

    err = api_key_entry.runtime_data.last_exception
    assert isinstance(err, UpdateFailed)
    assert isinstance(err, UpdateFailedUnreachable) is unreachable
    [record] = _records(caplog)
    assert record.levelno == (logging.INFO if unreachable else logging.ERROR)


@pytest.mark.parametrize(
    ("response", "core_error", "unreachable"),
    [
        pytest.param(
            {"exc": ClientConnectionError("Cannot connect")},
            OAuth2TokenRequestConnectionError,
            True,
            id="no_response",
        ),
        pytest.param(
            {"exc": _certificate_error()},
            OAuth2TokenRequestConnectionError,
            False,
            id="certificate",
        ),
        pytest.param(
            {"json": {"token_type": "Bearer", "expires_in": 7200}},
            OAuth2TokenRequestConnectionError,
            False,
            id="no_access_token",
        ),
        pytest.param(
            {"json": {"access_token": "new", "token_type": "Bearer", "expires_in": "soon"}},
            OAuth2TokenRequestConnectionError,
            False,
            id="bad_expiry",
        ),
        pytest.param(
            {"status": 503, "json": {"error": "temporarily_unavailable"}},
            OAuth2TokenRequestTransientError,
            False,
            id="server_error",
        ),
    ],
)
async def test_unreachable_only_when_the_token_endpoint_gave_no_answer(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    mock_api: MockApi,
    aioclient_mock: AiohttpClientMocker,
    oauth_entry: MockConfigEntry,
    response: dict[str, Any],
    core_error: type[Exception],
    unreachable: bool,
) -> None:
    """Core raises one connection error for no response, a TLS failure, and a response without a usable token."""
    await _setup(hass, oauth_entry)
    hass.config_entries.async_update_entry(
        oauth_entry, data={**oauth_entry.data, "token": {**oauth_entry.data["token"], "expires_at": time.time() - 10}}
    )
    aioclient_mock.post(OAUTH2_TOKEN, **response)
    caplog.set_level(logging.INFO)
    caplog.clear()
    await _tick(hass, freezer, 60)

    err = oauth_entry.runtime_data.last_exception
    assert isinstance(err, UpdateFailed)
    assert type(err.__cause__) is core_error
    assert isinstance(err, UpdateFailedUnreachable) is unreachable
    [record] = _records(caplog)
    assert record.levelno == (logging.INFO if unreachable else logging.ERROR)


async def test_auth_failure_during_update_starts_reauth(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, mock_api: MockApi, api_key_entry: MockConfigEntry
) -> None:
    """A 401 after setup starts a reauth flow."""
    await _setup(hass, api_key_entry)
    mock_api(overview=401)
    await _tick(hass, freezer, 60)
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == [SOURCE_REAUTH]


async def test_missing_scope_raises_issue(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_api: MockApi,
    aioclient_mock: AiohttpClientMocker,
    api_key_entry: MockConfigEntry,
) -> None:
    """A 403 on telemetry stops device calls and raises a scope issue; site data continues."""
    mock_api(inverters=403)
    await _setup(hass, api_key_entry)
    assert api_key_entry.state is ConfigEntryState.LOADED
    issue_id = f"{ISSUE_SCOPE_MISSING}_{api_key_entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    await _tick(hass, freezer, 60)
    assert _calls(aioclient_mock, "/inverters/telemetry") == 1
    assert hass.states.get(POWER).state == "4310.7"


async def test_scope_issue_clears(
    hass: HomeAssistant, mock_api: MockApi, api_key_entry: MockConfigEntry
) -> None:
    """A successful telemetry read deletes a stale scope issue."""
    issue_id = f"{ISSUE_SCOPE_MISSING}_{api_key_entry.entry_id}"
    ir.async_create_issue(hass, DOMAIN, issue_id, is_fixable=False, severity=ir.IssueSeverity.WARNING, translation_key=ISSUE_SCOPE_MISSING)
    await _setup(hass, api_key_entry)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_dynamic_and_stale_devices(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_api: MockApi,
    api_key_entry: MockConfigEntry,
) -> None:
    """A new inverter gains entities; a removed battery leaves the registry."""
    await _setup(hass, api_key_entry)
    devices = load("devices.json")
    devices = [d for d in devices if d["type"] != "BATTERY"] + [
        {**devices[0], "serialNumber": "7E9999B9-99", "name": "Inverter 2"}
    ]
    mock_api(devices=devices)
    await _tick(hass, freezer, 12 * 60)
    registry = dr.async_get(hass)
    assert registry.async_get_device_by_identifier((DOMAIN, "BATT-001"), api_key_entry.entry_id) is None
    assert registry.async_get_device_by_identifier((DOMAIN, "7E9999B9-99"), api_key_entry.entry_id) is not None
    assert hass.states.get("sensor.inverter_2_ac_power") is not None


async def test_site_without_installation_date(
    hass: HomeAssistant, mock_api: MockApi, api_key_entry: MockConfigEntry
) -> None:
    """Without an installation date the lifetime call is skipped."""
    site = load("site.json")
    del site["installationDate"]
    mock_api(site=site)
    await _setup(hass, api_key_entry)
    assert hass.states.get("sensor.example_home_lifetime_production").state == "unknown"


async def test_installation_date_without_offset_uses_site_zone(
    hass: HomeAssistant, mock_api: MockApi, aioclient_mock: AiohttpClientMocker, api_key_entry: MockConfigEntry
) -> None:
    """An installation date without an offset is read in the site's zone."""
    site = load("site.json")
    site["installationDate"] = "2021-04-01T00:00:00"
    mock_api(site=site)
    await _setup(hass, api_key_entry)
    call = next(c for c in aioclient_mock.mock_calls if str(c[1]).split("?")[0] == f"{SITE}/energy")
    assert call[1].query["from"] == "2021-04-01T05:00:00Z"


async def test_inverter_only_site(
    hass: HomeAssistant, mock_api: MockApi, aioclient_mock: AiohttpClientMocker, api_key_entry: MockConfigEntry
) -> None:
    """Meter and storage telemetry are not requested when the site has neither."""
    mock_api(devices=[load("devices.json")[0]])
    await _setup(hass, api_key_entry)
    assert _calls(aioclient_mock, "/inverters/telemetry") == 1
    assert _calls(aioclient_mock, "/meters/telemetry") == 0
    assert _calls(aioclient_mock, "/storage/telemetry") == 0


async def test_unrelated_errors_propagate(
    hass: HomeAssistant, mock_api: MockApi, api_key_entry: MockConfigEntry
) -> None:
    """The error translator leaves exceptions it does not own alone."""
    await _setup(hass, api_key_entry)
    with pytest.raises(KeyError):
        async with api_key_entry.runtime_data._translate_errors():
            raise KeyError("x")


async def test_battery_only_site(
    hass: HomeAssistant, mock_api: MockApi, aioclient_mock: AiohttpClientMocker, api_key_entry: MockConfigEntry
) -> None:
    """A site whose inventory lists only a battery reads only storage telemetry."""
    mock_api(devices=[load("devices.json")[2]])
    await _setup(hass, api_key_entry)
    assert _calls(aioclient_mock, "/inverters/telemetry") == 0
    assert _calls(aioclient_mock, "/storage/telemetry") == 1


async def test_windows_are_utc_instants_of_site_time(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_api: MockApi,
    aioclient_mock: AiohttpClientMocker,
    api_key_entry: MockConfigEntry,
) -> None:
    """Windows are sent as UTC instants of site wall-clock bounds and stay inside the API span limits."""
    freezer.move_to("2026-09-29T18:05:00+00:00")
    await _setup(hass, api_key_entry)

    def query(suffix: str) -> dict[str, str]:
        call = next(c for c in aioclient_mock.mock_calls if str(c[1]).split("?")[0] == f"{SITE}{suffix}")
        return dict(call[1].query)

    assert query("/power")["from"] == "2026-09-29T17:05:00Z"
    assert query("/power")["to"] == "2026-09-29T18:05:00Z"
    # docs/protocol.md lists meter and storage telemetry as the same request as
    # inverter telemetry: HOUR from midnight site time (05:00Z in Chicago) to now.
    for kind in ("inverters", "meters", "storage"):
        assert query(f"/{kind}/telemetry") == {
            "resolution": "HOUR",
            "from": "2026-09-29T05:00:00Z",
            "to": "2026-09-29T18:05:00Z",
        }
    assert query("/energy")["from"] == "2021-04-01T05:00:00Z"
