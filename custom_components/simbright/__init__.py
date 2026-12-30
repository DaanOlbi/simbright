"""SimBright: leert hoe je huis gebruikt wordt en bootst dat na als je weg bent."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from .const import (
    CONF_DEVICE_SETTINGS,
    CONF_ONLY_DARK,
    DARK_NO,
    DARK_YES,
    DOMAIN,
    PLATFORMS,
    SERVICE_FORGET,
    SERVICE_PREVIEW,
)
from .habits import day_start, living_day, to_datetime
from .simulator import SimBrightConfigEntry, Simulator

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Registreer de actie."""

    def loaded() -> Simulator:
        entries = [
            entry
            for entry in hass.config_entries.async_entries(DOMAIN)
            if entry.state is ConfigEntryState.LOADED
        ]
        if not entries:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_loaded")
        return entries[0].runtime_data

    async def forget(call: ServiceCall) -> None:
        simulator = loaded()
        rules = simulator.rules
        start = day_start(call.data["date"], rules)
        end = day_start(call.data["date"] + timedelta(days=1), rules)
        simulator.learner.mark_simulated(start.timestamp(), end.timestamp())
        simulator.notify()

    async def preview(call: ServiceCall) -> dict[str, Any]:
        simulator = loaded()
        rules = simulator.rules
        day: date = call.data.get("date") or living_day(dt_util.utcnow(), rules) + timedelta(days=1)
        plan = simulator.make_plan(day)
        return {
            "date": plan.day.isoformat(),
            "based_on": [source.isoformat() for source in plan.sources],
            "events": [
                {
                    "at": to_datetime(event.at, plan.day, rules).isoformat(timespec="seconds"),
                    "entity_id": event.entity_id,
                    "on": event.on,
                }
                for event in plan.events
            ],
        }

    hass.services.async_register(
        DOMAIN, SERVICE_FORGET, forget, vol.Schema({vol.Required("date"): cv.date})
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_PREVIEW,
        preview,
        vol.Schema({vol.Optional("date"): cv.date}),
        supports_response=SupportsResponse.ONLY,
    )
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: SimBrightConfigEntry) -> bool:
    """Neem de instellingen van oudere versies over."""
    if entry.version > 3:
        return False
    if entry.version == 1:
        options = dict(entry.options)
        options[CONF_DEVICE_SETTINGS] = {
            entity_id: own for entity_id, own in options.pop("players", {}).items() if own
        }
        hass.config_entries.async_update_entry(entry, options=options, version=2)
    if entry.version == 2:
        options = dict(entry.options)
        options[CONF_DEVICE_SETTINGS] = {
            entity_id: {
                key: (DARK_YES if value else DARK_NO) if key == CONF_ONLY_DARK else value
                for key, value in own.items()
            }
            for entity_id, own in options.get(CONF_DEVICE_SETTINGS, {}).items()
        }
        hass.config_entries.async_update_entry(entry, options=options, version=3)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SimBrightConfigEntry) -> bool:
    """Start SimBright."""
    simulator = Simulator(hass, entry)
    await simulator.async_setup()
    entry.runtime_data = simulator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: SimBrightConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: SimBrightConfigEntry) -> bool:
    """Stop SimBright."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.async_unload()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: SimBrightConfigEntry) -> None:
    """Wis wat geleerd is."""
    await Simulator(hass, entry).async_remove_store()
