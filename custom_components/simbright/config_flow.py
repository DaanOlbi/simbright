"""Instellen van SimBright via de interface."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import selector

from .const import (
    CONF_AWAY_DELAY,
    CONF_BEDTIME,
    CONF_DEVICES,
    CONF_LINGER,
    CONF_MEDIA,
    CONF_ON_ENTITY,
    CONF_PERSONS,
    CONF_PLAYERS,
    CONF_SOURCE,
    CONF_VARIATION,
    CONF_VOLUME,
    CONF_WAKE,
    DEFAULT_AWAY_DELAY,
    DEFAULT_BEDTIME,
    DEFAULT_LINGER,
    DEFAULT_VARIATION,
    DEFAULT_WAKE,
    DEVICE_DOMAINS,
    DOMAIN,
)

ON_DOMAINS = ["input_boolean", "remote", "scene", "script", "switch"]


def _minutes(low: int, high: int) -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=low, max=high, step=1, unit_of_measurement="min", mode="box"
        )
    )


class _Steps:
    """De stappen, gedeeld door eerste installatie en latere aanpassingen."""

    _options: dict[str, Any]
    _players: list[str]

    def _own_entities(self) -> list[str]:
        registry = er.async_get(self.hass)
        return [e.entity_id for e in registry.entities.values() if e.platform == DOMAIN]

    async def _devices(self, step_id: str, user_input: dict[str, Any] | None) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            if user_input[CONF_DEVICES]:
                self._options |= {CONF_PERSONS: [], **user_input}
                return await self.async_step_behavior()
            errors[CONF_DEVICES] = "no_devices"
        schema = vol.Schema(
            {
                vol.Required(CONF_DEVICES): selector.EntitySelector(
                    selector.EntitySelectorConfig(
                        domain=DEVICE_DOMAINS,
                        multiple=True,
                        exclude_entities=self._own_entities(),
                    )
                ),
                vol.Optional(CONF_PERSONS): selector.EntitySelector(
                    selector.EntitySelectorConfig(
                        domain=["person", "device_tracker"], multiple=True
                    )
                ),
            }
        )
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, user_input or self._options),
            errors=errors,
        )

    async def async_step_behavior(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Vraag hoe de simulatie zich gedraagt."""
        if user_input is not None:
            self._options |= user_input
            old = self._options.get(CONF_PLAYERS, {})
            self._players = [
                e for e in self._options[CONF_DEVICES] if e.startswith("media_player.")
            ]
            self._options[CONF_PLAYERS] = {e: old[e] for e in self._players if e in old}
            return await self.async_step_player()

        def default(key: str, value: Any) -> Any:
            return self._options.get(key, value)

        fields: dict[Any, Any] = {}
        if self._options.get(CONF_PERSONS):
            fields[
                vol.Required(CONF_AWAY_DELAY, default=default(CONF_AWAY_DELAY, DEFAULT_AWAY_DELAY))
            ] = _minutes(0, 1440)
        fields |= {
            vol.Required(CONF_LINGER, default=default(CONF_LINGER, DEFAULT_LINGER)): _minutes(
                0, 240
            ),
            vol.Required(
                CONF_VARIATION, default=default(CONF_VARIATION, DEFAULT_VARIATION)
            ): _minutes(0, 30),
            vol.Required(CONF_WAKE, default=default(CONF_WAKE, DEFAULT_WAKE)): (
                selector.TimeSelector()
            ),
            vol.Required(CONF_BEDTIME, default=default(CONF_BEDTIME, DEFAULT_BEDTIME)): (
                selector.TimeSelector()
            ),
        }
        return self.async_show_form(step_id="behavior", data_schema=vol.Schema(fields))

    async def async_step_player(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Vraag per tv of speaker wat er moet spelen."""
        errors = {}
        if user_input is not None:
            entity_id = self._players[0]
            media = user_input.get(CONF_MEDIA) or {}
            if not media.get("media_content_id"):
                user_input.pop(CONF_MEDIA, None)
            elif media.get("entity_id") not in (None, entity_id):
                errors[CONF_MEDIA] = "other_player"
            if not errors:
                self._options[CONF_PLAYERS][entity_id] = user_input
                self._players.pop(0)
        if not self._players:
            return self._finish()

        entity_id = self._players[0]
        state = self.hass.states.get(entity_id)
        sources = list((state and state.attributes.get("source_list")) or [])
        source: selector.Selector = selector.TextSelector()
        if sources:
            source = selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[str(s) for s in sources], custom_value=True, mode="dropdown"
                )
            )
        schema = vol.Schema(
            {
                vol.Optional(CONF_MEDIA): selector.MediaSelector(),
                vol.Optional(CONF_SOURCE): source,
                vol.Optional(CONF_VOLUME): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0, max=100, step=1, unit_of_measurement="%", mode="slider"
                    )
                ),
                vol.Optional(CONF_ON_ENTITY): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain=ON_DOMAINS)
                ),
            }
        )
        known: Mapping[str, Any] = (
            user_input if errors and user_input else self._options[CONF_PLAYERS].get(entity_id, {})
        )
        return self.async_show_form(
            step_id="player",
            data_schema=self.add_suggested_values_to_schema(schema, known),
            errors=errors,
            description_placeholders={"player": state.name if state else entity_id},
        )


class SimBrightConfigFlow(_Steps, ConfigFlow, domain=DOMAIN):
    """Eerste installatie."""

    VERSION = 1

    def __init__(self) -> None:
        self._options = {}
        self._players = []

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> SimBrightOptionsFlow:
        """Geef het scherm voor aanpassingen."""
        return SimBrightOptionsFlow(config_entry)

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Vraag welke toestellen meedoen."""
        return await self._devices("user", user_input)

    def _finish(self) -> ConfigFlowResult:
        return self.async_create_entry(title="SimBright", data={}, options=self._options)


class SimBrightOptionsFlow(_Steps, OptionsFlowWithReload):
    """Latere aanpassingen."""

    def __init__(self, entry: ConfigEntry) -> None:
        self._options = dict(entry.options)
        self._players = []

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Vraag welke toestellen meedoen."""
        return await self._devices("init", user_input)

    def _finish(self) -> ConfigFlowResult:
        return self.async_create_entry(data=self._options)
