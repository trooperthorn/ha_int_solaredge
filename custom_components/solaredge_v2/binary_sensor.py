"""Fault sensors for the SolarEdge Monitoring API v2 integration."""

from __future__ import annotations

from typing import Any, override

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SolarEdgeConfigEntry
from .entity import SolarEdgeDeviceEntity, alert_attributes

PARALLEL_UPDATES = 0

FAULT = BinarySensorEntityDescription(
    key="fault",
    translation_key="fault",
    device_class=BinarySensorDeviceClass.PROBLEM,
    entity_category=EntityCategory.DIAGNOSTIC,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SolarEdgeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a fault sensor for each active device now and whenever the inventory grows."""
    coordinator = entry.runtime_data
    known: set[str] = set()

    @callback
    def _add_new_devices() -> None:
        active = {d.serial_number: d for d in coordinator.data.devices if d.active}
        new = [d for serial, d in active.items() if serial not in known]
        # Forget removed devices, so one that comes back gets its sensor again.
        known.intersection_update(d.serial_number for d in coordinator.data.devices)
        known.update(d.serial_number for d in new)
        if new:
            async_add_entities(SolarEdgeFaultSensor(coordinator, FAULT, d) for d in new)

    _add_new_devices()
    entry.async_on_unload(coordinator.async_add_listener(_add_new_devices))


class SolarEdgeFaultSensor(SolarEdgeDeviceEntity, BinarySensorEntity):
    """On while SolarEdge has an open alert for the device."""

    @property
    @override
    def is_on(self) -> bool | None:
        """Return whether an open alert names this device."""
        alerts = self.coordinator.data.alerts_for(self.serial_number)
        return None if alerts is None else bool(alerts)

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """List the open alerts, so an automation can tell a warning from a safety event."""
        alerts = self.coordinator.data.alerts_for(self.serial_number)
        return {"alerts": alert_attributes(alerts or [])}
