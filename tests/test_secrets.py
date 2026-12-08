"""Tests that no credential reaches a log line, an error message, or a request URL.

The core ``solaredge`` integration (V1 API) wrote its site API key to the Home
Assistant log on 2026-10-09: the key travels in the query string, aiohttp's
``ClientResponseError`` prints the full URL, and the generic coordinator logs
``str(err)``. These tests pin the properties that keep this integration clear
of that path for both access types, under the failures the coordinator maps.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from functools import partial
import logging
import time
from typing import Any

from aiohttp import ClientConnectionError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import CONF_API_KEY, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker, AiohttpClientMockResponse

from custom_components.solaredge_v2.api import (
    ApiKeyAuth,
    DeviceType,
    SolarEdgeClient,
    SolarEdgeResponseError,
)
from custom_components.solaredge_v2.const import (
    AUTH_TYPE_API_KEY,
    AUTH_TYPE_OAUTH,
    CONF_AUTH_TYPE,
    CONF_SITE_ID,
    DOMAIN,
    OAUTH2_TOKEN,
)

from .conftest import CLIENT_SECRET, SITE_ID, MockApi

POWER = "sensor.example_home_current_power"
COORDINATOR_LOGGER = "custom_components.solaredge_v2"

# Sentinels that cannot occur in any log line by accident.
API_KEY = "fleet-key-3f9c1a7e5b2d"
ACCESS_TOKEN = "site-access-token-8e4d2c6a1f"
REFRESH_TOKEN = "site-refresh-token-5a7b9c3d1e"
OAUTH_SECRETS = (ACCESS_TOKEN, REFRESH_TOKEN, CLIENT_SECRET)


def _api_key_entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Example Home",
        unique_id=str(SITE_ID),
        data={CONF_AUTH_TYPE: AUTH_TYPE_API_KEY, CONF_API_KEY: API_KEY, CONF_SITE_ID: SITE_ID},
    )
    entry.add_to_hass(hass)
    return entry


def _oauth_entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Example Home",
        unique_id=str(SITE_ID),
        data={
            CONF_AUTH_TYPE: AUTH_TYPE_OAUTH,
            CONF_SITE_ID: SITE_ID,
            "auth_implementation": DOMAIN,
            "token": {
                "access_token": ACCESS_TOKEN,
                "refresh_token": REFRESH_TOKEN,
                "token_type": "Bearer",
                "expires_in": 86400,
                "expires_at": time.time() + 86400,
            },
        },
    )
    entry.add_to_hass(hass)
    return entry


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _tick(hass: HomeAssistant, freezer: FrozenDateTimeFactory, minutes: int = 60) -> None:
    freezer.tick(timedelta(minutes=minutes))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


def _assert_absent(secrets: tuple[str, ...], *texts: str) -> None:
    for text in texts:
        for secret in secrets:
            assert secret not in text


def _coordinator_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """Records the integration logged at info level or above."""
    return [
        r
        for r in caplog.records
        if r.levelno >= logging.INFO and r.name.startswith(COORDINATOR_LOGGER)
    ]


def _fail_overview(mock_api: MockApi, kind: str) -> None:
    """Make the overview call fail with the 503 the core integration logged, or at the transport."""
    if kind == "503":
        mock_api(overview=503)
    else:
        mock_api(overview=ClientConnectionError("Cannot connect"))


# An HTTP status is an answer and logs an error; no answer at all logs at info level.
OUTAGES = pytest.mark.parametrize(
    ("kind", "level"), [("503", logging.ERROR), ("connection", logging.INFO)]
)


@OUTAGES
async def test_api_key_never_logged(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    mock_api: MockApi,
    aioclient_mock: AiohttpClientMocker,
    kind: str,
    level: int,
) -> None:
    """A Fleet Access key stays out of every log line, error string, and URL on failure."""
    caplog.set_level(logging.DEBUG)
    entry = _api_key_entry(hass)
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    assert coordinator.name == f"{DOMAIN} {SITE_ID}"

    _fail_overview(mock_api, kind)
    await _tick(hass, freezer)
    await _tick(hass, freezer)
    assert hass.states.get(POWER).state == STATE_UNAVAILABLE
    assert coordinator.last_exception is not None

    _assert_absent((API_KEY,), caplog.text, str(coordinator.last_exception))
    for _method, url, _data, headers in aioclient_mock.mock_calls:
        assert API_KEY not in str(url)
        assert headers["X-API-Key"] == API_KEY

    [record] = _coordinator_records(caplog)
    assert record.levelno == level
    assert f"{DOMAIN} {SITE_ID}" in record.getMessage()


@OUTAGES
async def test_oauth_token_never_logged(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    mock_api: MockApi,
    aioclient_mock: AiohttpClientMocker,
    credentials: None,
    kind: str,
    level: int,
) -> None:
    """A Site Access token stays out of every log line, error string, and URL on failure."""
    caplog.set_level(logging.DEBUG)
    entry = _oauth_entry(hass)
    await _setup(hass, entry)
    coordinator = entry.runtime_data

    _fail_overview(mock_api, kind)
    await _tick(hass, freezer)
    await _tick(hass, freezer)
    assert hass.states.get(POWER).state == STATE_UNAVAILABLE
    assert coordinator.last_exception is not None

    _assert_absent(OAUTH_SECRETS, caplog.text, str(coordinator.last_exception))
    for _method, url, _data, headers in aioclient_mock.mock_calls:
        _assert_absent(OAUTH_SECRETS, str(url))
        assert headers["Authorization"] == f"Bearer {ACCESS_TOKEN}"
    [record] = _coordinator_records(caplog)
    assert record.levelno == level


@OUTAGES
async def test_oauth_refresh_failure_never_logged(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    mock_api: MockApi,
    aioclient_mock: AiohttpClientMocker,
    credentials: None,
    kind: str,
    level: int,
) -> None:
    """A failed token refresh logs neither the refresh token nor the client secret.

    The refresh request carries both in its JSON body; the error that comes back
    is an aiohttp ``ClientResponseError`` whose string names only the token URL.
    """
    caplog.set_level(logging.DEBUG)
    entry = _oauth_entry(hass)
    await _setup(hass, entry)
    coordinator = entry.runtime_data

    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "token": {**entry.data["token"], "expires_at": time.time() - 10}}
    )
    if kind == "503":
        aioclient_mock.post(OAUTH2_TOKEN, status=503, json={"error": "temporarily_unavailable"})
    else:
        aioclient_mock.post(OAUTH2_TOKEN, exc=ClientConnectionError("Cannot connect"))
    await _tick(hass, freezer)
    await _tick(hass, freezer)
    assert hass.states.get(POWER).state == STATE_UNAVAILABLE
    assert coordinator.last_exception is not None

    refresh = [c for c in aioclient_mock.mock_calls if c[0] == "POST"]
    assert refresh
    # The harness's ClientResponseError names a placeholder URL rather than the
    # request's, so the log and last_exception checks below cannot see a secret
    # placed in the token URL. The request URL itself has to be checked: it must be
    # the bare token URL, with both secrets in the JSON body.
    for _method, url, data, _headers in refresh:
        assert str(url) == OAUTH2_TOKEN
        assert (data["refresh_token"], data["client_secret"]) == (REFRESH_TOKEN, CLIENT_SECRET)
    for _method, url, _data, _headers in aioclient_mock.mock_calls:
        _assert_absent(OAUTH_SECRETS, str(url))
    _assert_absent(OAUTH_SECRETS, caplog.text, str(coordinator.last_exception))
    [record] = _coordinator_records(caplog)
    assert record.levelno == level


# Every route the API client calls, by its name in the mock_api fixture.
ROUTES = ("sites", "site", "overview", "power", "energy", "alerts", "devices", "inverters", "meters", "storage")


@pytest.mark.parametrize(
    ("status", "headers"),
    [
        pytest.param(None, None, id="ok"),
        pytest.param(401, None, id="unauthorized"),
        pytest.param(403, None, id="forbidden"),
        pytest.param(429, {"x-ratelimit-remaining-minute": "0", "retry-after": "30"}, id="rate_limited"),
        pytest.param(429, {"x-ratelimit-remaining-minute": "3"}, id="credit_limit"),
        pytest.param(503, None, id="server_error"),
    ],
)
async def test_api_client_never_calls_raise_for_status(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    mock_api: MockApi,
    status: int | None,
    headers: dict[str, str] | None,
) -> None:
    """The API client builds its error text from the HTTP status and problem detail alone.

    aiohttp's ClientResponseError prints the request URL, which is how the core V1
    integration leaked its key. Every client method is checked, on success and on
    each error status, for a direct raise_for_status() call and for asking aiohttp
    to make one. The token request in application_credentials.py does call it and
    is covered by the refresh test above.
    """
    checked: list[object] = []
    monkeypatch.setattr(AiohttpClientMockResponse, "raise_for_status", lambda self: checked.append(self))
    session = async_get_clientsession(hass)
    request = session._request
    sent: list[dict[str, Any]] = []

    async def _recording_request(*args: Any, **kwargs: Any) -> Any:
        sent.append(kwargs)
        return await request(*args, **kwargs)

    # The harness binds its mock the same way, because ClientSession warns on setattr.
    object.__setattr__(session, "_request", _recording_request)
    if status is not None:
        mock_api(headers=headers, **dict.fromkeys(ROUTES, status))
    client = SolarEdgeClient(session, ApiKeyAuth(API_KEY))
    start, end = datetime(2026, 9, 29, tzinfo=UTC), datetime(2026, 9, 29, 12, tzinfo=UTC)
    calls: list[Callable[[], Awaitable[object]]] = [
        client.async_get_sites,
        partial(client.async_get_site, SITE_ID),
        partial(client.async_get_overview, SITE_ID),
        partial(client.async_get_power, SITE_ID, start, end),
        partial(client.async_get_lifetime_energy, SITE_ID, start, end),
        partial(client.async_get_devices, SITE_ID, list(DeviceType)),
        partial(client.async_get_open_alerts, SITE_ID),
        partial(client.async_get_inverter_telemetry, SITE_ID, start, end),
        partial(client.async_get_meter_telemetry, SITE_ID, start, end),
        partial(client.async_get_storage_telemetry, SITE_ID, start, end),
    ]

    for call in calls:
        if status is None:
            await call()
            continue
        with pytest.raises(SolarEdgeResponseError) as info:
            await call()
        assert str(info.value) == f"HTTP {status}: mocked"

    assert len(sent) == len(ROUTES)
    assert not any(kwargs.get("raise_for_status") for kwargs in sent)
    assert checked == []
