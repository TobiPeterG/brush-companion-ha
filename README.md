# Brush Companion for Home Assistant

Custom integration for [Brush Companion](https://github.com/TobiPeterG/brush-companion), the Android app that reads Philips Sonicare toothbrushes over Bluetooth and syncs the data to your own Home Assistant.

The integration stores what the app sends: brushing sessions, brush head records, daily habits and the newest battery reading. It talks to the app through a small HTTP API with a per-brush pairing token, so the phone needs no Home Assistant account and the token can only read and write the data of that one entry.

## Installation

### Manual

1. Copy `custom_components/brush_companion` into `<ha-config>/custom_components/`.
2. Restart Home Assistant.
3. Settings -> Devices & services -> Add integration -> Brush Companion.

### HACS / Marketplace

Once the repository is in the catalog: HACS/Marketplace -> Integrations -> search for "Brush Companion" -> install -> restart -> Add integration.

## Setup

1. Add the integration. Give the brush a name. You can add one entry per brush.
2. As soon as the name is submitted the config entry exists and its HTTP API is live; Home Assistant then shows the pairing link and a QR code: `brush-companion://pair?v=1&url=...&token=...`. The app can connect while this screen is still open, and the Finish/OK button only closes the dialog.
3. In the app: Settings -> Home Assistant -> Scan QR code, or paste the link. The app then runs a full sync in both directions: it pushes all local sessions, habits, brush heads and the newest battery reading, and merges what Home Assistant already had. New sessions, brush head changes, habits and battery readings are pushed automatically afterwards; **Sync now** in the app's Home Assistant settings repeats the full sync at any time.

### Lost the QR code? Show it again or rotate the token

The pairing token is written into the entry when it is created, and Home Assistant never returns it through its API (a config entry's JSON has no `data`). The entry's **Configure** button opens an options flow with two actions:

- **Show pairing code** shows the same QR code, link and token again.
- **Rotate pairing token** replaces the token after a confirmation. The old code stops working immediately (the HTTP API reads the token from the entry on every request) and the new QR code is shown; the stored sessions, habits and brush heads stay. The app has to be paired again with the new code.

Without the options flow the token would have to be read from `.storage/core.config_entries` of your Home Assistant configuration (search for `"domain": "brush_companion"`).

Alternatively the app accepts a long-lived Home Assistant access token (a JWT) and uses the classic services below with a Bearer token.

## Data sent by the app

| Record | Fields |
| --- | --- |
| Sessions | `key`, `session_id`, `started_at`, `duration`, `routine_length`, `mode`, `intensity`, `pressure_seconds`, `brushhead_serial`, `brushhead_type`, `brushhead_usage`, `ignored` |
| Brush heads | `serial`, `type`, `kind_family`, `usage_seconds`, `limit_seconds`, `sessions`, `first_seen`, `last_seen` |
| Habits | `date`, `habit`, `done` |
| Battery | `level` (percent), `charging`, `at` |

Sessions marked as ignored in the app are stored with `ignored: true` and left out of the sensors, like the app leaves them out of its statistics. Only the newest battery reading is stored: the history lives in the Home Assistant recorder.

## HTTP API (pairing token in `X-Brush-Token`)

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/brush_companion/check` | verify the token, returns the configured name |
| GET/POST | `/api/brush_companion/sessions` | list / store sessions (`{"sessions": [...]}`) |
| GET/POST | `/api/brush_companion/habits` | list / store habits (`{"habits": [...]}`) |
| GET/POST | `/api/brush_companion/brushheads` | list / store brush heads (`{"brushheads": [...]}`) |
| POST | `/api/brush_companion/battery` | store the newest battery reading (`{"battery": {...}}`) |

## Services (long-lived token, act on all entries)

| Service | Purpose |
| --- | --- |
| `brush_companion.ingest_sessions` / `get_sessions` | store / return sessions |
| `brush_companion.ingest_habits` / `get_habits` | store / return habit entries |
| `brush_companion.ingest_brushheads` / `get_brushheads` | store / return brush heads with derived wear percent |
| `brush_companion.ingest_battery` | store the newest battery reading |

## Sensors (one set per config entry)

| Entity | State | Attributes |
| --- | --- | --- |
| Brushing sessions | count of non-ignored sessions | last session start, duration, mode, intensity, brush head |
| Last session duration | seconds | pressure_seconds, brush head serial/type/usage |
| Brush head wear | percent | serial, type, usage_seconds, limit_seconds, heads_known |
| Battery level | percent | charging, measured_at |

Events: the integration fires `brush_companion_sessions_updated`, `brush_companion_habits_updated`, `brush_companion_brushheads_updated` and `brush_companion_battery_updated` on every ingest.

## License

GPL-3.0-or-later, see LICENSE.
