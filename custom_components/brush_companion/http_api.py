"""Token-authenticated HTTP API for the Brush Companion Android app.

The app posts to `/api/brush_companion/...` with the per-entry pairing token
from the QR code in the `X-Brush-Token` header. No Home Assistant user or
long-lived token is involved, so a leaked QR code can only touch this
integration's own data of that one entry.

Endpoints (all JSON in, JSON out):
  POST /api/brush_companion/sessions      {"sessions": [...]} -> {"added": n}
  GET  /api/brush_companion/sessions                               -> {"sessions": [...]}
  POST /api/brush_companion/habits        {"habits": [...]}   -> {"added": n}
  GET  /api/brush_companion/habits                                   -> {"habits": [...]}
  POST /api/brush_companion/brushheads {"brushheads": [...]}   -> {"added": n}
  GET  /api/brush_companion/brushheads                               -> {"brushheads": [...]}
  POST /api/brush_companion/battery       {"battery": {...}}   -> {"stored": true|false}
  GET  /api/brush_companion/check                                      -> {"ok": true, "name": "..."}
"""

from __future__ import annotations

import logging
from typing import Any, NoReturn

from aiohttp import web

from homeassistant.core import HomeAssistant
from homeassistant.helpers.http import HomeAssistantView

from .const import API_BASE, ATTR_BATTERY, ATTR_BRUSHHEADS, ATTR_DEVICE_NAME, ATTR_HABITS, ATTR_PAIR_TOKEN, ATTR_SESSIONS, HEADER_TOKEN

_LOGGER = logging.getLogger(__name__)

def _store(hass: HomeAssistant) -> dict[str, Any]:
    """Per-entry data objects, kept in hass.data so it follows HA's lifecycle."""
    return {
        k: v
        for k, v in hass.data.get("brush_companion", {}).items()
        if not k.startswith("_")
    }


def _find_entry(hass: HomeAssistant, token: str) -> Any | None:
    for entry in hass.config_entries.async_entries("brush_companion"):
        if entry.data.get(ATTR_PAIR_TOKEN) == token:
            return entry
    return None


def _data_for(hass: HomeAssistant, entry: Any) -> Any | None:
    return _store(hass).get(entry.entry_id)


class BrushApiView(HomeAssistantView):
    url = API_BASE + "/{endpoint}"
    name = "api:brush_companion"
    requires_auth = False

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    @staticmethod
    def _reject(text: str) -> NoReturn:
        """Answer a bad pairing token.

        Deliberately 403, not 401: Home Assistant's IP-ban middleware counts
        every HTTPUnauthorized raised from a view as a failed login and bans
        the client IP after login_attempts_threshold hits. A stale pairing
        token in the app must not lock the user out of Home Assistant.
        """
        raise web.HTTPForbidden(text=text)

    def _entry(self, request: web.Request) -> Any | None:
        token = request.headers.get(HEADER_TOKEN)
        if not token:
            self._reject("missing token")
        entry = _find_entry(self.hass, token)
        if entry is None:
            self._reject("unknown token")
        return entry

    async def get(self, request: web.Request, endpoint: str) -> web.Response:
        entry = self._entry(request)
        data = _data_for(self.hass, entry)
        if data is None:
            raise web.HTTPServiceUnavailable(text="integration not loaded")
        if endpoint == "sessions":
            return web.json_response({"sessions": data.session_list()})
        if endpoint == "habits":
            return web.json_response(
                {"habits": sorted(data.habits.values(), key=lambda h: (h["date"], h["habit"]), reverse=True)}
            )
        if endpoint == "brushheads":
            return web.json_response({"brushheads": data.brushhead_list()})
        if endpoint == "check":
            return web.json_response(
                {
                    "ok": True,
                    "name": entry.data.get(ATTR_DEVICE_NAME),
                }
            )
        raise web.HTTPNotFound()

    async def post(self, request: web.Request, endpoint: str) -> web.Response:
        entry = self._entry(request)
        data = _data_for(self.hass, entry)
        if data is None:
            raise web.HTTPServiceUnavailable(text="integration not loaded")
        try:
            body = await request.json()
        except ValueError:
            raise web.HTTPBadRequest(text="invalid json")
        if not isinstance(body, dict):
            raise web.HTTPBadRequest(text="json object expected")

        if endpoint == "sessions":
            items = body.get(ATTR_SESSIONS) or []
            if not isinstance(items, list):
                raise web.HTTPBadRequest(text="sessions must be a list")
            added = data.ingest_sessions(items)
            await data.async_save()
            _refresh_sensors(self.hass)
            return web.json_response({"added": added})
        if endpoint == "habits":
            items = body.get(ATTR_HABITS) or []
            if not isinstance(items, list):
                raise web.HTTPBadRequest(text="habits must be a list")
            added = data.ingest_habits(items)
            await data.async_save()
            _refresh_sensors(self.hass)
            return web.json_response({"added": added})
        if endpoint == "brushheads":
            items = body.get(ATTR_BRUSHHEADS) or []
            if not isinstance(items, list):
                raise web.HTTPBadRequest(text="brushheads must be a list")
            added = data.ingest_brushheads(items)
            await data.async_save()
            _refresh_sensors(self.hass)
            return web.json_response({"added": added})
        if endpoint == "battery":
            reading = body.get(ATTR_BATTERY)
            if not isinstance(reading, dict):
                raise web.HTTPBadRequest(text="battery object expected")
            stored = data.ingest_battery(reading)
            if stored:
                await data.async_save()
                _refresh_sensors(self.hass)
            return web.json_response({"stored": stored})
        raise web.HTTPNotFound()


def _refresh_sensors(hass: HomeAssistant) -> None:
    """Update the sensor entities after an HTTP push (services do the same)."""
    from . import sync_sensors  # late import: __init__ imports this module

    sync_sensors(hass)
