"""Gemeenschappelijke basis van de entiteiten."""

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .simulator import SimBrightConfigEntry


class SimBrightEntity(Entity):
    """Een entiteit van SimBright."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: SimBrightConfigEntry, key: str) -> None:
        self.simulator = entry.runtime_data
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="SimBright",
            manufacturer="Olbright",
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        """Volg de simulator."""
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self.simulator.signal, self.async_write_ha_state)
        )
