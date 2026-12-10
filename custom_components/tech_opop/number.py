"""Platform for number entities backed by Tech menu parameters."""

import logging
from typing import Any

import voluptuous as vol

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.exceptions import HomeAssistantError
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_platform
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import assets
from .const import (
    DOMAIN,
    MENU_ITEM_TYPE_HEATING_CURVE,
    MENU_ITEM_TYPE_UNIVERSAL_VALUE,
    MENU_ITEM_TYPE_VALUE,
    VALUE_FORMAT_TENTH,
)
from .coordinator import TechCoordinator, sorted_curve_points
from .menu_entity import MenuEntity
from .tech import TechDuringChangeError

_LOGGER = logging.getLogger(__name__)

CURVE_FIELDS = ("temp_m20", "temp_m10", "temp_0", "temp_p10")
SERVICE_SET_HEATING_CURVE = "set_heating_curve"

_EDITABLE_TYPES = MENU_ITEM_TYPE_VALUE | {MENU_ITEM_TYPE_UNIVERSAL_VALUE}


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Tech number entities from menu parameters."""
    coordinator: TechCoordinator = hass.data[DOMAIN][config_entry.entry_id]
    menus = coordinator.data.get("menus", {})
    group_names = assets.build_menu_group_names(menus)

    entities = [
        MenuNumberEntity(item, key, coordinator, config_entry, group_names)
        for key, item in menus.items()
        if item.get("type") in _EDITABLE_TYPES
        and item.get("access", False)
    ]
    for key, item in menus.items():
        if item.get("type") == MENU_ITEM_TYPE_HEATING_CURVE and item.get("access", False):
            entities.extend(
                HeatingCurvePointEntity(item, key, coordinator, config_entry, group_names, index)
                for index in range(len(item.get("params", {}).get("points", [])))
            )
    async_add_entities(entities, True)

    entity_platform.async_get_current_platform().async_register_entity_service(
        SERVICE_SET_HEATING_CURVE,
        {vol.Required(field): vol.Coerce(int) for field in CURVE_FIELDS},
        "async_set_heating_curve",
    )


class MenuNumberEntity(MenuEntity, NumberEntity):
    """A numeric menu parameter exposed as a Home Assistant number."""

    _attr_mode = NumberMode.BOX

    def __init__(
        self,
        item: dict[str, Any],
        menu_key: str,
        coordinator: TechCoordinator,
        config_entry: ConfigEntry,
        group_names: dict[tuple[str, int], str],
    ) -> None:
        """Initialise a menu number entity."""
        super().__init__(item, menu_key, coordinator, config_entry, group_names)
        self._update_from_item(item)

    def _update_from_item(self, item: dict[str, Any]) -> None:
        params = item.get("params", {})
        self._format = params.get("format", 1)
        unit_txt_id = params.get("txtId", 0)
        self._attr_native_unit_of_measurement = (
            assets.get_text(unit_txt_id) if unit_txt_id else None
        )
        raw = params.get("value", 0)
        raw_min = params.get("min", 0)
        raw_max = params.get("max", 100)
        step = params.get("jump", 1)
        if self._format == VALUE_FORMAT_TENTH:
            self._attr_native_value = raw / 10.0
            self._attr_native_min_value = raw_min / 10.0
            self._attr_native_max_value = raw_max / 10.0
            self._attr_native_step = step / 10.0
        else:
            self._attr_native_value = float(raw)
            self._attr_native_min_value = float(raw_min)
            self._attr_native_max_value = float(raw_max)
            self._attr_native_step = float(step)

    async def async_set_native_value(self, value: float) -> None:
        """Set the menu parameter to the requested value."""
        api_value = int(value * 10) if self._format == VALUE_FORMAT_TENTH else int(value)
        try:
            await self.coordinator.api.set_menu_value(
                self._udid, self._menu_type, self._item_id, {"value": api_value}
            )
        except TechDuringChangeError:
            raise HomeAssistantError(
                translation_domain="tech_opop", translation_key="during_change"
            )
        self.coordinator.apply_menu_value(self._menu_key, api_value)
        self.coordinator.schedule_refresh()


class HeatingCurvePointEntity(MenuEntity, NumberEntity):
    """One point of a heating curve: set temperature for one outdoor temperature.

    A change is only kept as a draft in Home Assistant. The whole curve is sent
    to the boiler at once by the curve's send button or by the
    ``set_heating_curve`` action, because the API accepts only all points
    together.
    """

    _attr_mode = NumberMode.BOX
    _attr_native_step = 1.0
    _attr_native_unit_of_measurement = "°C"

    def __init__(
        self,
        item: dict[str, Any],
        menu_key: str,
        coordinator: TechCoordinator,
        config_entry: ConfigEntry,
        group_names: dict[tuple[str, int], str],
        index: int,
    ) -> None:
        """Initialise one heating curve point entity."""
        self._index = index
        super().__init__(item, menu_key, coordinator, config_entry, group_names)
        position = sorted_curve_points(item)[index].get("position", 0)
        self._name = f"{self._name} ({position:+d} °C)".replace("(+0 ", "(0 ")
        self._attr_unique_id = f"{self._attr_unique_id}_{index}"
        self._update_from_item(item)

    @property
    def suggested_object_id(self) -> str | None:
        return f"{super().suggested_object_id}_{self._index}"

    @property
    def entity_registry_enabled_default(self) -> bool:
        return False

    def _update_from_item(self, item: dict[str, Any]) -> None:
        params = item.get("params", {})
        points = sorted_curve_points(item)
        if self._index >= len(points):
            return
        device_value = int(points[self._index].get("value", 0))
        drafts = self.coordinator.curve_drafts.get(self._menu_key, {})
        if drafts.get(self._index) == device_value:
            drafts.pop(self._index)
        pending = self._index in drafts
        self._attr_native_value = float(drafts[self._index] if pending else device_value)
        self._attr_native_min_value = float(params.get("min", 20))
        self._attr_native_max_value = float(params.get("max", 70))
        self._attr_extra_state_attributes = {
            "pending": pending,
            "boiler_value": device_value,
        }

    async def async_set_native_value(self, value: float) -> None:
        """Keep the value as a draft until the curve is sent."""
        item = self.coordinator.data.get("menus", {}).get(self._menu_key, {})
        self.coordinator.curve_drafts.setdefault(self._menu_key, {})[self._index] = int(value)
        self._update_from_item(item)
        self.async_write_ha_state()

    async def async_set_heating_curve(self, **kwargs: int) -> None:
        """Set all points of the curve at once (entity action)."""
        await self.coordinator.async_write_heating_curve(
            self._menu_key, [kwargs[key] for key in CURVE_FIELDS]
        )
