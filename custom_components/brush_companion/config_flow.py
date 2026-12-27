"""Config flow for Brush Companion: one config entry per toothbrush owner."""

from __future__ import annotations

import secrets
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers import config_validation as cv

from homeassistant.helpers.network import NoURLAvailableError, get_url

from .const import ATTR_DEVICE_NAME, ATTR_OWNER, ATTR_PAIR_TOKEN, DOMAIN, PAIR_LINK_SCHEME, PAIR_LINK_VERSION


class BrushCompanionConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add one toothbrush/owner to Home Assistant and show its pairing link."""

    VERSION = 2

    def __init__(self) -> None:
        self._device_name: str = ""
        self._owner: str = ""
        self._token: str = ""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the name of the brush and the person using it."""
        if user_input is not None:
            self._device_name = user_input["device_name"].strip()
            self._owner = user_input.get("owner", "").strip()
            self._token = secrets.token_urlsafe(32)
            await self.async_set_unique_id(self._unique_id(self._device_name, self._owner))
            self._abort_if_unique_id_configured()
            return await self.async_step_pair()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required("device_name"): cv.string,
                    vol.Optional("owner", default=""): cv.string,
                }
            ),
        )

    async def async_step_pair(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Create the entry and show the pairing link/QR code."""
        if user_input is not None:
            return self.async_create_entry(
                title=self._title,
                data={
                    ATTR_DEVICE_NAME: self._device_name,
                    ATTR_OWNER: self._owner,
                    ATTR_PAIR_TOKEN: self._token,
                },
            )
        return self.async_show_form(
            step_id="pair",
            description_placeholders={"pair_link": self._pair_link, "token": self._token},
        )

    @staticmethod
    def _unique_id(device_name: str, owner: str) -> str:
        return f"{device_name.lower()}|{owner.lower()}"

    @property
    def _title(self) -> str:
        return f"{self._device_name} ({self._owner})" if self._owner else self._device_name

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
