"""Platform for button entities backed by Tech menu dialogue parameters."""

import logging
from typing import Any

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.exceptions import HomeAssistantError
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import assets
from .const import (
    CONTROLLER,
    DOMAIN,
    MENU_ITEM_TYPE_DIALOGUE,
    MENU_ITEM_TYPE_HEATING_CURVE,
    UDID,
)
from .coordinator import TechCoordinator, sorted_curve_points
from .menu_entity import MenuEntity, make_device_info
from .tech import TechDuringChangeError

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Tech button entities from menu dialogue parameters."""
    coordinator: TechCoordinator = hass.data[DOMAIN][config_entry.entry_id]
    menus = coordinator.data.get("menus", {})
    group_names = assets.build_menu_group_names(menus)

    entities = [
        MenuButtonEntity(item, key, coordinator, config_entry, group_names)
        for key, item in menus.items()
        if item.get("type") == MENU_ITEM_TYPE_DIALOGUE
    ]
    entities.extend(
        HeatingCurveSendButton(item, key, coordinator, config_entry, group_names)
        for key, item in menus.items()
        if item.get("type") == MENU_ITEM_TYPE_HEATING_CURVE and item.get("access", False)
    )
    entities.append(RefreshButtonEntity(coordinator, config_entry))
    async_add_entities(entities, True)


class MenuButtonEntity(MenuEntity, ButtonEntity):
    """A dialogue menu parameter exposed as a Home Assistant button."""

    def __init__(
        self,
        item: dict[str, Any],
        menu_key: str,
        coordinator: TechCoordinator,
        config_entry: ConfigEntry,
        group_names: dict[tuple[str, int], str],
    ) -> None:
        super().__init__(item, menu_key, coordinator, config_entry, group_names)
        self._update_from_item(item)

    def _update_from_item(self, item: dict[str, Any]) -> None:
        self._attr_available = item.get("access", False)
        self._dialogue_type = item.get("params", {}).get("type", 0)

    def _dialogue_confirm_value(self) -> int:
        """Return the correct confirmation value for this dialogue type.

        type 0: OK dialog -> value 2
        type 1: YES/NO dialog -> value 1 (YES)
        type 2: info/cancel -> value 3
        """
        return {0: 2, 1: 1, 2: 3}.get(self._dialogue_type, 2)

    async def async_press(self) -> None:
        """Trigger the dialogue action."""
        try:
            await self.coordinator.api.set_menu_value(
                self._udid, self._menu_type, self._item_id,
                {"type": self._dialogue_type, "value": self._dialogue_confirm_value()},
            )
        except TechDuringChangeError:
            raise HomeAssistantError(
                translation_domain="tech_opop", translation_key="during_change"
            )
        await self.coordinator.async_request_refresh()


class HeatingCurveSendButton(MenuEntity, ButtonEntity):
    """Send the edited heating curve points to the boiler in one request."""

    _attr_translation_key = "send_heating_curve"

    def __init__(
        self,
        item: dict[str, Any],
        menu_key: str,
        coordinator: TechCoordinator,
        config_entry: ConfigEntry,
        group_names: dict[tuple[str, int], str],
    ) -> None:
        super().__init__(item, menu_key, coordinator, config_entry, group_names)
        self._attr_unique_id = f"{self._attr_unique_id}_send"
        self._attr_translation_placeholders = {"curve": self._name}

    @property
    def name(self) -> str | None:
        # Use the translated name, not the menu item label of the base class.
        return super(MenuEntity, self).name

    @property
    def suggested_object_id(self) -> str | None:
        return f"{super().suggested_object_id}_send"

    @property
    def entity_registry_enabled_default(self) -> bool:
        return False

    async def async_press(self) -> None:
        """Send the curve: edited points replace the boiler values."""
        item = self.coordinator.data.get("menus", {}).get(self._menu_key, {})
        drafts = self.coordinator.curve_drafts.get(self._menu_key, {})
        if not drafts:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="no_pending_curve"
            )
        values = [
            drafts.get(i, int(point.get("value", 0)))
            for i, point in enumerate(sorted_curve_points(item))
        ]
        await self.coordinator.async_write_heating_curve(self._menu_key, values)


class RefreshButtonEntity(CoordinatorEntity, ButtonEntity):
    """A button that triggers an immediate coordinator data refresh."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "refresh"

    def __init__(self, coordinator: TechCoordinator, config_entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        udid = config_entry.data[CONTROLLER][UDID]
        self._udid = udid
        self._config_entry = config_entry
        self._attr_unique_id = f"{udid}_refresh"
        self._attr_device_info = make_device_info(config_entry)

    @property
    def suggested_object_id(self) -> str | None:
        return f"{self._config_entry.title}_refresh"

    async def async_press(self) -> None:
        """Trigger an immediate data refresh."""
        await self.coordinator.async_request_refresh()
