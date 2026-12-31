"""The delivery switch: HedgepigEats online or offline, for dashboards and automations. It follows the switch in the app."""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo

from . import ApplineConfigEntry
from .courier import Courier
from .entity import device_identifier


class CourierSwitch(SwitchEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "courier"
    _attr_icon = "mdi:moped"

    def __init__(self, entry_id: str, courier: Courier) -> None:
        self.courier = courier
        self._attr_unique_id = f"{entry_id}_courier"
        self._attr_device_info = DeviceInfo(identifiers={device_identifier(entry_id, "courier")}, name="HedgepigEats", model="Delivery",
                                            manufacturer="Appline", entry_type=DeviceEntryType.SERVICE)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.courier.listen(self.async_write_ha_state))

    @property
    def available(self) -> bool:
        return self.courier.ready

    @property
    def is_on(self) -> bool:
        return self.courier.on

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.courier.switch(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.courier.switch(False)


async def async_setup_entry(hass: HomeAssistant, entry: ApplineConfigEntry, async_add_entities) -> None:
    if entry.runtime_data.courier:
        async_add_entities([CourierSwitch(entry.entry_id, entry.runtime_data.courier)])
