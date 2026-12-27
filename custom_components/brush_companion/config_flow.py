"""Config flow for Brush Companion: one config entry per toothbrush.

The config entry is created as soon as the name is submitted, before the
pairing screen (QR code / link) is shown. That way the integration's HTTP API
is already live while the user scans the code: the app can connect right away
without waiting for the user to close the dialog with OK.
"""

from __future__ import annotations

import html
import secrets
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers import config_validation as cv

from homeassistant.helpers.network import NoURLAvailableError, get_url

from .const import ATTR_DEVICE_NAME, ATTR_PAIR_TOKEN, DOMAIN, PAIR_LINK_SCHEME, PAIR_LINK_VERSION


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
            self._token = secrets.token_urlsafe(32)
            await self.async_set_unique_id(self._unique_id(self._device_name))
            self._abort_if_unique_id_configured()
            link = self._pair_link
            # Home Assistant renders the create_entry description as Markdown
            # and allows its <ha-qr-code> element there. Because the entry is
            # already created at this point, the HTTP API works while this
            # screen is visible; the Finish/OK button only closes the dialog.
            qr = f'<ha-qr-code data="{html.escape(link, quote=True)}" scale="5"></ha-qr-code>'
            return self.async_create_entry(
                title=self._title,
                data={
                    ATTR_DEVICE_NAME: self._device_name,
                    ATTR_PAIR_TOKEN: self._token,
                },
                description="pair",
                description_placeholders={"pair_link": link, "token": self._token, "qr": qr},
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

    def _base_url(self) -> str:
        try:
            return get_url(self.hass, prefer_external=True)
        except NoURLAvailableError:
            return ""

    @property
    def _pair_link(self) -> str:
        """Link the app reads from the QR code: HA base URL, device name and token."""
        from urllib.parse import quote

        url = quote(self._base_url(), safe="")
        name = quote(self._device_name, safe="")
        token = quote(self._token, safe="")
        return (
            f"{PAIR_LINK_SCHEME}://pair?v={PAIR_LINK_VERSION}"
            f"&url={url}&name={name}&token={token}"
        )
