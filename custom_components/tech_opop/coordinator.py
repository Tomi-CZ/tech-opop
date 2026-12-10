"""Tech DataUpdateCoordinator."""

import asyncio
import logging
from datetime import timedelta

from aiohttp import ClientSession

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError, ServiceValidationError
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import API_TIMEOUT, CONTROLLER, DOMAIN, SCAN_INTERVAL_DEFAULT, SCAN_INTERVAL_MIN, UDID
from .tech import Tech, TechDuringChangeError, TechError, TechLoginError

_LOGGER = logging.getLogger(__name__)

def sorted_curve_points(item: dict) -> list[dict]:
    """Return the points of a heating curve item ordered by outdoor temperature."""
    return sorted(item.get("params", {}).get("points", []), key=lambda p: p.get("position", 0))


# The boiler needs several seconds to apply a written value.
WRITE_REFRESH_DELAY = 10


class TechCoordinator(DataUpdateCoordinator):
    """Coordinate periodic refreshes from the Tech HTTP API."""

    config_entry: ConfigEntry

    def __init__(
        self, hass: HomeAssistant, session: ClientSession, user_id: str, token: str, config_entry: ConfigEntry | None = None
    ) -> None:
        """Initialise the coordinator."""
        interval = max(
            SCAN_INTERVAL_MIN,
            int(config_entry.options.get("scan_interval", SCAN_INTERVAL_DEFAULT) if config_entry else SCAN_INTERVAL_DEFAULT),
        )
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=timedelta(seconds=interval))
        self.api = Tech(session, user_id, token)
        self.write_locks: dict[str, asyncio.Lock] = {}
        self._cancel_delayed_refresh = None
        self.curve_drafts: dict[str, dict[int, int]] = {}

    async def _async_update_data(self) -> dict:
        """Fetch the latest module data."""
        _LOGGER.debug("Updating data for: %s", self.config_entry.data[CONTROLLER][CONF_NAME])
        try:
            async with asyncio.timeout(API_TIMEOUT):
                return await self.api.module_data(
                    self.config_entry.data[CONTROLLER][UDID],
                    options=self.config_entry.options,
                )
        except TechLoginError as err:
            raise ConfigEntryAuthFailed from err
        except TechError as err:
            if err.status_code == 401:
                raise ConfigEntryAuthFailed from err
            raise UpdateFailed(f"Error communicating with API: {err}") from err

    def apply_menu_value(self, menu_key: str, value: int) -> None:
        """Show a just-written menu value right away instead of waiting for the next poll."""
        item = (self.data or {}).get("menus", {}).get(menu_key)
        if item is None:
            return
        item.setdefault("params", {})["value"] = value
        self.async_set_updated_data(self.data)

    async def async_write_heating_curve(self, menu_key: str, values: list[int]) -> None:
        """Send all points of a heating curve in one request."""
        lock = self.write_locks.setdefault(menu_key, asyncio.Lock())
        async with lock:
            item = (self.data or {}).get("menus", {}).get(menu_key)
            if item is None:
                raise HomeAssistantError("The heating curve is no longer reported by the boiler")
            points = sorted_curve_points(item)
            if len(values) != len(points):
                raise ServiceValidationError(
                    f"The heating curve needs {len(points)} values"
                )
            low = item.get("params", {}).get("min", 20)
            high = item.get("params", {}).get("max", 70)
            if any(not low <= v <= high for v in values):
                raise ServiceValidationError(f"Each value must be between {low} and {high}")
            payload = {"heating_curve": [{"id": i, "value": v} for i, v in enumerate(values)]}
            try:
                await self.api.set_menu_value(
                    self.config_entry.data[CONTROLLER][UDID],
                    item["menuType"],
                    item["id"],
                    payload,
                )
            except TechDuringChangeError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="during_change"
                ) from err
            for point, new in zip(points, values, strict=True):
                point["value"] = new
            self.curve_drafts.pop(menu_key, None)
            self.async_set_updated_data(self.data)
        self.schedule_refresh()

    def schedule_refresh(self, delay: float = WRITE_REFRESH_DELAY) -> None:
        """Refresh a few seconds after a write, once the boiler has applied it."""
        if self._cancel_delayed_refresh:
            self._cancel_delayed_refresh()

        async def _refresh(_now) -> None:
            self._cancel_delayed_refresh = None
            await self.async_request_refresh()

        self._cancel_delayed_refresh = async_call_later(self.hass, delay, _refresh)

    async def async_shutdown(self) -> None:
        """Cancel a pending delayed refresh and shut the coordinator down."""
        if self._cancel_delayed_refresh:
            self._cancel_delayed_refresh()
            self._cancel_delayed_refresh = None
        await super().async_shutdown()
