"""The Tech OPOP integration."""

import logging
import re

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_TOKEN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from . import assets
from .const import CONTROLLER, DOMAIN, PLATFORMS, UDID, USER_ID
from .coordinator import TechCoordinator

_LOGGER = logging.getLogger(__name__)

# Entities of a tile or menu item the controller no longer reports are removed
# after this many successful polls in a row (about an hour at 300 s).
REMOVAL_MISSES = 12

_TILE_UNIQUE_ID = re.compile(r"^(\d+)_")

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the Tech OPOP integration (config entry only)."""
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Initialize Tech OPOP from a config entry."""
    hass.data.setdefault(DOMAIN, {})
    coordinator = TechCoordinator(
        hass,
        async_get_clientsession(hass),
        entry.data[USER_ID],
        entry.data[CONF_TOKEN],
        config_entry=entry,
    )
    hass.data[DOMAIN][entry.entry_id] = coordinator
    await coordinator.async_config_entry_first_refresh()
    await assets.load_subtitles(hass.config.language, coordinator.api)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    misses: dict[str, int] = {}

    def _watch_reported() -> None:
        _drop_unreported_entities(hass, entry, coordinator, misses)

    entry.async_on_unload(coordinator.async_add_listener(_watch_reported))
    return True


def _drop_unreported_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinator: TechCoordinator,
    misses: dict[str, int],
) -> None:
    """Remove entities of tiles and menu items missing from the API for a long time."""
    if not coordinator.last_update_success or not coordinator.data:
        return
    tiles = coordinator.data.get("tiles", {})
    menus = coordinator.data.get("menus", {})
    udid = entry.data[CONTROLLER][UDID]
    prefix = f"{udid}_"
    menu_prefix = f"{udid}_menu_"
    registry = er.async_get(hass)

    for reg_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
        uid = reg_entry.unique_id
        if not uid.startswith(prefix):
            continue
        if uid.startswith(menu_prefix):
            if not menus:
                continue
            reported = uid[len(menu_prefix):] in menus
        else:
            match = _TILE_UNIQUE_ID.match(uid[len(prefix):])
            if not match or not tiles:
                continue
            reported = int(match.group(1)) in tiles
        if reported:
            misses.pop(uid, None)
            continue
        misses[uid] = misses.get(uid, 0) + 1
        if misses[uid] >= REMOVAL_MISSES:
            _LOGGER.info("Removing %s: no longer reported by the controller", reg_entry.entity_id)
            misses.pop(uid, None)
            registry.async_remove(reg_entry.entity_id)



async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload the config entry when options change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id)
    return unload_ok
