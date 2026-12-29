"""Config flow for Brush Companion: one config entry per toothbrush.

The config entry is created as soon as the name is submitted, before the
pairing screen (QR code / link) is shown. That way the integration's HTTP API
is already live while the user scans the code: the app can connect right away
without waiting for the user to close the dialog with OK.

The options flow ("Configure" on the entry) shows the same pairing screen
again and can rotate the pairing token, so a lost QR code does not mean
digging the token out of .storage/core.config_entries.
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.helpers import config_validation as cv

from homeassistant.helpers.network import NoURLAvailableError, get_url

from .const import ATTR_DEVICE_NAME, ATTR_PAIR_TOKEN, DOMAIN
from .pairing import new_pair_token, pair_link, pair_qr


def _base_url(hass: Any) -> str:
    try:
        return get_url(hass, prefer_external=True)
    except NoURLAvailableError:
        return ""


class BrushCompanionConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add one toothbrush to Home Assistant and show its pairing link."""

    VERSION = 2

    def __init__(self) -> None:
        self._device_name: str = ""
        self._token: str = ""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the name of the brush, create the entry and show the pairing code."""
        if user_input is not None:
            self._device_name = user_input["device_name"].strip()
            self._token = new_pair_token()
            await self.async_set_unique_id(self._unique_id(self._device_name))
            self._abort_if_unique_id_configured()
            link = self._pair_link
            # Home Assistant renders the create_entry description as Markdown
            # and allows its <ha-qr-code> element there. Because the entry is
            # already created at this point, the HTTP API works while this
            # screen is visible; the Finish/OK button only closes the dialog.
            return self.async_create_entry(
                title=self._title,
                data={
                    ATTR_DEVICE_NAME: self._device_name,
                    ATTR_PAIR_TOKEN: self._token,
                },
                description="pair",
                description_placeholders={"pair_link": link, "token": self._token, "qr": pair_qr(link)},
            )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required("device_name"): cv.string,
                }
            ),
        )

    @staticmethod
    def _unique_id(device_name: str) -> str:
        return device_name.lower()

    @property
    def _title(self) -> str:
        return self._device_name

    @property
    def _pair_link(self) -> str:
        return pair_link(_base_url(self.hass), self._device_name, self._token)

    @staticmethod
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Options flow: show the pairing code again, or rotate the token."""
        return BrushCompanionOptionsFlow(config_entry)


class BrushCompanionOptionsFlow(OptionsFlow):
    """Pairing code and token of an existing entry.

    The pairing token is written into the entry when it is created and Home
    Assistant never hands it out through the API again (the config entry JSON
    has no `data`), so this flow is the place to see it a second time - or to
    replace it when the old code has leaked.
    """

    def __init__(self, config_entry: ConfigEntry) -> None:
        self._entry = config_entry

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="init", menu_options=["show", "rotate"])

    async def async_step_show(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the current pairing QR code, link and token again."""
        if user_input is not None:
            return self.async_create_entry(title="", data={})
        name = self._entry.data.get(ATTR_DEVICE_NAME, self._entry.title)
        token = self._entry.data.get(ATTR_PAIR_TOKEN, "")
        link = pair_link(_base_url(self.hass), name, token)
        return self.async_show_form(
            step_id="show",
            data_schema=vol.Schema({}),
            description_placeholders={"qr": pair_qr(link), "pair_link": link, "token": token},
        )

    async def async_step_rotate(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Replace the pairing token; apps with the old code stop working."""
        if user_input is not None:
            if not user_input.get("confirm"):
                return await self.async_step_init()
            data = dict(self._entry.data)
            data[ATTR_PAIR_TOKEN] = new_pair_token()
            # The HTTP API reads the token from the entry on every request, so
            # the old code is rejected right away and the new one works at once.
            self.hass.config_entries.async_update_entry(self._entry, data=data)
            return await self.async_step_show()
        return self.async_show_form(
            step_id="rotate",
            data_schema=vol.Schema({vol.Required("confirm", default=False): cv.boolean}),
        )
