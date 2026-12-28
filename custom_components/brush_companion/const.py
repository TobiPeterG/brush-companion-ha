"""Constants for the Brush Companion integration."""

DOMAIN = "brush_companion"
STORAGE_VERSION = 1

SERVICE_INGEST_SESSIONS = "ingest_sessions"
SERVICE_GET_SESSIONS = "get_sessions"
SERVICE_INGEST_HABITS = "ingest_habits"
SERVICE_GET_HABITS = "get_habits"
SERVICE_INGEST_BRUSHHEADS = "ingest_brushheads"
SERVICE_GET_BRUSHHEADS = "get_brushheads"
SERVICE_INGEST_BATTERY = "ingest_battery"

ATTR_SESSIONS = "sessions"
ATTR_HABITS = "habits"
ATTR_BRUSHHEADS = "brushheads"
ATTR_BATTERY = "battery"

#: Record kinds the app pushes lists for: endpoint == payload key == data attribute.
LIST_KINDS = (ATTR_SESSIONS, ATTR_HABITS, ATTR_BRUSHHEADS)

# Per-entry data keys
ATTR_PAIR_TOKEN = "pair_token"
ATTR_DEVICE_NAME = "device_name"

# HTTP API (used by the app instead of a long-lived token)
API_BASE = f"/api/{DOMAIN}"
HEADER_TOKEN = "X-Brush-Token"

# Deep link the QR code carries: brush-companion://pair?v=1&url=...&token=...&name=...
PAIR_LINK_SCHEME = "brush-companion"
PAIR_LINK_VERSION = "1"
