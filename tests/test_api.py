"""Tests for the in-tree V2 client."""

from __future__ import annotations

from datetime import UTC, datetime

from aiohttp import ClientError
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import pytest
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.solaredge_v2.api import (
    BASE_URL,
    ApiKeyAuth,
    DeviceType,
    Series,
    SiteOverview,
    SolarEdgeAuthenticationError,
    SolarEdgeClient,
    SolarEdgeConnectionError,
    SolarEdgeCreditLimitError,
    SolarEdgeForbiddenError,
    SolarEdgeRateLimitError,
    SolarEdgeResponseError,
)
from custom_components.solaredge_v2.api.models import (
    Alert,
    parse_datetime,
    parse_telemetry,
    to_watt_hours,
    to_watts,
)

from .conftest import SITE, SITE_ID, MockApi

START = datetime(2026, 9, 29, tzinfo=UTC)
END = datetime(2026, 9, 29, 13, 5, tzinfo=UTC)


def _client(hass: HomeAssistant) -> SolarEdgeClient:
    return SolarEdgeClient(async_get_clientsession(hass), ApiKeyAuth("test-key"))


def _query(aioclient_mock: AiohttpClientMocker, url: str) -> dict[str, str]:
    """Return the query of the only request whose URL, without its query string, is url."""
    [call] = [c for c in aioclient_mock.mock_calls if str(c[1]).split("?")[0] == url]
    return dict(call[1].query)


async def test_reads_every_endpoint(
    hass: HomeAssistant, mock_api: MockApi, aioclient_mock: AiohttpClientMocker
) -> None:
    """Each call parses its fixture, sends the documented query, and sends the key only as a header."""
    client = _client(hass)
    sites = await client.async_get_sites()
    assert [s.site_id for s in sites] == [SITE_ID, 7654321]

    site = await client.async_get_site(SITE_ID)
    assert site.name == "Example Home"
    assert site.peak_power_kw == 7.6
    assert site.timezone == "America/Chicago"

    overview = await client.async_get_overview(SITE_ID)
    assert overview.production == pytest.approx(18010)
    assert overview.consumption_from_grid == 420

    power = await client.async_get_power(SITE_ID, START, END)
    assert power.latest_watts == pytest.approx(4310.7)

    lifetime = await client.async_get_lifetime_energy(SITE_ID, datetime(2021, 4, 1, tzinfo=UTC), END)
    assert lifetime == pytest.approx(41_500_000)

    devices = await client.async_get_devices(
        SITE_ID,
        [DeviceType.INVERTER, DeviceType.METER, DeviceType.BATTERY, DeviceType.OPTIMIZER],
    )
    assert {d.type for d in devices} == {"INVERTER", "METER", "BATTERY", "OPTIMIZER"}

    alerts = await client.async_get_open_alerts(SITE_ID)
    assert alerts[0].component_serial == "7E1234B5-67"
    assert alerts[0].component_name == "Inverter 1"
    assert alerts[0].first_trigger == datetime(2026, 9, 28, 23, 7, 18, tzinfo=UTC)

    inverters = await client.async_get_inverter_telemetry(SITE_ID, START, END)
    assert inverters["7E1234B5-67"]["power"].latest_watts == pytest.approx(4310)
    meters = await client.async_get_meter_telemetry(SITE_ID, START, END)
    assert meters["M-PROD-001"]["productionEnergy"].total_watt_hours == pytest.approx(3120.5)
    storage = await client.async_get_storage_telemetry(SITE_ID, START, END)
    assert storage["BATT-001"]["remainingEnergy"].latest_watt_hours == pytest.approx(6500)

    for _method, url, _data, headers in aioclient_mock.mock_calls:
        assert headers["X-API-Key"] == "test-key"
        assert "test-key" not in str(url)
    device_call = next(c for c in aioclient_mock.mock_calls if str(c[1]).startswith(f"{SITE}/devices"))
    assert device_call[1].query.getall("types") == [
        "INVERTER",
        "METER",
        "BATTERY",
        "OPTIMIZER",
    ]

    # docs/protocol.md marks each of these parameter sets as tested. Comparing the
    # whole query catches a parameter that is dropped, renamed, or added.
    window = {"from": "2026-09-29T00:00:00Z", "to": "2026-09-29T13:05:00Z"}
    # Two sites is a short page, so the loop stops after one request.
    assert _query(aioclient_mock, f"{BASE_URL}/sites") == {"page": "1", "sites-in-page": "1000"}
    assert _query(aioclient_mock, SITE) == {}
    assert _query(aioclient_mock, f"{SITE}/overview") == {}
    assert _query(aioclient_mock, f"{SITE}/power") == {"resolution": "QUARTER_HOUR", "unit": "W", **window}
    assert _query(aioclient_mock, f"{SITE}/energy") == {
        "resolution": "YEAR",
        "unit": "WH",
        "from": "2021-04-01T00:00:00Z",
        "to": window["to"],
    }
    assert _query(aioclient_mock, f"{SITE}/alerts") == {"only-open": "true", "alerts-in-page": "100"}
    for kind in ("inverters", "meters", "storage"):
        assert _query(aioclient_mock, f"{SITE}/{kind}/telemetry") == {"resolution": "HOUR", **window}


async def test_site_list_pages(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, monkeypatch: pytest.MonkeyPatch) -> None:
    """A full page asks for the next one."""
    monkeypatch.setattr("custom_components.solaredge_v2.api.client.SITES_PAGE_SIZE", 1)
    aioclient_mock.get(
        f"{BASE_URL}/sites?page=1",
        json={"sites": {"count": 2, "site": [{"siteId": 1, "name": "A"}]}},
    )
    aioclient_mock.get(
        f"{BASE_URL}/sites?page=2",
        json={"sites": {"count": 2, "site": [{"siteId": 2}]}},
    )
    aioclient_mock.get(f"{BASE_URL}/sites?page=3", json={"sites": {"count": 2, "site": []}})
    sites = await _client(hass).async_get_sites()
    assert [(s.site_id, s.name) for s in sites] == [(1, "A"), (2, "2")]


async def test_site_list_unexpected_shape(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """A body without the sites block is an empty list."""
    aioclient_mock.get(f"{BASE_URL}/sites", json={"unexpected": True})
    assert await _client(hass).async_get_sites() == []


@pytest.mark.parametrize(
    ("status", "headers", "exc"),
    [
        (401, {}, SolarEdgeAuthenticationError),
        (403, {}, SolarEdgeForbiddenError),
        (429, {"x-ratelimit-remaining-minute": "0", "retry-after": "30"}, SolarEdgeRateLimitError),
        (429, {"x-ratelimit-remaining-minute": "7"}, SolarEdgeCreditLimitError),
        (429, {}, SolarEdgeRateLimitError),
        (500, {}, SolarEdgeResponseError),
    ],
)
async def test_error_mapping(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    status: int,
    headers: dict[str, str],
    exc: type[Exception],
) -> None:
    """Status codes and rate-limit headers map to distinct exceptions."""
    aioclient_mock.get(SITE, status=status, headers=headers, json={"detail": "nope"})
    with pytest.raises(exc) as info:
        await _client(hass).async_get_site(SITE_ID)
    assert isinstance(info.value, SolarEdgeResponseError)
    assert info.value.detail == "nope"
    if isinstance(info.value, SolarEdgeRateLimitError):
        assert info.value.retry_after == (30 if "retry-after" in headers else None)


async def test_error_without_json_body(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """A non-JSON error body falls back to the reason phrase."""
    aioclient_mock.get(SITE, status=502, text="<html>bad gateway</html>")
    with pytest.raises(SolarEdgeResponseError) as info:
        await _client(hass).async_get_site(SITE_ID)
    assert info.value.status == 502


@pytest.mark.parametrize("exc", [TimeoutError, ClientError])
async def test_transport_errors(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, exc: type[Exception]) -> None:
    """Timeouts and aiohttp errors become connection errors."""
    aioclient_mock.get(SITE, exc=exc)
    with pytest.raises(SolarEdgeConnectionError):
        await _client(hass).async_get_site(SITE_ID)


async def test_invalid_json(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """A 200 with a body that is not JSON is a response error."""
    aioclient_mock.get(SITE, text="not json")
    with pytest.raises(SolarEdgeResponseError):
        await _client(hass).async_get_site(SITE_ID)


async def test_site_without_id(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Metadata must carry siteId."""
    aioclient_mock.get(SITE, json={"name": "x"})
    with pytest.raises(SolarEdgeResponseError):
        await _client(hass).async_get_site(SITE_ID)


async def test_unexpected_shapes_are_empty(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Lists and maps of the wrong type produce empty results rather than errors."""
    for path in ("overview", "devices", "alerts", "inverters/telemetry", "power"):
        aioclient_mock.get(f"{SITE}/{path}", json="unexpected")
    client = _client(hass)
    assert await client.async_get_overview(SITE_ID) == SiteOverview()
    assert await client.async_get_devices(SITE_ID, [DeviceType.INVERTER]) == []
    assert await client.async_get_open_alerts(SITE_ID) == []
    assert await client.async_get_inverter_telemetry(SITE_ID, START, END) == {}
    assert (await client.async_get_power(SITE_ID, START, END)).latest is None


def test_units_and_parsing() -> None:
    """Unit conversion, timestamp parsing, and defensive parsing of odd values."""
    assert to_watts(2, "kw") == 2000
    assert to_watts(1, "MW") == 1e6
    assert to_watts(2, "WH") is None
    assert to_watts(None, "W") is None
    assert to_watt_hours(1, "GWH") == 1e9
    assert to_watt_hours(1, None) is None
    assert parse_datetime("2026-01-01T00:00:00Z") == datetime.fromisoformat("2026-01-01T00:00:00+00:00")
    assert parse_datetime("not a date") is None
    assert parse_datetime(None) is None
    series = Series.from_api({"unit": "W", "values": [{"value": True}, {"value": "x"}, "bad"]})
    assert series.latest is None
    assert series.total is None
    assert Series.from_api(None, unit="W").unit == "W"
    assert parse_telemetry({"inverters": {"A": "bad", "B": {}}}, "inverters") == {"B": {}}
    alert = Alert.from_api({"alertId": 1, "impact": True, "component": "x"})
    assert alert.impact is None
    assert alert.component_serial is None


async def test_nonstandard_status(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """A status code outside the HTTP registry still produces a detail."""
    aioclient_mock.get(SITE, status=599, text="")
    with pytest.raises(SolarEdgeResponseError) as info:
        await _client(hass).async_get_site(SITE_ID)
    assert info.value.detail == "error"


async def test_window_rejects_naive_datetimes(hass: HomeAssistant) -> None:
    """A zone-less bound is refused before any request is made."""
    with pytest.raises(ValueError, match="timezone-aware"):
        await _client(hass).async_get_power(SITE_ID, datetime(2026, 9, 29), END)
