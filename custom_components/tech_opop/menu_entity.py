"""Base class for menu-backed Tech OPOP entities."""

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import assets
from .const import CONTROLLER, DOMAIN, MANUFACTURER, OPOP_DEFAULT_ENABLED_MENU_IDS, UDID
from .coordinator import TechCoordinator


def make_device_info(config_entry: ConfigEntry) -> DeviceInfo:
    """Build a DeviceInfo for the controller of the given config entry.

    The controller descriptor reported by the API (for example
    ``OPOP: ST-581v9 Premium 1.6.1 P01 (v.2.5.1)``) is split into the model and
    the firmware shown on the device page.
    """
    controller = config_entry.data[CONTROLLER]
    model, sw_version = _split_descriptor(str(controller.get("version", "")).strip())
    return DeviceInfo(
        identifiers={(DOMAIN, controller[UDID])},
        name=config_entry.title,
        manufacturer=MANUFACTURER,
        model=model,
        sw_version=sw_version or None,
    )


def _split_descriptor(descriptor: str) -> tuple[str | None, str]:
    """Split ``<model> (<firmware>)``; without the parenthesis it is all firmware."""
    model, separator, tail = descriptor.rpartition(" (")
    if not separator or not tail.endswith(")"):
        return None, descriptor
    return model.strip() or None, tail[:-1].strip()


class MenuEntity(CoordinatorEntity):
    """Shared base for all menu-backed entities (button, number, select, switch)."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        item: dict[str, Any],
        menu_key: str,
        coordinator: TechCoordinator,
        config_entry: ConfigEntry,
        group_names: dict[tuple[str, int], str],
    ) -> None:
        super().__init__(coordinator)
        self._config_entry = config_entry
        self._udid = config_entry.data[CONTROLLER][UDID]
        self._menu_key = menu_key
        self._item_id = item["id"]
        self._menu_type = item["menuType"]
        self._attr_unique_id = f"{self._udid}_menu_{menu_key}"
        self._name = assets.menu_entity_name(item, group_names)
        self._attr_device_info = make_device_info(config_entry)

    @property
    def suggested_object_id(self) -> str | None:
        name_slug = assets.slugify_name(self._name)
        menu_prefix = self._menu_type.lower()
        return f"{menu_prefix}_{self._item_id}_{name_slug}" if name_slug else f"{menu_prefix}_{self._item_id}"

    @property
    def name(self) -> str:
        return self._name

    @property
    def entity_registry_enabled_default(self) -> bool:
        return self._item_id in OPOP_DEFAULT_ENABLED_MENU_IDS

    def _update_from_item(self, item: dict[str, Any]) -> None:
        """Update entity state from menu item data - override in subclass."""

    @callback
    def _handle_coordinator_update(self, *args: Any) -> None:
        item = self.coordinator.data.get("menus", {}).get(self._menu_key)
        if item:
            self._update_from_item(item)
        self.async_write_ha_state()
