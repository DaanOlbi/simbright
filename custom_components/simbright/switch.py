"""De schakelaars van SimBright."""

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import SimBrightEntity
from .simulator import SimBrightConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SimBrightConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Voeg de schakelaars toe."""
    entities: list[SimBrightEntity] = [SimulationSwitch(entry, "simulation")]
    if entry.runtime_data.sources_of_presence:
        entities.append(AutoSwitch(entry, "auto_start"))
    async_add_entities(entities)


class SimulationSwitch(SimBrightEntity, SwitchEntity):
    """Start en stopt de simulatie."""

    @property
    def is_on(self) -> bool:
        """Loopt de simulatie?"""
        return self.simulator.active

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Start."""
        self.simulator.start()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Stop."""
        self.simulator.stop(by_user=True)


class AutoSwitch(SimBrightEntity, SwitchEntity):
    """Laat de simulatie vanzelf starten als iedereen weg is."""

    _attr_entity_category = EntityCategory.CONFIG

    @property
    def is_on(self) -> bool:
        """Staat automatisch starten aan?"""
        return self.simulator.auto

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Zet aan."""
        self.simulator.set_auto(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Zet uit."""
        self.simulator.set_auto(False)
