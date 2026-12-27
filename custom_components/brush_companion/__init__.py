"""Brush Companion integration.

One config entry per toothbrush owner. Each entry stores its own sessions,
brush head records and habit entries and has its own pairing token that the
Android app uses to push and pull data over a small HTTP API
(`/api/brush_companion`) without needing a Home Assistant long-lived token.

The classic HA services (`brush_companion.ingest_sessions`, ...) keep
working and operate on all entries.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.storage import Store

from .const import (
    ATTR_BATTERY,
    ATTR_BRUSHHEADS,
    ATTR_DEVICE_NAME,
    ATTR_HABITS,
    ATTR_OWNER,
    ATTR_PAIR_TOKEN,
    ATTR_SESSIONS,
    DOMAIN,
    SERVICE_GET_BRUSHHEADS,
    SERVICE_GET_HABITS,
    SERVICE_GET_SESSIONS,
    SERVICE_INGEST_BATTERY,
    SERVICE_INGEST_BRUSHHEADS,
    SERVICE_INGEST_HABITS,
    SERVICE_INGEST_SESSIONS,
    STORAGE_VERSION,
)
from .http_api import BrushApiView

_LOGGER = logging.getLogger(__name__)

SESSION_SCHEMA = vol.Schema(
    {
        vol.Required("key"): cv.string,
        vol.Optional("session_id", default=0): vol.Coerce(int),
        vol.Required("started_at"): cv.string,
        vol.Required("duration"): vol.Coerce(int),
        vol.Optional("routine_length", default=120): vol.Coerce(int),
        vol.Optional("mode"): vol.Any(None, cv.string),
        vol.Optional("intensity"): vol.Any(None, cv.string),
        vol.Optional("pressure_seconds"): vol.Any(None, vol.Coerce(float)),
        vol.Optional("brushhead_serial"): vol.Any(None, cv.string),
        vol.Optional("brushhead_type"): vol.Any(None, cv.string),
        vol.Optional("brushhead_usage"): vol.Any(None, vol.Coerce(int)),
        vol.Optional("ignored"): vol.boolean,
    }
)

HABIT_SCHEMA = vol.Schema(
    {
        vol.Required("date"): cv.string,
        vol.Required("habit"): cv.string,
        vol.Optional("done", default=True): cv.boolean,
    }
)

BRUSHHEAD_SCHEMA = vol.Schema(
    {
        vol.Required("serial"): cv.string,
        vol.Optional("type"): vol.Any(None, cv.string),
        vol.Optional("kind_family"): vol.Any(None, cv.string),
        vol.Optional("usage_seconds"): vol.Any(None, vol.Coerce(int)),
        vol.Optional("limit_seconds"): vol.Any(None, vol.Coerce(int)),
        vol.Optional("sessions"): vol.Any(None, vol.Coerce(int)),
        vol.Optional("first_seen"): vol.Any(None, vol.Coerce(float)),
        vol.Optional("last_seen"): vol.Any(None, vol.Coerce(float)),
    }
)

BATTERY_SCHEMA = vol.Schema(
    {
        vol.Required("level"): vol.Coerce(int),
        vol.Optional("at"): vol.Any(None, cv.string, vol.Coerce(float)),
        vol.Optional("charging", default=False): vol.boolean,
    }
)


def _normalize_session(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize a session payload to the shape stored in the store."""
    started = raw.get("started_at")
    if isinstance(started, (int, float)):
        started_iso = datetime.fromtimestamp(started, tz=timezone.utc).isoformat()
    else:
        started_iso = str(started)
    out: dict[str, Any] = {
        "key": str(raw["key"]),
        "session_id": int(raw.get("session_id") or 0),
        "started_at": started_iso,
        "duration": int(raw.get("duration") or 0),
        "routine_length": int(raw.get("routine_length") or 120),
        "mode": raw.get("mode"),
        "intensity": raw.get("intensity"),
    }
    if raw.get("pressure_seconds") is not None:
        out["pressure_seconds"] = float(raw["pressure_seconds"])
    if raw.get("brushhead_serial"):
        out["brushhead_serial"] = str(raw["brushhead_serial"])
    if raw.get("brushhead_type"):
        out["brushhead_type"] = str(raw["brushhead_type"])
    if raw.get("brushhead_usage") is not None:
        out["brushhead_usage"] = int(raw["brushhead_usage"])
    if "ignored" in raw and raw["ignored"] is not None:
        out["ignored"] = bool(raw["ignored"])
    return out


class BrushCompanionData:
    """Stored sessions, brush heads and habits of one owner."""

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
                item = _normalize_session(raw)
            except (KeyError, TypeError, ValueError) as err:
                _LOGGER.warning("Skipping malformed session %s: %s", raw, err)
                continue
            held = self.sessions.get(item["key"]) or {}
            # Older app versions do not send the flag; a session the handle
            # reports again must not lose the "ignored" mark the user set.
            if "ignored" not in item and held.get("ignored"):
                item["ignored"] = True
            if item["key"] not in self.sessions:
                added += 1
            self.sessions[item["key"]] = item
        return added

    def ingest_habits(self, items: list[dict[str, Any]]) -> int:
        added = 0
        for raw in items:
            try:
                date = str(raw["date"])
                habit = str(raw["habit"])
                done = bool(raw.get("done", True))
            except (KeyError, TypeError) as err:
                _LOGGER.warning("Skipping malformed habit %s: %s", raw, err)
                continue
            key = f"{date}|{habit}"
            if not done:
                self.habits.pop(key, None)
                continue
            if key not in self.habits:
                added += 1
            self.habits[key] = {"date": date, "habit": habit, "done": True}
        return added

    def ingest_brushheads(self, items: list[dict[str, Any]]) -> int:
        """Store brush head records; usage only grows for a given serial."""
        added = 0
        for raw in items:
            serial = raw.get("serial")
            if not serial:
                continue
            key = str(serial).upper()
            held = self.brushheads.get(key) or {}
            usage = raw.get("usage_seconds")
            limit = raw.get("limit_seconds")
            sessions = raw.get("sessions")
            merged = {
                "serial": key,
                "type": raw.get("type") or held.get("type"),
                "kind_family": raw.get("kind_family") or held.get("kind_family"),
                "limit_seconds": limit if limit else held.get("limit_seconds"),
                "usage_seconds": max(
                    filter(None, (held.get("usage_seconds"), usage)), default=None
                ),
                "sessions": max(
                    filter(None, (held.get("sessions"), sessions)), default=None
                ),
                "first_seen": held.get("first_seen") or raw.get("first_seen"),
                "last_seen": raw.get("last_seen") or held.get("last_seen"),
            }
            if key not in self.brushheads:
                added += 1
            self.brushheads[key] = merged
        return added

    def ingest_battery(self, raw: dict[str, Any]) -> bool:
        """Store the newest battery observation; returns True when it was newer."""
        try:
            level = int(raw["level"])
        except (KeyError, TypeError, ValueError) as err:
            _LOGGER.warning("Skipping malformed battery reading %s: %s", raw, err)
            return False
        at = raw.get("at")
        if isinstance(at, (int, float)):
            at = datetime.fromtimestamp(at, tz=timezone.utc).isoformat()
        held_at = (self.battery or {}).get("at") or ""
        if at and at < held_at:
            return False
        self.battery = {
            "level": level,
            "charging": bool(raw.get("charging", False)),
            "at": at or held_at or datetime.now(timezone.utc).isoformat(),
        }
        return True

    def active_sessions(self) -> list[dict[str, Any]]:
        """Sessions the user did not mark as ignored, newest first."""
        return [s for s in self.session_list() if not s.get("ignored")]

    def session_list(self) -> list[dict[str, Any]]:
        return sorted(
            self.sessions.values(), key=lambda s: s.get("started_at", ""), reverse=True
        )

    def brushhead_list(self) -> list[dict[str, Any]]:
        out = []
        for head in self.brushheads.values():
            usage = head.get("usage_seconds")
            limit = head.get("limit_seconds") or 21600
            wear = None if usage is None else round(min(usage / limit * 100, 100.0), 1)
            out.append({**head, "wear_percent": wear})
        return sorted(out, key=lambda h: h.get("last_seen") or "", reverse=True)


def entries_data(hass: HomeAssistant) -> dict[str, BrushCompanionData]:
    """All per-entry data objects of the integration (not the sensor list)."""
    return {
        k: v for k, v in hass.data.get(DOMAIN, {}).items() if isinstance(v, BrushCompanionData)
    }


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate a v1 single-instance entry to the per-entry pairing token format."""
    if entry.version == 1:
        import secrets

        new_data = dict(entry.data or {})
        new_data.setdefault(ATTR_DEVICE_NAME, "Toothbrush")
        new_data.setdefault(ATTR_OWNER, "")
        new_data.setdefault(ATTR_PAIR_TOKEN, secrets.token_urlsafe(32))
        hass.config_entries.async_update_entry(entry, data=new_data, version=2)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    data = BrushCompanionData(hass, entry.entry_id)
    await data.async_load()
    if entry.version >= 2 and not data.sessions and not data.habits and not data.brushheads:
        legacy = await Store(hass, STORAGE_VERSION, "brush_companion_data").async_load()
        if legacy:
            data.sessions = dict(legacy.get("sessions") or {})
            data.habits = dict(legacy.get("habits") or {})
            data.brushheads = dict(legacy.get("brushheads") or {})
            await data.async_save()
    domain_data = hass.data.setdefault(DOMAIN, {})
    domain_data[entry.entry_id] = data

    def _all() -> list[BrushCompanionData]:
        return entries_data(hass).values()

    async def _ingest_sessions(call: ServiceCall) -> None:
        items = call.data.get(ATTR_SESSIONS) or []
        if not isinstance(items, list):
            raise vol.Invalid("sessions must be a list")
        added = 0
        for d in _all():
            added += d.ingest_sessions(items)
            await d.async_save()
        hass.bus.async_fire(
            f"{DOMAIN}_sessions_updated", {"added": added, "total": sum(len(d.sessions) for d in _all())}
        )
        _sync_sensors(hass)

    async def _get_sessions(call: ServiceCall) -> dict[str, Any]:
        return {"sessions": _merged_sessions(hass)}

    async def _ingest_habits(call: ServiceCall) -> None:
        items = call.data.get(ATTR_HABITS) or []
        if not isinstance(items, list):
            raise vol.Invalid("habits must be a list")
        added = 0
        for d in _all():
            added += d.ingest_habits(items)
            await d.async_save()
        hass.bus.async_fire(
            f"{DOMAIN}_habits_updated", {"added": added, "total": sum(len(d.habits) for d in _all())}
        )

    async def _get_habits(call: ServiceCall) -> dict[str, Any]:
        return {"habits": _merged_habits(hass)}

    async def _ingest_brushheads(call: ServiceCall) -> None:
        items = call.data.get(ATTR_BRUSHHEADS) or []
        if not isinstance(items, list):
            raise vol.Invalid("brushheads must be a list")
        added = 0
        for d in _all():
            added += d.ingest_brushheads(items)
            await d.async_save()
        hass.bus.async_fire(
            f"{DOMAIN}_brushheads_updated", {"added": added, "total": sum(len(d.brushheads) for d in _all())}
        )
        _sync_sensors(hass)

    async def _get_brushheads(call: ServiceCall) -> dict[str, Any]:
        return {"brushheads": _merged_brushheads(hass)}

    async def _ingest_battery(call: ServiceCall) -> None:
        reading = call.data.get(ATTR_BATTERY) or {}
        if not isinstance(reading, dict):
            raise vol.Invalid("battery must be an object")
        for d in _all():
            if d.ingest_battery(reading):
                await d.async_save()
        hass.bus.async_fire(f"{DOMAIN}_battery_updated")
        _sync_sensors(hass)

    if not hass.services.has_service(DOMAIN, SERVICE_INGEST_SESSIONS):
        hass.services.async_register(
            DOMAIN, SERVICE_INGEST_SESSIONS, _ingest_sessions,
            schema=vol.Schema({vol.Required(ATTR_SESSIONS): vol.All(list, [SESSION_SCHEMA])}),
        )
        hass.services.async_register(
            DOMAIN, SERVICE_GET_SESSIONS, _get_sessions,
            schema=vol.Schema({}), supports_response=SupportsResponse.ONLY,
        )
        hass.services.async_register(
            DOMAIN, SERVICE_INGEST_HABITS, _ingest_habits,
            schema=vol.Schema({vol.Required(ATTR_HABITS): vol.All(list, [HABIT_SCHEMA])}),
        )
        hass.services.async_register(
            DOMAIN, SERVICE_GET_HABITS, _get_habits,
            schema=vol.Schema({}), supports_response=SupportsResponse.ONLY,
        )
        hass.services.async_register(
            DOMAIN, SERVICE_INGEST_BRUSHHEADS, _ingest_brushheads,
            schema=vol.Schema({vol.Required(ATTR_BRUSHHEADS): vol.All(list, [BRUSHHEAD_SCHEMA])}),
        )
        hass.services.async_register(
            DOMAIN, SERVICE_GET_BRUSHHEADS, _get_brushheads,
            schema=vol.Schema({}), supports_response=SupportsResponse.ONLY,
        )
        hass.services.async_register(
            DOMAIN, SERVICE_INGEST_BATTERY, _ingest_battery,
            schema=vol.Schema({vol.Required(ATTR_BATTERY): BATTERY_SCHEMA}),
        )

    # Register the token-authenticated HTTP view once per HA instance.
    # The HTTP server object lives on hass.http (HassKey.HTTP), there is no
    # hass.data["http"] entry. "dependencies": ["http"] in the manifest
    # guarantees that hass.http exists when this runs.
    meta = hass.data.setdefault(f"{DOMAIN}_meta", {})
    if "http_view_registered" not in meta and hass.http is not None:
        hass.http.register_view(BrushApiView(hass))
        meta["http_view_registered"] = True

    await hass.config_entries.async_forward_entry_setups(entry, ["sensor"])
    return True


def _merged_sessions(hass: HomeAssistant) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for d in entries_data(hass).values():
        out.extend(d.session_list())
    return sorted(out, key=lambda s: s.get("started_at", ""), reverse=True)


def _merged_habits(hass: HomeAssistant) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for d in entries_data(hass).values():
        out.extend(d.habits.values())
    return sorted(out, key=lambda h: (h["date"], h["habit"]), reverse=True)


def _merged_brushheads(hass: HomeAssistant) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for d in entries_data(hass).values():
        out.extend(d.brushhead_list())
    return sorted(out, key=lambda h: h.get("last_seen") or "", reverse=True)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, ["sensor"])
    if unloaded:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete the stored sessions, habits and brush heads of a removed entry."""
    await Store(hass, STORAGE_VERSION, f"brush_companion_data_{entry.entry_id}").async_remove()


def _sync_sensors(hass: HomeAssistant) -> None:
    """Ask the sensor entities to refresh."""
    sync_sensors(hass)


def sync_sensors(hass: HomeAssistant) -> None:
    """Write the current state of every sensor entity (used by services and the HTTP API)."""
    for entity in hass.data.get(DOMAIN, {}).get("_sensors", []):
        entity.async_write_ha_state()

