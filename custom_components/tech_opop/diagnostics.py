"""Diagnostics support for the Tech OPOP integration."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.redact import async_redact_data

from .const import (
    DOMAIN,
    MENU_PIN_MI_CALIBRATION,
    MENU_PIN_MS_FAN,
    MENU_PIN_MS_SERVICE,
)

TO_REDACT = {
    "token",
    "user_id",
    "username",
    "password",
    "udid",
    "email",
    "phoneNumber",
    "zipCode",
    MENU_PIN_MS_SERVICE,
    MENU_PIN_MI_CALIBRATION,
    MENU_PIN_MS_FAN,
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry with secrets removed."""
    coordinator = hass.data[DOMAIN][entry.entry_id]
    data = coordinator.data or {}
    return {
        "entry": {
            "title": entry.title,
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": async_redact_data(dict(entry.options), TO_REDACT),
        },
        "controller": {
            "last_update_success": coordinator.last_update_success,
            "zones": len(data.get("zones", {})),
            "tiles": len(data.get("tiles", {})),
            "menus": len(data.get("menus", {})),
        },
    }
