"""Instellen van SimBright via de interface."""

from __future__ import annotations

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
    AWAY_DOMAINS,
    CONF_AWAY_DELAY,
    CONF_AWAY_ENTITIES,
    CONF_AWAY_MATCH,
    CONF_BEDTIME,
    CONF_BRIGHTNESS,
    CONF_DAY_START,
    CONF_DEVICE_SETTINGS,
    CONF_DEVICES,
    CONF_ENOUGH_DAYS,
    CONF_FALLBACK,
    CONF_FOLLOW_SUN,
    CONF_FREE_DAYS,
    CONF_KEEP_DAYS,
    CONF_LINGER,
    CONF_MAX_ON,
    CONF_MEDIA,
    CONF_MIX,
    CONF_ON_ENTITY,
    CONF_ON_RETURN,
    CONF_ONLY_DARK,
    CONF_PERSONS,
    CONF_SOURCE,
    CONF_SPREAD,
    CONF_VARIATION,
    CONF_VOLUME,
    CONF_WAKE,
    CONF_WINDOW_END,
    CONF_WINDOW_START,
    DEFAULTS,
    DEVICE_DOMAINS,
    DOMAIN,
    MATCH_ALL,
    MATCH_ANY,
    RETURN_LEAVE,
    RETURN_OFF,
    SUN_ALWAYS,
    SUN_LEARN,
    SUN_NEVER,
    WEEKDAYS,
)

ON_DOMAINS = ["input_boolean", "remote", "scene", "script", "switch"]


def _number(low: int, high: int, unit: str | None = None) -> selector.NumberSelector:
    config = selector.NumberSelectorConfig(min=low, max=high, step=1, mode="box")
    if unit:
        config["unit_of_measurement"] = unit
    return selector.NumberSelector(config)


def _choice(key: str, options: list[str], multiple: bool = False) -> selector.SelectSelector:
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=options, translation_key=key, multiple=multiple, mode="list"
        )
    )


def _half_window(user_input: dict[str, Any]) -> bool:
    return bool(user_input.get(CONF_WINDOW_START)) is not bool(user_input.get(CONF_WINDOW_END))


class _Forms:
    """De schermen, gedeeld door eerste installatie en latere aanpassingen."""

    _options: dict[str, Any]

    def _value(self, key: str) -> Any:
        return self._options.get(key, DEFAULTS.get(key))

    def _required(self, key: str) -> vol.Required:
        return vol.Required(key, default=self._value(key))

    def _devices_form(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult | None:
        """Vraag wat meedoet. Geeft niets terug als het ingevuld is."""
        errors = {}
        if user_input is not None:
            chosen = user_input[CONF_DEVICES]
            sources = {*user_input.get(CONF_PERSONS, []), *user_input.get(CONF_AWAY_ENTITIES, [])}
            if not chosen:
                errors[CONF_DEVICES] = "no_devices"
            elif sources & set(chosen):
                errors[CONF_AWAY_ENTITIES] = "also_device"
            else:
                self._options |= {CONF_PERSONS: [], CONF_AWAY_ENTITIES: [], **user_input}
                own = self._options.get(CONF_DEVICE_SETTINGS, {})
                self._options[CONF_DEVICE_SETTINGS] = {e: own[e] for e in chosen if e in own}
                return None
        registry = er.async_get(self.hass)
        ours = [e.entity_id for e in registry.entities.values() if e.platform == DOMAIN]

        def entities(domains: list[str]) -> selector.EntitySelector:
            return selector.EntitySelector(
                selector.EntitySelectorConfig(domain=domains, multiple=True, exclude_entities=ours)
            )

        schema = vol.Schema(
            {
                vol.Required(CONF_DEVICES): entities(DEVICE_DOMAINS),
                vol.Optional(CONF_PERSONS): entities(["person", "device_tracker"]),
                vol.Optional(CONF_AWAY_ENTITIES): entities(AWAY_DOMAINS),
            }
        )
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, user_input or self._options),
            errors=errors,
        )

    def _behavior_form(self, user_input: dict[str, Any] | None) -> ConfigFlowResult | None:
        """Vraag hoe de simulatie zich gedraagt."""
        errors = {}
        if user_input is not None:
            if _half_window(user_input):
                errors[CONF_WINDOW_END] = "half_window"
            else:
                for key in (CONF_WINDOW_START, CONF_WINDOW_END):
                    self._options.pop(key, None)
                self._options |= user_input
                return None
        persons = self._options.get(CONF_PERSONS)
        indicators = self._options.get(CONF_AWAY_ENTITIES)
        fields: dict[Any, Any] = {}
        if persons and indicators:
            fields[self._required(CONF_AWAY_MATCH)] = _choice(
                CONF_AWAY_MATCH, [MATCH_ALL, MATCH_ANY]
            )
        if persons or indicators:
            fields[self._required(CONF_AWAY_DELAY)] = _number(0, 10080, "min")
        fields |= {
            self._required(CONF_ON_RETURN): _choice(CONF_ON_RETURN, [RETURN_OFF, RETURN_LEAVE]),
            self._required(CONF_LINGER): _number(0, 720, "min"),
            self._required(CONF_VARIATION): _number(0, 60, "min"),
            vol.Optional(CONF_WINDOW_START): selector.TimeSelector(),
            vol.Optional(CONF_WINDOW_END): selector.TimeSelector(),
            self._required(CONF_SPREAD): _number(0, 1800, "s"),
        }
        return self.async_show_form(
            step_id="behavior",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(fields), user_input or self._options
            ),
            errors=errors,
        )

    def _learning_form(self, user_input: dict[str, Any] | None) -> ConfigFlowResult | None:
        """Vraag hoe er geleerd wordt."""
        if user_input is not None:
            self._options |= user_input
            return None
        return self.async_show_form(
            step_id="learning",
            data_schema=vol.Schema(
                {
                    self._required(CONF_KEEP_DAYS): _number(7, 365, "d"),
                    self._required(CONF_ENOUGH_DAYS): _number(1, 60, "d"),
                    self._required(CONF_FREE_DAYS): _choice("weekday", WEEKDAYS, multiple=True),
                    self._required(CONF_MIX): selector.BooleanSelector(),
                    self._required(CONF_DAY_START): selector.TimeSelector(),
                    self._required(CONF_FALLBACK): selector.BooleanSelector(),
                    self._required(CONF_WAKE): selector.TimeSelector(),
                    self._required(CONF_BEDTIME): selector.TimeSelector(),
                }
            ),
        )


class SimBrightConfigFlow(_Forms, ConfigFlow, domain=DOMAIN):
    """Eerste installatie."""

    VERSION = 2

    def __init__(self) -> None:
        self._options = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> SimBrightOptionsFlow:
        """Geef het scherm voor aanpassingen."""
        return SimBrightOptionsFlow(config_entry)

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Vraag welke toestellen meedoen."""
        return self._devices_form("user", user_input) or await self.async_step_behavior()

    async def async_step_behavior(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Vraag hoe de simulatie zich gedraagt."""
        return self._behavior_form(user_input) or await self.async_step_learning()

    async def async_step_learning(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Vraag hoe er geleerd wordt."""
        return self._learning_form(user_input) or self.async_create_entry(
            title="SimBright", data={}, options=self._options
        )


class SimBrightOptionsFlow(_Forms, OptionsFlowWithReload):
    """Latere aanpassingen: elk scherm apart, en elk toestel apart."""

    def __init__(self, entry: ConfigEntry) -> None:
        self._options = dict(entry.options)
        self._chosen: list[str] = []

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Toon wat er aangepast kan worden."""
        return self.async_show_menu(
            step_id="init", menu_options=["devices", "behavior", "learning", "device"]
        )

    def _save(self) -> ConfigFlowResult:
        return self.async_create_entry(data=self._options)

    async def async_step_devices(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Vraag welke toestellen meedoen."""
        return self._devices_form("devices", user_input) or self._save()

    async def async_step_behavior(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Vraag hoe de simulatie zich gedraagt."""
        return self._behavior_form(user_input) or self._save()

    async def async_step_learning(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Vraag hoe er geleerd wordt."""
        return self._learning_form(user_input) or self._save()

    async def async_step_device(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Vraag voor welke toestellen iets anders geldt."""
        errors = {}
        if user_input is not None:
            chosen = user_input[CONF_DEVICES]
            if not chosen:
                errors[CONF_DEVICES] = "no_devices"
            elif len({e.partition(".")[0] for e in chosen}) > 1:
                errors[CONF_DEVICES] = "one_kind"
            else:
                self._chosen = chosen
                return await self.async_step_device_settings()
        return self.async_show_form(
            step_id="device",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(CONF_DEVICES): selector.EntitySelector(
                            selector.EntitySelectorConfig(
                                include_entities=self._options[CONF_DEVICES], multiple=True
                            )
                        )
                    }
                ),
                user_input or {},
            ),
            errors=errors,
        )

    def _device_schema(self) -> vol.Schema:
        domain = self._chosen[0].partition(".")[0]
        fields: dict[Any, Any] = {
            vol.Optional(CONF_WINDOW_START): selector.TimeSelector(),
            vol.Optional(CONF_WINDOW_END): selector.TimeSelector(),
            vol.Optional(CONF_VARIATION): _number(0, 60, "min"),
        }
        if domain != "cover":
            fields[vol.Optional(CONF_MAX_ON)] = _number(1, 1440, "min")
        if domain in ("light", "cover"):
            fields[vol.Required(CONF_FOLLOW_SUN, default=SUN_LEARN)] = _choice(
                CONF_FOLLOW_SUN, [SUN_LEARN, SUN_ALWAYS, SUN_NEVER]
            )
        if domain in ("light", "switch"):
            fields[vol.Required(CONF_ONLY_DARK, default=False)] = selector.BooleanSelector()
        if domain == "light":
            fields[vol.Optional(CONF_BRIGHTNESS)] = _number(1, 100, "%")
        if domain == "media_player":
            sources: list[str] = []
            for entity_id in self._chosen:
                if state := self.hass.states.get(entity_id):
                    sources += state.attributes.get("source_list") or []
            source: selector.Selector = selector.TextSelector()
            if sources:
                source = selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=list(dict.fromkeys(str(s) for s in sources)),
                        custom_value=True,
                        mode="dropdown",
                    )
                )
            fields |= {
                vol.Optional(CONF_MEDIA): selector.MediaSelector(),
                vol.Optional(CONF_SOURCE): source,
                vol.Optional(CONF_VOLUME): _number(0, 100, "%"),
                vol.Optional(CONF_ON_ENTITY): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain=ON_DOMAINS)
                ),
            }
        return vol.Schema(fields)

    async def async_step_device_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Vraag wat voor deze toestellen anders is."""
        errors = {}
        if user_input is not None:
            media = user_input.get(CONF_MEDIA) or {}
            if not media.get("media_content_id"):
                user_input.pop(CONF_MEDIA, None)
            elif media.get("entity_id") not in (None, *self._chosen):
                errors[CONF_MEDIA] = "other_player"
            if _half_window(user_input):
                errors[CONF_WINDOW_END] = "half_window"
            if not errors:
                own = {
                    key: value
                    for key, value in user_input.items()
                    if value not in (None, "", False, SUN_LEARN) or key == CONF_VARIATION
                }
                if user_input.get(CONF_VOLUME) == 0:
                    own[CONF_VOLUME] = 0
                settings = dict(self._options.get(CONF_DEVICE_SETTINGS, {}))
                for entity_id in self._chosen:
                    settings.pop(entity_id, None)
                    if own:
                        settings[entity_id] = own
                self._options[CONF_DEVICE_SETTINGS] = settings
                return self._save()
        known = user_input or self._options.get(CONF_DEVICE_SETTINGS, {}).get(self._chosen[0], {})
        names = [state.name if (state := self.hass.states.get(e)) else e for e in self._chosen]
        return self.async_show_form(
            step_id="device_settings",
            data_schema=self.add_suggested_values_to_schema(self._device_schema(), known),
            errors=errors,
            description_placeholders={"devices": ", ".join(names)},
        )
