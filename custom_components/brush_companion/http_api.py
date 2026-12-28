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

from .const import (
    API_BASE,
    ATTR_BATTERY,
    ATTR_DEVICE_NAME,
    ATTR_PAIR_TOKEN,
    DOMAIN,
    HEADER_TOKEN,
    LIST_KINDS,
)
from .store import BrushCompanionData, entries_data, sync_sensors

_LOGGER = logging.getLogger(__name__)


def _find_entry(hass: HomeAssistant, token: str) -> Any | None:
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.data.get(ATTR_PAIR_TOKEN) == token:
            return entry
    return None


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

    def _entry_data(self, request: web.Request) -> tuple[Any, BrushCompanionData]:
        entry = self._entry(request)
        data = entries_data(self.hass).get(entry.entry_id)
        if data is None:
            raise web.HTTPServiceUnavailable(text="integration not loaded")
        return entry, data

    async def get(self, request: web.Request, endpoint: str) -> web.Response:
        entry, data = self._entry_data(request)
        if endpoint == "sessions":
            return web.json_response({"sessions": data.session_list()})
        if endpoint == "habits":
            return web.json_response({"habits": data.habit_list()})
        if endpoint == "brushheads":
            return web.json_response({"brushheads": data.brushhead_list()})
        if endpoint == "check":
            return web.json_response({"ok": True, "name": entry.data.get(ATTR_DEVICE_NAME)})
        raise web.HTTPNotFound()

    async def post(self, request: web.Request, endpoint: str) -> web.Response:
        _, data = self._entry_data(request)
        try:
            body = await request.json()
        except ValueError:
            raise web.HTTPBadRequest(text="invalid json")
        if not isinstance(body, dict):
            raise web.HTTPBadRequest(text="json object expected")

        if endpoint in LIST_KINDS:
            items = body.get(endpoint) or []
            if not isinstance(items, list):
                raise web.HTTPBadRequest(text=f"{endpoint} must be a list")
            added = getattr(data, f"ingest_{endpoint}")(items)
            await data.async_save()
            sync_sensors(self.hass)
            return web.json_response({"added": added})
        if endpoint == "battery":
            reading = body.get(ATTR_BATTERY)
            if not isinstance(reading, dict):
                raise web.HTTPBadRequest(text="battery object expected")
            stored = data.ingest_battery(reading)
            if stored:
                await data.async_save()
                sync_sensors(self.hass)
            return web.json_response({"stored": stored})
        raise web.HTTPNotFound()
