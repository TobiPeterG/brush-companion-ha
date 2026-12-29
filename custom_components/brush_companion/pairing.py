"""Pure helpers for the pairing link and the pairing QR code.

No Home Assistant imports, so the unit tests can load this module on its own.
"""

from __future__ import annotations

import html
import secrets
from urllib.parse import quote

from .const import PAIR_LINK_SCHEME, PAIR_LINK_VERSION


def new_pair_token() -> str:
    """Return a fresh pairing token (the secret the app sends as X-Brush-Token)."""
    return secrets.token_urlsafe(32)


def pair_link(base_url: str, device_name: str, token: str) -> str:
    """Link the app reads from the QR code: HA base URL, device name and token."""
    return (
        f"{PAIR_LINK_SCHEME}://pair?v={PAIR_LINK_VERSION}"
        f"&url={quote(base_url, safe='')}"
        f"&name={quote(device_name, safe='')}"
        f"&token={quote(token, safe='')}"
    )


def pair_qr(link: str) -> str:
    """The pairing link as a Home Assistant <ha-qr-code> element (Markdown)."""
    return f'<ha-qr-code data="{html.escape(link, quote=True)}" scale="5"></ha-qr-code>'
