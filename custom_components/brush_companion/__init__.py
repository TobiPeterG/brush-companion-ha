"""Brush Companion integration.

One config entry per toothbrush. Each entry stores its own sessions,
brush head records and habit entries and has its own pairing token that the
Android app uses to push and pull data over a small HTTP API
(`/api/brush_companion`) without needing a Home Assistant long-lived token.

The classic HA services (`brush_companion.ingest_sessions`, ...) keep
working and operate on all entries.
"""

from __future__ import annotations

import logging
import secrets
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
from .store import (
    BrushCompanionData,
    entries_data,
    merged_brushheads,
    merged_habits,
    merged_sessions,
    sync_sensors,
)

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
        vol.Optional("ignored"): cv.boolean,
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
        vol.Optional("charging", default=False): cv.boolean,
    }
)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate a v1 single-instance entry to the per-entry pairing token format."""
    if entry.version == 1:
        new_data = dict(entry.data or {})
        new_data.setdefault(ATTR_DEVICE_NAME, "Toothbrush")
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
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = data

    _register_services(hass)
    _register_http_view(hass)
    await hass.config_entries.async_forward_entry_setups(entry, ["sensor"])
    return True


def _register_services(hass: HomeAssistant) -> None:
    """Register the classic services once per HA instance."""
    if hass.services.has_service(DOMAIN, SERVICE_INGEST_SESSIONS):
        return

    async def _ingest_list(kind: str, items: list[dict[str, Any]]) -> None:
        """Ingest one record kind into every entry, save and announce the result."""
        ingest = {
            ATTR_SESSIONS: lambda d: d.ingest_sessions(items),
            ATTR_HABITS: lambda d: d.ingest_habits(items),
            ATTR_BRUSHHEADS: lambda d: d.ingest_brushheads(items),
        }[kind]
        added = 0
        for d in entries_data(hass).values():
            added += ingest(d)
            await d.async_save()
        total = sum(len(getattr(d, kind)) for d in entries_data(hass).values())
        hass.bus.async_fire(f"{DOMAIN}_{kind}_updated", {"added": added, "total": total})
        if kind != ATTR_HABITS:
            sync_sensors(hass)

    def _make_ingest(kind: str):
        async def handler(call: ServiceCall) -> None:
            items = call.data.get(kind) or []
            if not isinstance(items, list):
                raise vol.Invalid(f"{kind} must be a list")
            await _ingest_list(kind, items)

        return handler

    def _make_get(key: str, merge):
        async def handler(call: ServiceCall) -> dict[str, Any]:
            return {key: merge(hass)}

        return handler

    async def _ingest_battery(call: ServiceCall) -> None:
        reading = call.data.get(ATTR_BATTERY) or {}
        if not isinstance(reading, dict):
            raise vol.Invalid("battery must be an object")
        for d in entries_data(hass).values():
            if d.ingest_battery(reading):
                await d.async_save()
        hass.bus.async_fire(f"{DOMAIN}_battery_updated")
        sync_sensors(hass)

    list_services = [
        (ATTR_SESSIONS, SERVICE_INGEST_SESSIONS, SERVICE_GET_SESSIONS, SESSION_SCHEMA, merged_sessions),
        (ATTR_HABITS, SERVICE_INGEST_HABITS, SERVICE_GET_HABITS, HABIT_SCHEMA, merged_habits),
        (ATTR_BRUSHHEADS, SERVICE_INGEST_BRUSHHEADS, SERVICE_GET_BRUSHHEADS, BRUSHHEAD_SCHEMA, merged_brushheads),
    ]
    for kind, ingest_service, get_service, item_schema, merge in list_services:
        hass.services.async_register(
            DOMAIN, ingest_service, _make_ingest(kind),
            schema=vol.Schema({vol.Required(kind): vol.All(list, [item_schema])}),
        )
        hass.services.async_register(
            DOMAIN, get_service, _make_get(kind, merge),
            schema=vol.Schema({}), supports_response=SupportsResponse.ONLY,
        )
    hass.services.async_register(
        DOMAIN, SERVICE_INGEST_BATTERY, _ingest_battery,
        schema=vol.Schema({vol.Required(ATTR_BATTERY): BATTERY_SCHEMA}),
    )


def _register_http_view(hass: HomeAssistant) -> None:
    """Register the token-authenticated HTTP view once per HA instance.

    The HTTP server object lives on hass.http (HassKey.HTTP); the manifest's
    "dependencies": ["http"] guarantees it exists when this runs.
    """
    meta = hass.data.setdefault(f"{DOMAIN}_meta", {})
    if "http_view_registered" not in meta and hass.http is not None:
        hass.http.register_view(BrushApiView(hass))
        meta["http_view_registered"] = True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, ["sensor"])
    if unloaded:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete the stored sessions, habits and brush heads of a removed entry."""
    await Store(hass, STORAGE_VERSION, f"brush_companion_data_{entry.entry_id}").async_remove()
