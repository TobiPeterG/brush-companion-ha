"""Tests for the pairing link/QR helpers and the config/options flow logic.

Home Assistant is not installed in CI, so the few HA names the modules import
are stubbed before loading them. Run with:
python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import asyncio
import importlib
import pathlib
import sys
import types
import unittest

_PKG_DIR = pathlib.Path(__file__).resolve().parent.parent / "custom_components" / "brush_companion"


def _install_ha_stubs() -> None:
    """Minimal stand-ins for the Home Assistant modules the flow imports."""
    if "homeassistant" in sys.modules:
        return

    ha = types.ModuleType("homeassistant")
    ha.__path__ = []  # mark as package

    class ConfigFlowResult(dict):
        pass

    class _FlowBase:
        """The FlowHandler helpers the flow calls; dict results like the real ones."""

        def async_show_menu(self, *, step_id, menu_options, **kwargs):
            return {"type": "menu", "step_id": step_id, "menu_options": list(menu_options)}

        def async_show_form(self, *, step_id, data_schema=None, description_placeholders=None, **kwargs):
            return {
                "type": "form",
                "step_id": step_id,
                "data_schema": data_schema,
                "description_placeholders": description_placeholders or {},
            }

        def async_create_entry(self, *, title, data, description=None, description_placeholders=None):
            return {
                "type": "create_entry",
                "title": title,
                "data": data,
                "description": description,
                "description_placeholders": description_placeholders or {},
            }

    class ConfigFlow(_FlowBase):
        def __init_subclass__(cls, **kwargs):
            pass

    class OptionsFlow(_FlowBase):
        pass

    class ConfigEntry:
        def __init__(self, entry_id: str = "e1", title: str = "", data: dict | None = None):
            self.entry_id = entry_id
            self.title = title
            self.data = dict(data or {})

    ce = types.ModuleType("homeassistant.config_entries")
    ce.ConfigFlow = ConfigFlow
    ce.ConfigFlowResult = ConfigFlowResult
    ce.OptionsFlow = OptionsFlow
    ce.ConfigEntry = ConfigEntry

    helpers = types.ModuleType("homeassistant.helpers")
    helpers.__path__ = []
    cv = types.ModuleType("homeassistant.helpers.config_validation")
    cv.string = str
    cv.boolean = bool

    network = types.ModuleType("homeassistant.helpers.network")

    class NoURLAvailableError(Exception):
        pass

    network.NoURLAvailableError = NoURLAvailableError
    network.get_url = lambda hass, prefer_external=True: "https://ha.example"

    vol = types.ModuleType("voluptuous")

    class _Schema:
        def __init__(self, schema):
            self.schema = schema

    class _Required:
        def __init__(self, key, default=None):
            self.key = key
            self.default = default

    vol.Schema = _Schema
    vol.Required = _Required
    vol.Optional = _Required

    sys.modules.update(
        {
            "homeassistant": ha,
            "homeassistant.config_entries": ce,
            "homeassistant.helpers": helpers,
            "homeassistant.helpers.config_validation": cv,
            "homeassistant.helpers.network": network,
            "voluptuous": vol,
        }
    )


def _load_package() -> None:
    """Register the package without executing __init__.py (that one needs HA Core)."""
    _install_ha_stubs()
    if "brush_companion" in sys.modules:
        return
    pkg = types.ModuleType("brush_companion")
    pkg.__path__ = [str(_PKG_DIR)]
    sys.modules["brush_companion"] = pkg


class PairingTest(unittest.TestCase):
    def setUp(self):
        _load_package()
        self.pairing = importlib.import_module("brush_companion.pairing")

    def test_pair_link_encodes_every_part(self):
        link = self.pairing.pair_link("https://ha.example", "Tobias' Sonicare", "a b/c=")
        self.assertTrue(link.startswith("brush-companion://pair?v=1&url="))
        self.assertIn("url=https%3A%2F%2Fha.example", link)
        self.assertIn("name=Tobias%27%20Sonicare", link)
        self.assertIn("token=a%20b%2Fc%3D", link)

    def test_pair_qr_escapes_quotes_in_the_link(self):
        qr = self.pairing.pair_qr('brush-companion://pair?name=a"b')
        self.assertIn('<ha-qr-code data="', qr)
        self.assertIn("&quot;", qr)  # a raw quote would end the attribute early

    def test_new_token_is_unique_and_urlsafe(self):
        a, b = self.pairing.new_pair_token(), self.pairing.new_pair_token()
        self.assertNotEqual(a, b)
        self.assertGreaterEqual(len(a), 40)
        self.assertFalse(set(a) & set("+/= "))  # no chars that need escaping


class OptionsFlowTest(unittest.TestCase):
    def setUp(self):
        _load_package()
        self.cf = importlib.import_module("brush_companion.config_flow")
        self.ce = sys.modules["homeassistant.config_entries"]

    def _flow(self, data=None):
        entry = self.ce.ConfigEntry(
            title="Tobias' Sonicare",
            data=data or {"device_name": "Tobias' Sonicare", "pair_token": "tok-old"},
        )
        updated = {}

        class Entries:
            def async_update_entry(self, e, data=None):
                updated["entry"] = e
                updated["data"] = dict(data)
                e.data = dict(data)

        hass = types.SimpleNamespace(config_entries=Entries(), data={})
        flow = self.cf.BrushCompanionOptionsFlow(entry)
        flow.hass = hass
        return flow, entry, updated

    def test_menu_offers_show_and_rotate(self):
        flow, _, _ = self._flow()
        result = asyncio.run(flow.async_step_init())
        self.assertEqual(["show", "rotate"], list(result["menu_options"]))

    def test_show_returns_the_existing_token_and_link(self):
        flow, _, _ = self._flow()
        result = asyncio.run(flow.async_step_show())
        self.assertEqual("show", result["step_id"])
        ph = result["description_placeholders"]
        self.assertEqual("tok-old", ph["token"])
        self.assertIn("token=tok-old", ph["pair_link"])
        self.assertIn("<ha-qr-code", ph["qr"])

    def test_rotate_requires_confirmation(self):
        flow, entry, updated = self._flow()
        result = asyncio.run(flow.async_step_rotate({"confirm": False}))
        self.assertEqual("init", result["step_id"])
        self.assertEqual("tok-old", entry.data["pair_token"])
        self.assertNotIn("data", updated)

    def test_rotate_replaces_the_token_and_shows_the_new_code(self):
        flow, entry, updated = self._flow()
        result = asyncio.run(flow.async_step_rotate({"confirm": True}))
        self.assertEqual("show", result["step_id"])
        self.assertNotEqual("tok-old", entry.data["pair_token"])
        self.assertIn(entry.data["pair_token"], result["description_placeholders"]["pair_link"])
        self.assertEqual(entry.data["pair_token"], result["description_placeholders"]["token"])
        # the name is kept and the new token was written to the entry
        self.assertEqual("Tobias' Sonicare", entry.data["device_name"])
        self.assertEqual(entry.data, updated["data"])


if __name__ == "__main__":
    unittest.main()
