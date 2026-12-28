"""Per-entry storage of one toothbrush and helpers to find entries in hass.data."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from . import logic
from .const import DOMAIN, STORAGE_VERSION

_LOGGER = logging.getLogger(__name__)

# hass.data[DOMAIN] holds the BrushCompanionData objects (keyed by entry id)
# plus this one underscore key with the sensor entities.
SENSORS_KEY = "_sensors"


class BrushCompanionData:
    """Stored sessions, brush heads and habits of one toothbrush."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store = Store(hass, STORAGE_VERSION, f"brush_companion_data_{entry_id}")
        self.sessions: dict[str, dict[str, Any]] = {}
        self.habits: dict[str, dict[str, Any]] = {}
        self.brushheads: dict[str, dict[str, Any]] = {}
        # Only the newest battery observation is kept: the history belongs in
        # the Home Assistant recorder, which already tracks state changes.
        self.battery: dict[str, Any] | None = None

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self.sessions = dict(data.get("sessions") or {})
        self.habits = dict(data.get("habits") or {})
        self.brushheads = dict(data.get("brushheads") or {})
        battery = data.get("battery")
        self.battery = dict(battery) if isinstance(battery, dict) else None

    async def async_save(self) -> None:
        await self._store.async_save(
            {
                "sessions": self.sessions,
                "habits": self.habits,
                "brushheads": self.brushheads,
                "battery": self.battery,
            }
        )

    def ingest_sessions(self, items: list[dict[str, Any]]) -> int:
        added = 0
        for raw in items:
            try:
                item = logic.normalize_session(raw)
            except (AttributeError, KeyError, TypeError, ValueError) as err:
                _LOGGER.warning("Skipping malformed session %s: %s", raw, err)
                continue
            added += logic.merge_session(self.sessions, item)
        return added

    def ingest_habits(self, items: list[dict[str, Any]]) -> int:
        added = 0
        for raw in items:
            try:
                added += logic.merge_habit(self.habits, raw)
            except (AttributeError, KeyError, TypeError) as err:
                _LOGGER.warning("Skipping malformed habit %s: %s", raw, err)
        return added

    def ingest_brushheads(self, items: list[dict[str, Any]]) -> int:
        added = 0
        for raw in items:
            try:
                added += 1 if logic.merge_brushhead(self.brushheads, raw) else 0
            except (AttributeError, KeyError, TypeError, ValueError) as err:
                _LOGGER.warning("Skipping malformed brush head %s: %s", raw, err)
        return added

    def ingest_battery(self, raw: dict[str, Any]) -> bool:
        """Store the newest battery observation; returns True when it was newer."""
        merged = logic.newer_battery(self.battery, raw)
        if merged is None:
            if logic.battery_level(raw) is None:
                _LOGGER.warning("Skipping malformed battery reading %s", raw)
            return False
        self.battery = merged
        return True

    def active_sessions(self) -> list[dict[str, Any]]:
        """Sessions the user did not mark as ignored, newest first."""
        return [s for s in self.session_list() if not s.get("ignored")]

    def session_list(self) -> list[dict[str, Any]]:
        return sorted(
            self.sessions.values(), key=lambda s: s.get("started_at", ""), reverse=True
        )

    def habit_list(self) -> list[dict[str, Any]]:
        return sorted(self.habits.values(), key=lambda h: (h["date"], h["habit"]), reverse=True)

    def brushhead_list(self) -> list[dict[str, Any]]:
        out = [{**head, "wear_percent": logic.wear_percent(head)} for head in self.brushheads.values()]
        return sorted(out, key=lambda h: h.get("last_seen") or "", reverse=True)


def entries_data(hass: HomeAssistant) -> dict[str, BrushCompanionData]:
    """All per-entry data objects of the integration (not the sensor list)."""
    return {
        k: v for k, v in hass.data.get(DOMAIN, {}).items() if isinstance(v, BrushCompanionData)
    }


def merged_sessions(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Sessions of all entries, newest first (used by the classic get_sessions service)."""
    out: list[dict[str, Any]] = []
    for d in entries_data(hass).values():
        out.extend(d.session_list())
    return sorted(out, key=lambda s: s.get("started_at", ""), reverse=True)


def merged_habits(hass: HomeAssistant) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for d in entries_data(hass).values():
        out.extend(d.habits.values())
    return sorted(out, key=lambda h: (h["date"], h["habit"]), reverse=True)


def merged_brushheads(hass: HomeAssistant) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for d in entries_data(hass).values():
        out.extend(d.brushhead_list())
    return sorted(out, key=lambda h: h.get("last_seen") or "", reverse=True)


def sync_sensors(hass: HomeAssistant) -> None:
    """Write the current state of every sensor entity (used by services and the HTTP API)."""
    for entity in hass.data.get(DOMAIN, {}).get(SENSORS_KEY, []):
        entity.async_write_ha_state()
