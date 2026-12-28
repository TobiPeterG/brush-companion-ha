"""Unit tests for the pure record rules (no Home Assistant needed).

Run with: python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import importlib.util
import pathlib
import sys
import unittest

_MODULE_PATH = (
    pathlib.Path(__file__).resolve().parent.parent
    / "custom_components"
    / "brush_companion"
    / "logic.py"
)
# Load logic.py by path so the test does not need the HA imports of the
# package's __init__.py.
_spec = importlib.util.spec_from_file_location("brush_companion_logic", _MODULE_PATH)
logic = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = logic
_spec.loader.exec_module(logic)


class NormalizeSessionTest(unittest.TestCase):
    def test_epoch_started_at_becomes_iso(self) -> None:
        s = logic.normalize_session(
            {"key": "stored-7", "started_at": 1_700_000_000, "duration": 130, "session_id": 7}
        )
        self.assertEqual("stored-7", s["key"])
        self.assertEqual("2023-11-14T22:13:20+00:00", s["started_at"])
        self.assertEqual(130, s["duration"])
        self.assertEqual(120, s["routine_length"])  # default

    def test_optional_fields_are_dropped_when_absent(self) -> None:
        s = logic.normalize_session({"key": "k", "started_at": "2026-01-01T00:00:00Z", "duration": 60})
        for field in ("pressure_seconds", "brushhead_serial", "brushhead_type", "ignored"):
            self.assertNotIn(field, s)

    def test_ignored_flag_and_pressure_are_kept(self) -> None:
        s = logic.normalize_session(
            {
                "key": "k",
                "started_at": "2026-01-01T00:00:00Z",
                "duration": 60,
                "pressure_seconds": 4.5,
                "brushhead_serial": "AA:BB",
                "ignored": True,
            }
        )
        self.assertEqual(4.5, s["pressure_seconds"])
        self.assertEqual("AA:BB", s["brushhead_serial"])
        self.assertTrue(s["ignored"])

    def test_missing_key_raises(self) -> None:
        with self.assertRaises(KeyError):
            logic.normalize_session({"started_at": "x", "duration": 1})

    def test_missing_started_at_is_rejected_not_stored_as_none(self) -> None:
        # "None" sorted above every ISO date and became the HA "last session".
        for raw in ({"key": "k", "duration": 60},
                    {"key": "k", "started_at": None, "duration": 60},
                    {"key": "k", "started_at": "  ", "duration": 60},
                    {"key": "k", "started_at": True, "duration": 60}):
            with self.assertRaises(ValueError):
                logic.normalize_session(raw)


class MergeSessionTest(unittest.TestCase):
    def test_new_key_is_counted_once(self) -> None:
        sessions: dict = {}
        item = {"key": "a", "duration": 60}
        self.assertTrue(logic.merge_session(sessions, item))
        self.assertFalse(logic.merge_session(sessions, item))
        self.assertEqual(1, len(sessions))

    def test_older_payload_without_flag_keeps_ignored(self) -> None:
        sessions: dict = {}
        logic.merge_session(sessions, {"key": "a", "duration": 60, "ignored": True})
        logic.merge_session(sessions, {"key": "a", "duration": 60})
        self.assertTrue(sessions["a"]["ignored"])

    def test_flag_false_clears_ignored(self) -> None:
        sessions: dict = {}
        logic.merge_session(sessions, {"key": "a", "duration": 60, "ignored": True})
        logic.merge_session(sessions, {"key": "a", "duration": 60, "ignored": False})
        self.assertFalse(sessions["a"].get("ignored", False))


class MergeHabitTest(unittest.TestCase):
    def test_done_entry_is_stored_by_date_and_habit(self) -> None:
        habits: dict = {}
        self.assertTrue(logic.merge_habit(habits, {"date": "2026-03-29", "habit": "floss"}))
        self.assertFalse(logic.merge_habit(habits, {"date": "2026-03-29", "habit": "floss", "done": True}))
        self.assertIn("2026-03-29|floss", habits)

    def test_not_done_removes_the_entry(self) -> None:
        habits: dict = {}
        logic.merge_habit(habits, {"date": "2026-03-29", "habit": "floss"})
        self.assertFalse(logic.merge_habit(habits, {"date": "2026-03-29", "habit": "floss", "done": False}))
        self.assertEqual({}, habits)


class MergeBrushHeadTest(unittest.TestCase):
    def test_usage_and_sessions_only_grow(self) -> None:
        heads: dict = {}
        logic.merge_brushhead(
            heads,
            {"serial": "aa:bb", "usage_seconds": 900, "sessions": 3, "type": "adaptive_clean",
             "first_seen": 1, "last_seen": 10},
        )
        logic.merge_brushhead(heads, {"serial": "AA:BB", "usage_seconds": 500, "sessions": 2,
                                      "first_seen": 999, "last_seen": 5})
        head = heads["AA:BB"]
        self.assertEqual(900, head["usage_seconds"])
        self.assertEqual(3, head["sessions"])
        self.assertEqual("adaptive_clean", head["type"])  # kept when the new record omits it
        self.assertEqual(1, head["first_seen"])  # first report wins
        self.assertEqual(5, head["last_seen"])  # the newest report wins

    def test_serial_is_upper_cased_and_empty_serial_is_skipped(self) -> None:
        heads: dict = {}
        self.assertTrue(logic.merge_brushhead(heads, {"serial": "ab:cd"}))
        self.assertIn("AB:CD", heads)
        self.assertFalse(logic.merge_brushhead(heads, {"serial": ""}))
        self.assertFalse(logic.merge_brushhead(heads, {}))
        self.assertEqual(1, len(heads))

    def test_limit_from_new_record_wins(self) -> None:
        heads: dict = {}
        logic.merge_brushhead(heads, {"serial": "x", "limit_seconds": 1000})
        logic.merge_brushhead(heads, {"serial": "x", "limit_seconds": 2000})
        self.assertEqual(2000, heads["X"]["limit_seconds"])

    def test_junk_numbers_do_not_break_wear(self) -> None:
        # A string usage used to be stored as-is and made wear_percent raise.
        heads: dict = {}
        logic.merge_brushhead(heads, {"serial": "x", "usage_seconds": "abc", "sessions": "x"})
        self.assertIsNone(heads["X"]["usage_seconds"])
        self.assertIsNone(heads["X"]["sessions"])
        self.assertIsNone(logic.wear_percent(heads["X"]))
        # Numeric strings are still accepted.
        logic.merge_brushhead(heads, {"serial": "x", "usage_seconds": "10800"})
        self.assertEqual(10800, heads["X"]["usage_seconds"])
        self.assertEqual(50.0, logic.wear_percent(heads["X"]))


class BatteryTest(unittest.TestCase):
    def test_newer_reading_is_stored(self) -> None:
        merged = logic.newer_battery(None, {"level": 80, "at": "2026-03-29T07:30:00+00:00", "charging": True})
        self.assertEqual({"level": 80, "charging": True, "at": "2026-03-29T07:30:00+00:00"}, merged)

    def test_older_reading_is_rejected(self) -> None:
        held = {"level": 80, "at": "2026-03-29T07:30:00+00:00", "charging": False}
        self.assertIsNone(logic.newer_battery(held, {"level": 70, "at": "2026-03-29T06:00:00+00:00"}))

    def test_same_timestamp_is_accepted(self) -> None:
        held = {"level": 80, "at": "2026-03-29T07:30:00+00:00"}
        merged = logic.newer_battery(held, {"level": 79, "at": "2026-03-29T07:30:00+00:00"})
        self.assertEqual(79, merged["level"])

    def test_epoch_timestamp_is_converted(self) -> None:
        merged = logic.newer_battery(None, {"level": 50, "at": 1_700_000_000})
        self.assertEqual("2023-11-14T22:13:20+00:00", merged["at"])

    def test_malformed_reading_returns_none(self) -> None:
        self.assertIsNone(logic.newer_battery(None, {"level": "abc"}))
        self.assertIsNone(logic.newer_battery(None, {}))

    def test_battery_level_accepts_zero_and_rejects_junk(self) -> None:
        self.assertEqual(0, logic.battery_level({"level": 0}))
        self.assertEqual(80, logic.battery_level({"level": "80"}))
        self.assertIsNone(logic.battery_level({"level": "abc"}))
        self.assertIsNone(logic.battery_level({}))

    def test_missing_timestamp_keeps_the_held_one(self) -> None:
        held = {"level": 80, "at": "2026-03-29T07:30:00+00:00"}
        merged = logic.newer_battery(held, {"level": 75})
        self.assertEqual("2026-03-29T07:30:00+00:00", merged["at"])
        self.assertEqual(75, merged["level"])


class WearTest(unittest.TestCase):
    def test_percent_and_cap(self) -> None:
        self.assertEqual(50.0, logic.wear_percent({"usage_seconds": 10800, "limit_seconds": 21600}))
        self.assertEqual(100.0, logic.wear_percent({"usage_seconds": 99999, "limit_seconds": 21600}))

    def test_default_limit_is_six_hours(self) -> None:
        self.assertEqual(50.0, logic.wear_percent({"usage_seconds": 10800}))
        self.assertEqual(21600, logic.DEFAULT_LIMIT_SECONDS)

    def test_unknown_usage_has_no_wear(self) -> None:
        self.assertIsNone(logic.wear_percent({}))


class LastSeenSortKeyTest(unittest.TestCase):
    def test_mixed_missing_and_numeric_last_seen_do_not_raise(self) -> None:
        heads = [
            {"serial": "A", "usage_seconds": 100},
            {"serial": "B", "last_seen": 1_700_000_000},
            {"serial": "C", "last_seen": "1700000000"},
            {"serial": "D", "last_seen": "garbage"},
        ]
        # The old sort key (``last_seen or ""``) compared float with str and raised.
        ordered = sorted(heads, key=logic.last_seen_sort_key, reverse=True)
        self.assertEqual(["B", "C", "A", "D"], [h["serial"] for h in ordered])
        self.assertIsInstance(logic.last_seen_sort_key({}), float)
        self.assertEqual(0.0, logic.last_seen_sort_key({"last_seen": True}))


if __name__ == "__main__":
    unittest.main()
