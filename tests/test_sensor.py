"""Tests for sensor values and metadata."""

from __future__ import annotations

from typing import Any
from unittest.mock import PropertyMock, patch

from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.solaredge_v2.const import DOMAIN

from .conftest import MockApi


@pytest.fixture(autouse=True)
def enable_all() -> Any:
    """Create disabled-by-default entities too."""
    with patch(
        "homeassistant.helpers.entity.Entity.entity_registry_enabled_default",
        new_callable=PropertyMock,
        return_value=True,
    ):
        yield


@pytest.mark.parametrize(
    ("entity_id", "state", "unit"),
    [
        ("sensor.example_home_current_power", "4310.7", "W"),
        ("sensor.example_home_production_today", "18.01", "kWh"),
        ("sensor.example_home_consumption_today", "20.41", "kWh"),
        ("sensor.example_home_exported_to_grid_today", "0.07", "kWh"),
        ("sensor.example_home_imported_from_grid_today", "0.42", "kWh"),
        ("sensor.example_home_self_consumed_today", "9.98", "kWh"),
        ("sensor.example_home_charged_to_storage_today", "7.96", "kWh"),
        ("sensor.example_home_consumed_from_storage_today", "10.01", "kWh"),
        ("sensor.example_home_lifetime_production", "41500.0", "kWh"),
        ("sensor.example_home_peak_power", "7.6", "kW"),
        ("sensor.example_home_open_alerts", "1", None),
        ("sensor.example_home_optimizers", "2", None),
        ("sensor.inverter_1_ac_power", "4310.0", "W"),
        ("sensor.inverter_1_energy_today", "2.1403", "kWh"),
        ("sensor.inverter_1_ac_voltage", "241.2", "V"),
        ("sensor.inverter_1_ac_current", "17.9", "A"),
        ("sensor.inverter_1_grid_frequency", "60.01", "Hz"),
        ("sensor.production_meter_production_power", "6480.0", "W"),
        ("sensor.production_meter_production_today", "3.1205", "kWh"),
        ("sensor.production_meter_consumption_power", "unknown", "W"),
        ("sensor.battery_1_charge_power", "2750.0", "W"),
        ("sensor.battery_1_state_of_energy", "67.8", "%"),
        ("sensor.battery_1_remaining_energy", "6.5", "kWh"),
        ("sensor.battery_1_discharge_power", "unknown", "W"),
    ],
)
async def test_sensor_values(
    hass: HomeAssistant,
    mock_api: MockApi,
    api_key_entry: MockConfigEntry,
    entity_id: str,
    state: str,
    unit: str | None,
) -> None:
    """Values are normalized from whatever unit the API returned."""
    await hass.config_entries.async_setup(api_key_entry.entry_id)
    await hass.async_block_till_done()
    current = hass.states.get(entity_id)
    assert current is not None, entity_id
    assert current.state == state
    assert current.attributes.get(ATTR_UNIT_OF_MEASUREMENT) == unit


async def test_last_update_and_unique_ids(
    hass: HomeAssistant, mock_api: MockApi, api_key_entry: MockConfigEntry
) -> None:
    """Timestamps parse and unique IDs are site or serial scoped."""
    await hass.config_entries.async_setup(api_key_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.example_home_last_update_from_site").state == "2026-09-29T17:45:00+00:00"
    registry = er.async_get(hass)
    unique_ids = {e.unique_id for e in er.async_entries_for_config_entry(registry, api_key_entry.entry_id)}
    assert "1234567_current_power" in unique_ids
    assert "7E1234B5-67_inverter_power" in unique_ids
    assert all(e.platform == DOMAIN for e in er.async_entries_for_config_entry(registry, api_key_entry.entry_id))


async def test_empty_overview(
    hass: HomeAssistant, mock_api: MockApi, api_key_entry: MockConfigEntry
) -> None:
    """Missing blocks and empty series read as unknown, not zero."""
    mock_api(overview={}, power={"unit": "W", "values": []}, alerts=[], inverters={"inverters": {}})
    await hass.config_entries.async_setup(api_key_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.example_home_production_today").state == "unknown"
    assert hass.states.get("sensor.example_home_current_power").state == "unknown"
    assert hass.states.get("sensor.example_home_open_alerts").state == "0"
    assert hass.states.get("sensor.inverter_1_ac_power").state == "unknown"
