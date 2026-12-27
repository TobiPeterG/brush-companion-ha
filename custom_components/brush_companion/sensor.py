"""Sensor entities for the Brush Companion integration (one set per entry)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    data = hass.data[DOMAIN][entry.entry_id]
    entities = [
        BrushSessionCountSensor(data, entry.entry_id),
        BrushLastSessionSensor(data, entry.entry_id),
        BrushHeadSensor(data, entry.entry_id),
        BrushBatterySensor(data, entry.entry_id),
    ]
    hass.data[DOMAIN].setdefault("_sensors", []).extend(entities)
    async_add_entities(entities)


class _Base(SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, data: Any, entry_id: str) -> None:
        self._data = data
        self._entry_id = entry_id

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()

    async def async_will_remove_from_hass(self) -> None:
        sensors = self.hass.data.get(DOMAIN, {}).get("_sensors", [])
        if self in sensors:
            sensors.remove(self)


class BrushSessionCountSensor(_Base):
    """Number of stored brushing sessions."""

    _attr_translation_key = "brushing_sessions"
    _attr_state_class = SensorStateClass.TOTAL_INCREASING

    def __init__(self, data: Any, entry_id: str) -> None:
        super().__init__(data, entry_id)
        self._attr_unique_id = f"brush_companion_session_count_{entry_id}"

    @property
    def native_value(self) -> int:
        # Ignored sessions are kept in the store but count like in the app:
        # they are left out of every statistic.
        return len(self._data.active_sessions())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        items = self._data.active_sessions()
        last = items[0] if items else None
        attrs: dict[str, Any] = {}
        if last:
            attrs = {
                "last_session_started": last.get("started_at"),
                "last_session_duration": last.get("duration"),
                "last_session_mode": last.get("mode"),
                "last_session_intensity": last.get("intensity"),
                "last_session_brushhead": last.get("brushhead_serial"),
            }
        return attrs


class BrushLastSessionSensor(_Base):
    """Duration of the newest session in seconds, pressure time as attribute."""

    _attr_translation_key = "last_session_duration"
    _attr_native_unit_of_measurement = "s"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, data: Any, entry_id: str) -> None:
        super().__init__(data, entry_id)
        self._attr_unique_id = f"brush_companion_last_session_duration_{entry_id}"

    @property
    def native_value(self) -> int | None:
        items = self._data.active_sessions()
        if not items:
            return None
        return items[0].get("duration")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        items = self._data.active_sessions()
        if not items:
            return {}
        last = items[0]
        attrs: dict[str, Any] = {}
        if "pressure_seconds" in last:
            attrs["pressure_seconds"] = last["pressure_seconds"]
        if last.get("brushhead_serial"):
            attrs["brushhead_serial"] = last["brushhead_serial"]
            attrs["brushhead_type"] = last.get("brushhead_type")
            attrs["brushhead_usage"] = last.get("brushhead_usage")
        return attrs


class BrushHeadSensor(_Base):
    """Wear percentage of the newest brush head."""

    _attr_translation_key = "brush_head_wear"
    _attr_native_unit_of_measurement = "%"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, data: Any, entry_id: str) -> None:
        super().__init__(data, entry_id)
        self._attr_unique_id = f"brush_companion_brushhead_wear_{entry_id}"

    @property
    def native_value(self) -> float | None:
        heads = self._data.brushhead_list()
        return heads[0].get("wear_percent") if heads else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        heads = self._data.brushhead_list()
        if not heads:
            return {}
        top = heads[0]
        return {
            "serial": top.get("serial"),
            "type": top.get("type"),
            "usage_seconds": top.get("usage_seconds"),
            "limit_seconds": top.get("limit_seconds"),
            "heads_known": len(heads),
        }


class BrushBatterySensor(_Base):
    """Charge level of the newest battery reading the app sent."""

    _attr_translation_key = "battery"
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, data: Any, entry_id: str) -> None:
        super().__init__(data, entry_id)
        self._attr_unique_id = f"brush_companion_battery_{entry_id}"

    @property
    def native_value(self) -> int | None:
        battery = self._data.battery
        return battery.get("level") if battery else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        battery = self._data.battery
        if not battery:
            return {}
        return {
            "charging": battery.get("charging"),
            "measured_at": battery.get("at"),
        }
