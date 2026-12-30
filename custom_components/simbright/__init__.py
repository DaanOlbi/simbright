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

from .const import DOMAIN, PLATFORMS, SERVICE_PREVIEW
from .habits import living_day, to_datetime
from .simulator import SimBrightConfigEntry, Simulator

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Registreer de actie."""

    async def preview(call: ServiceCall) -> dict[str, Any]:
        entries = [
            entry
            for entry in hass.config_entries.async_entries(DOMAIN)
            if entry.state is ConfigEntryState.LOADED
        ]
        if not entries:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_loaded")
        tz = dt_util.get_default_time_zone()
        day: date = call.data.get("date") or living_day(dt_util.utcnow(), tz) + timedelta(days=1)
        plan = entries[0].runtime_data.make_plan(day)
        return {
            "date": plan.day.isoformat(),
            "based_on": [source.isoformat() for source in plan.sources],
            "events": [
                {
                    "at": to_datetime(event.at, plan.day, tz).isoformat(timespec="seconds"),
                    "entity_id": event.entity_id,
                    "on": event.on,
                }
                for event in plan.events
            ],
        }

    hass.services.async_register(
        DOMAIN,
        SERVICE_PREVIEW,
        preview,
        vol.Schema({vol.Optional("date"): cv.date}),
        supports_response=SupportsResponse.ONLY,
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SimBrightConfigEntry) -> bool:
    """Start SimBright."""
    simulator = Simulator(hass, entry)
    await simulator.async_setup()
    entry.runtime_data = simulator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SimBrightConfigEntry) -> bool:
    """Stop SimBright."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.async_unload()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: SimBrightConfigEntry) -> None:
    """Wis wat geleerd is."""
    await Simulator(hass, entry).async_remove_store()
