"""De sensoren van SimBright."""

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_time_change

from .const import CONF_ENOUGH_DAYS
from .entity import SimBrightEntity
from .simulator import SimBrightConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SimBrightConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Voeg de sensoren toe."""
    async_add_entities(
        [
            StatusSensor(entry, "status"),
            LearnedDaysSensor(entry, "learned_days"),
            NextActionSensor(entry, "next_action"),
            DevicesSensor(entry, "devices"),
        ]
    )


class StatusSensor(SimBrightEntity, SensorEntity):
    """Wat SimBright aan het doen is."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["learning", "ready", "simulating"]

    @property
    def native_value(self) -> str:
        """Geef de status."""
        if self.simulator.active:
            return "simulating"
        enough = (
            len(self.simulator.learner.learned_days()) >= self.simulator.options[CONF_ENOUGH_DAYS]
        )
        return "ready" if enough else "learning"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Geef wat nodig is om te begrijpen wat er gebeurt."""
        return {
            "based_on": [day.isoformat() for day in self.simulator.sources],
            "last_action": self.simulator.last_action,
            "failures": dict(self.simulator.failures),
        }


class LearnedDaysSensor(SimBrightEntity, SensorEntity):
    """Uit hoeveel dagen SimBright kan putten."""

    _attr_native_unit_of_measurement = UnitOfTime.DAYS
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    async def async_added_to_hass(self) -> None:
        """Tel opnieuw als er een woondag afgelopen is."""
        await super().async_added_to_hass()

        @callback
        def new_day(_now: datetime) -> None:
            self.simulator.notify()

        start = self.simulator.rules.day_start
        self.async_on_remove(
            async_track_time_change(self.hass, new_day, start.hour, start.minute, 10)
        )

    @property
    def native_value(self) -> int:
        """Geef het aantal bruikbare dagen."""
        return len(self.simulator.learner.learned_days())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Geef de dagen, en welke daarvan ongewoon waren."""
        days = self.simulator.learner.learned_days()
        free = self.simulator.rules.free_days
        return {
            "unusual_days": [day.day.isoformat() for day in days if day.typical < 0.2],
            "working_days": sum(day.day.weekday() not in free for day in days),
            "free_days": sum(day.day.weekday() in free for day in days),
        }


class DevicesSensor(SimBrightEntity, SensorEntity):
    """Hoeveel toestellen meedoen, en via welke keuze."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> int:
        """Geef het aantal."""
        return len(self.simulator.devices)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Geef per toestel de keuzes; leeg is één voor één gekozen."""
        return {"devices": dict(self.simulator.chosen.origin)}


class NextActionSensor(SimBrightEntity, SensorEntity):
    """Wanneer er weer iets schakelt."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self) -> datetime | None:
        """Geef het tijdstip."""
        upcoming = self.simulator.next_event()
        return upcoming[0] if upcoming else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Geef het toestel."""
        if not (upcoming := self.simulator.next_event()):
            return {}
        return {"entity_id": upcoming[1].entity_id, "on": upcoming[1].on}
