"""Pure data rules of the integration: normalising and merging incoming records.

No Home Assistant imports, so the rules that decide what is stored are
covered by plain unit tests (tests/test_logic.py) and shared by the HTTP API
and the classic services.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

#: Usage limit every brush head reports when the handle sends none (6 h).
DEFAULT_LIMIT_SECONDS = 21600


def _iso_from_epoch(value: float | int) -> str:
    return datetime.fromtimestamp(value, tz=timezone.utc).isoformat()


def normalize_session(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize a session payload to the shape stored in the store.

    A session without a usable started_at is rejected (ValueError): the
    literal string "None" would sort above every real ISO date and become the
    "last session" of the HA sensors.
    """
    started = raw.get("started_at")
    if isinstance(started, (int, float)) and not isinstance(started, bool):
        started_iso = _iso_from_epoch(started)
    elif isinstance(started, str) and started.strip():
        started_iso = started
    else:
        raise ValueError(f"missing started_at: {started!r}")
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


def merge_session(sessions: dict[str, dict[str, Any]], item: dict[str, Any]) -> bool:
    """Store one normalized session; returns True when its key was new.

    Older app versions do not send the "ignored" flag; a session the handle
    reports again must not lose the mark the user set.
    """
    held = sessions.get(item["key"]) or {}
    if "ignored" not in item and held.get("ignored"):
        item = {**item, "ignored": True}
    added = item["key"] not in sessions
    sessions[item["key"]] = item
    return added


def merge_habit(habits: dict[str, dict[str, Any]], raw: dict[str, Any]) -> bool:
    """Store a done habit (key date|habit); a not-done entry removes it."""
    date = str(raw["date"])
    habit = str(raw["habit"])
    done = bool(raw.get("done", True))
    key = f"{date}|{habit}"
    if not done:
        habits.pop(key, None)
        return False
    added = key not in habits
    habits[key] = {"date": date, "habit": habit, "done": True}
    return added


def _int_or_none(value: Any) -> int | None:
    """Whole number from a payload value, or None when absent or not numeric."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _float_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def merge_brushhead(brushheads: dict[str, dict[str, Any]], raw: dict[str, Any]) -> bool:
    """Merge a brush head record by serial; usage and session count only grow."""
    serial = raw.get("serial")
    if not serial:
        return False
    key = str(serial).upper()
    held = brushheads.get(key) or {}
    usage = max(
        filter(None, (held.get("usage_seconds"), _int_or_none(raw.get("usage_seconds")))),
        default=None,
    )
    merged = {
        "serial": key,
        "type": raw.get("type") or held.get("type"),
        "kind_family": raw.get("kind_family") or held.get("kind_family"),
        "limit_seconds": _int_or_none(raw.get("limit_seconds")) or held.get("limit_seconds"),
        "usage_seconds": usage,
        "sessions": max(
            filter(None, (held.get("sessions"), _int_or_none(raw.get("sessions")))), default=None
        ),
        "first_seen": held.get("first_seen") or _float_or_none(raw.get("first_seen")),
        "last_seen": _float_or_none(raw.get("last_seen")) or held.get("last_seen"),
    }
    added = key not in brushheads
    brushheads[key] = merged
    return added


def battery_level(raw: dict[str, Any]) -> int | None:
    """Charge level of a battery payload, or None when it is malformed."""
    try:
        return int(raw["level"])
    except (KeyError, TypeError, ValueError):
        return None


def newer_battery(
    held: dict[str, Any] | None, raw: dict[str, Any]
) -> dict[str, Any] | None:
    """The battery reading to store, or None when [raw] is malformed or older."""
    level = battery_level(raw)
    if level is None:
        return None
    at = raw.get("at")
    if isinstance(at, (int, float)):
        at = _iso_from_epoch(at)
    held_at = (held or {}).get("at") or ""
    if at and at < held_at:
        return None
    return {
        "level": level,
        "charging": bool(raw.get("charging", False)),
        "at": at or held_at or datetime.now(timezone.utc).isoformat(),
    }


def wear_percent(head: dict[str, Any]) -> float | None:
    """Wear of a head in percent (0..100), or None when usage is unknown."""
    usage = head.get("usage_seconds")
    if usage is None:
        return None
    limit = head.get("limit_seconds") or DEFAULT_LIMIT_SECONDS
    return round(min(usage / limit * 100, 100.0), 1)


def last_seen_sort_key(head: dict[str, Any]) -> float:
    """Sort key for brush heads: newest last_seen first, missing/invalid at the end.

    last_seen is optional (a record may come without it) and old records may
    hold a string, so the key must always be a number: comparing a float with
    a str raises TypeError and would fail the whole brush-head listing.
    """
    value = head.get("last_seen")
    if isinstance(value, bool):
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0
