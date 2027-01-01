"""Tests for the per-device fault sensors and the optimizer inventory."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.solaredge_v2.const import CONF_DEVICE_TELEMETRY, DOMAIN

from .conftest import SITE, MockApi, load

INVERTER = "binary_sensor.inverter_1_fault"
PANEL_1 = "binary_sensor.optimizer_2f1111a1_11_fault"
PANEL_2 = "binary_sensor.optimizer_2f2222a2_22_fault"
RETIRED = "binary_sensor.optimizer_2f3333a3_33_fault"


def _alert(serial: str | None, kind: str, impact: int | None, alert_id: int = 1) -> dict[str, Any]:
    return {
        "alertId": alert_id,
        "category": "EQUIPMENT",
        "type": kind,
        "impact": impact,
        "status": "OPEN",
        "firstTrigger": "2026-12-30T12:00:00Z",
        "component": {"name": "Panel 1.0.1", "serialNumber": serial},
    }


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _tick(hass: HomeAssistant, freezer: FrozenDateTimeFactory, hours: int) -> None:
    freezer.tick(timedelta(hours=hours))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_fault_follows_the_alerted_device(
    hass: HomeAssistant, mock_api: MockApi, api_key_entry: MockConfigEntry
) -> None:
    """Only the device an alert names is faulted; its alerts are listed, most severe first."""
    mock_api(
        alerts=[
            _alert("2F1111A1-11", "VOLTAGE_MISMATCH", None, 1),
            _alert("2F1111A1-11", "OPTIMIZER_NOT_PRODUCING", 6, 2),
        ]
    )
    await _setup(hass, api_key_entry)
    panel = hass.states.get(PANEL_1)
    assert panel.state == STATE_ON
    assert [a["type"] for a in panel.attributes["alerts"]] == [
        "OPTIMIZER_NOT_PRODUCING",
        "VOLTAGE_MISMATCH",
    ]
    assert panel.attributes["alerts"][0]["impact"] == 6
    assert hass.states.get(PANEL_2).state == STATE_OFF
    assert hass.states.get(PANEL_2).attributes["alerts"] == []
    assert hass.states.get(INVERTER).state == STATE_OFF


async def test_alert_without_a_listed_device_stays_on_the_site(
    hass: HomeAssistant, mock_api: MockApi, api_key_entry: MockConfigEntry
) -> None:
    """A string or site alert has no device to mark, so the Open alerts sensor carries it."""
    mock_api(alerts=[_alert(None, "STRING_NOT_PRODUCING", 5)])
    await _setup(hass, api_key_entry)
    site = hass.states.get("sensor.example_home_open_alerts")
    assert site.state == "1"
    assert site.attributes["alerts"][0]["type"] == "STRING_NOT_PRODUCING"
    faults = hass.states.async_all("binary_sensor")
    assert faults
    assert all(s.state == STATE_OFF for s in faults)


async def test_alerts_not_read_yet(
    hass: HomeAssistant, mock_api: MockApi, api_key_entry: MockConfigEntry
) -> None:
    """Without an alert reading the fault is unknown, never a false all-clear."""
    await _setup(hass, api_key_entry)
    coordinator = api_key_entry.runtime_data
    coordinator.data.open_alerts = None
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    assert hass.states.get(PANEL_1).state == STATE_UNKNOWN


@pytest.mark.parametrize("telemetry", [True, False])
async def test_fault_sensors_cost_no_extra_call(
    hass: HomeAssistant,
    mock_api: MockApi,
    aioclient_mock: AiohttpClientMocker,
    api_key_entry: MockConfigEntry,
    telemetry: bool,
) -> None:
    """Optimizers share the one inventory call, and fault sensors do not need telemetry."""
    hass.config_entries.async_update_entry(
        api_key_entry, options={CONF_DEVICE_TELEMETRY: telemetry}
    )
    await _setup(hass, api_key_entry)
    calls = [c for c in aioclient_mock.mock_calls if str(c[1]).split("?")[0] == f"{SITE}/devices"]
    assert len(calls) == 1
    assert calls[0][1].query.getall("types") == ["INVERTER", "METER", "BATTERY", "OPTIMIZER"]
    assert hass.states.get(PANEL_1).state == STATE_OFF
    assert hass.states.get(INVERTER).state == STATE_ON


async def test_inactive_optimizer_is_left_out(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_api: MockApi,
    api_key_entry: MockConfigEntry,
) -> None:
    """A replaced optimizer gets no device; one replaced later loses its device, and can return."""
    await _setup(hass, api_key_entry)
    registry = dr.async_get(hass)

    def device(serial: str) -> dr.DeviceEntry | None:
        return registry.async_get_device_by_identifier((DOMAIN, serial), api_key_entry.entry_id)

    assert hass.states.get(RETIRED) is None
    assert device("2F3333A3-33") is None
    assert device("2F1111A1-11").model == "P505"

    devices = load("devices.json")
    mock_api(devices=[{**d, "active": d["serialNumber"] != "2F1111A1-11"} for d in devices])
    await _tick(hass, freezer, 12)
    assert device("2F1111A1-11") is None
    assert hass.states.get(PANEL_1) is None
    assert hass.states.get("sensor.example_home_optimizers").state == "2"

    mock_api(devices=devices)
    await _tick(hass, freezer, 12)
    assert hass.states.get(PANEL_1).state == STATE_OFF
