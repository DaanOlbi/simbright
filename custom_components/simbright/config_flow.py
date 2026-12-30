"""Instellen van SimBright via de interface."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryData,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
from homeassistant.helpers import label_registry as lr
from homeassistant.helpers import selector
from homeassistant.helpers.translation import async_get_translations

from .const import (
    AWAY_DOMAINS,
    CONF_AREAS,
    CONF_AWAY_DELAY,
    CONF_AWAY_ENTITIES,
    CONF_AWAY_MATCH,
    CONF_BEDTIME,
    CONF_BRIGHTNESS,
    CONF_DAY_START,
    CONF_DEVICE_SETTINGS,
    CONF_DEVICES,
    CONF_ENOUGH_DAYS,
    CONF_EXCLUDE,
    CONF_FALLBACK,
    CONF_FLOORS,
    CONF_FOLLOW_SUN,
    CONF_FREE_DAYS,
    CONF_GROUPS,
    CONF_KEEP_DAYS,
    CONF_LABELS,
    CONF_LINGER,
    CONF_MAX_ON,
    CONF_MEDIA,
    CONF_MIX,
    CONF_NAME,
    CONF_ON_ENTITY,
    CONF_ON_RETURN,
    CONF_ONLY_DARK,
    CONF_PERSONS,
    CONF_SETTINGS,
    CONF_SOURCE,
    CONF_SPREAD,
    CONF_TYPES,
    CONF_VARIATION,
    CONF_VOLUME,
    CONF_WAKE,
    CONF_WINDOW_END,
    CONF_WINDOW_START,
    DARK_NO,
    DARK_YES,
    DEFAULTS,
    DEVICE_DOMAINS,
    DEVICE_TYPES,
    DOMAIN,
    MATCH_ALL,
    MATCH_ANY,
    RETURN_LEAVE,
    RETURN_OFF,
    SUBENTRY_SELECTION,
    SUN_ALWAYS,
    SUN_LEARN,
    SUN_NEVER,
    WEEKDAYS,
)
from .selection import (
    SETTINGS_BY_DOMAIN,
    domain_of,
    has_criteria,
    match,
    reserved_entities,
    resolve,
)

ON_DOMAINS = ["input_boolean", "remote", "scene", "script", "switch"]


def _number(low: int, high: int, unit: str | None = None) -> selector.NumberSelector:
    config = selector.NumberSelectorConfig(min=low, max=high, step=1, mode="box")
    if unit:
        config["unit_of_measurement"] = unit
    return selector.NumberSelector(config)


def _choice(
    key: str, options: list[str], multiple: bool = False, mode: str = "list"
) -> selector.SelectSelector:
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=options, translation_key=key, multiple=multiple, mode=mode
        )
    )


def _half_window(user_input: dict[str, Any]) -> bool:
    return bool(user_input.get(CONF_WINDOW_START)) is not bool(user_input.get(CONF_WINDOW_END))


CRITERIA = (CONF_TYPES, CONF_AREAS, CONF_FLOORS, CONF_LABELS, CONF_GROUPS)


def _criteria_fields() -> dict[Any, Any]:
    return {
        vol.Optional(CONF_TYPES): _choice("device_type", DEVICE_TYPES, multiple=True),
        vol.Optional(CONF_AREAS): selector.AreaSelector(selector.AreaSelectorConfig(multiple=True)),
        vol.Optional(CONF_FLOORS): selector.FloorSelector(
            selector.FloorSelectorConfig(multiple=True)
        ),
        vol.Optional(CONF_LABELS): selector.LabelSelector(
            selector.LabelSelectorConfig(multiple=True)
        ),
        vol.Optional(CONF_GROUPS): selector.EntitySelector(
            selector.EntitySelectorConfig(
                filter=[
                    {"domain": "group"},
                    {"integration": "group", "domain": DEVICE_DOMAINS},
                ],
                multiple=True,
            )
        ),
    }


def _names(hass: HomeAssistant, entity_ids: list[str], most: int = 40) -> str:
    names = [state.name if (state := hass.states.get(e)) else e for e in entity_ids]
    rest = len(names) - most
    return ", ".join(names[:most]) + (f" … (+{rest})" if rest > 0 else "")


async def _title(hass: HomeAssistant, selection: dict[str, Any]) -> str:
    """Geef de gekozen naam, of maak er een van wat er gekozen is."""
    if name := selection.get(CONF_NAME):
        return name
    texts = await async_get_translations(hass, hass.config.language, "selector", {DOMAIN})
    prefix = f"component.{DOMAIN}.selector.device_type.options."
    areas, floors, labels = ar.async_get(hass), fr.async_get(hass), lr.async_get(hass)
    parts = [
        [texts.get(prefix + kind, kind) for kind in selection.get(CONF_TYPES, [])],
        [a.name for i in selection.get(CONF_AREAS, []) if (a := areas.async_get_area(i))],
        [f.name for i in selection.get(CONF_FLOORS, []) if (f := floors.async_get_floor(i))],
        [x.name for i in selection.get(CONF_LABELS, []) if (x := labels.async_get_label(i))],
        [_names(hass, selection.get(CONF_GROUPS, []))],
    ]
    return " · ".join(", ".join(part) for part in parts if any(part)) or "SimBright"


def _settings_schema(hass: HomeAssistant, entity_ids: list[str]) -> vol.Schema:
    """Geef de velden die voor minstens één van deze toestellen zin hebben."""
    domains = {domain_of(e) for e in entity_ids}
    keys = set().union(*(SETTINGS_BY_DOMAIN[domain] for domain in domains))
    source: selector.Selector = selector.TextSelector()
    sources: list[str] = []
    for entity_id in entity_ids:
        if domain_of(entity_id) == "media_player" and (state := hass.states.get(entity_id)):
            sources += state.attributes.get("source_list") or []
    if sources:
        source = selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=list(dict.fromkeys(str(s) for s in sources)),
                custom_value=True,
                mode="dropdown",
            )
        )
    fields: dict[Any, Any] = {
        vol.Optional(CONF_WINDOW_START): selector.TimeSelector(),
        vol.Optional(CONF_WINDOW_END): selector.TimeSelector(),
        vol.Optional(CONF_VARIATION): _number(0, 60, "min"),
        vol.Optional(CONF_MAX_ON): _number(1, 1440, "min"),
        vol.Optional(CONF_FOLLOW_SUN): _choice(
            CONF_FOLLOW_SUN, [SUN_LEARN, SUN_ALWAYS, SUN_NEVER], mode="dropdown"
        ),
        vol.Optional(CONF_ONLY_DARK): _choice(CONF_ONLY_DARK, [DARK_YES, DARK_NO], mode="dropdown"),
        vol.Optional(CONF_BRIGHTNESS): _number(1, 100, "%"),
        vol.Optional(CONF_MEDIA): selector.MediaSelector(),
        vol.Optional(CONF_SOURCE): source,
        vol.Optional(CONF_VOLUME): _number(0, 100, "%"),
        vol.Optional(CONF_ON_ENTITY): selector.EntitySelector(
            selector.EntitySelectorConfig(domain=ON_DOMAINS)
        ),
    }
    return vol.Schema({key: field for key, field in fields.items() if key.schema in keys})


def _read_settings(
    user_input: dict[str, Any], entity_ids: list[str]
) -> tuple[dict[str, Any], dict[str, str]]:
    """Houd enkel over wat ingevuld is, en geef de fouten."""
    errors = {}
    own = {key: value for key, value in user_input.items() if value not in (None, "")}
    media = own.get(CONF_MEDIA) or {}
    if not media.get("media_content_id"):
        own.pop(CONF_MEDIA, None)
    elif media.get("entity_id") not in (None, *entity_ids):
        errors[CONF_MEDIA] = "other_player"
    if _half_window(own):
        errors[CONF_WINDOW_END] = "half_window"
    return own, errors


class _Forms:
    """De schermen, gedeeld door eerste installatie en latere aanpassingen."""

    _options: dict[str, Any]
    _first_selection: dict[str, Any]

    def _value(self, key: str) -> Any:
        return self._options.get(key, DEFAULTS.get(key))

    def _required(self, key: str) -> vol.Required:
        return vol.Required(key, default=self._value(key))

    def _devices_form(
        self, step_id: str, user_input: dict[str, Any] | None, first: bool
    ) -> ConfigFlowResult | None:
        """Vraag wat meedoet. Geeft niets terug als het ingevuld is."""
        errors = {}
        if user_input is not None:
            chosen = user_input.get(CONF_DEVICES, [])
            criteria = {key: user_input[key] for key in CRITERIA if user_input.get(key)}
            presence = {CONF_PERSONS: [], CONF_AWAY_ENTITIES: []}
            presence |= {key: user_input[key] for key in presence if key in user_input}
            if set(reserved_entities(presence)) & set(chosen):
                errors[CONF_AWAY_ENTITIES] = "also_device"
            elif criteria and not match(self.hass, criteria, reserved_entities(presence)):
                errors["base"] = "nothing_matched"
            elif first and not chosen and not criteria:
                errors["base"] = "no_devices"
            else:
                self._first_selection = criteria
                self._options |= {**presence, CONF_DEVICES: chosen}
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
                **(_criteria_fields() if first else {}),
                vol.Optional(CONF_DEVICES): entities(DEVICE_DOMAINS),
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

    VERSION = 3

    def __init__(self) -> None:
        self._options = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> SimBrightOptionsFlow:
        """Geef het scherm voor aanpassingen."""
        return SimBrightOptionsFlow(config_entry)

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Geef de knop om een keuze toe te voegen."""
        return {SUBENTRY_SELECTION: SelectionFlow}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Vraag welke toestellen meedoen."""
        return (
            self._devices_form("user", user_input, first=True) or await self.async_step_behavior()
        )

    async def async_step_behavior(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Vraag hoe de simulatie zich gedraagt."""
        return self._behavior_form(user_input) or await self.async_step_learning()

    async def async_step_learning(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Vraag hoe er geleerd wordt."""
        if form := self._learning_form(user_input):
            return form
        subentries: list[ConfigSubentryData] = []
        if self._first_selection:
            subentries.append(
                {
                    "data": self._first_selection,
                    "subentry_type": SUBENTRY_SELECTION,
                    "title": await _title(self.hass, self._first_selection),
                    "unique_id": None,
                }
            )
        return self.async_create_entry(
            title="SimBright", data={}, options=self._options, subentries=subentries
        )


class SimBrightOptionsFlow(_Forms, OptionsFlow):
    """Latere aanpassingen: elk scherm apart, en elk toestel apart."""

    def __init__(self, entry: ConfigEntry) -> None:
        self._options = dict(entry.options)
        self._chosen: list[str] = []

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Toon wat er aangepast kan worden."""
        menu = ["devices", "behavior", "learning"]
        if self._options.get(CONF_DEVICES):
            menu.append("device")
        return self.async_show_menu(step_id="init", menu_options=menu)

    def _save(self) -> ConfigFlowResult:
        return self.async_create_entry(data=self._options)

    async def async_step_devices(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Vraag welke toestellen meedoen."""
        return self._devices_form("devices", user_input, first=False) or self._save()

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

    async def async_step_device_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Vraag wat voor deze toestellen anders is."""
        settings = dict(self._options.get(CONF_DEVICE_SETTINGS, {}))
        errors: dict[str, str] = {}
        if user_input is not None:
            own, errors = _read_settings(user_input, self._chosen)
            if not errors:
                self._options[CONF_DEVICE_SETTINGS] = _with_own(settings, self._chosen, own)
                return self._save()
        return self.async_show_form(
            step_id="device_settings",
            data_schema=self.add_suggested_values_to_schema(
                _settings_schema(self.hass, self._chosen),
                user_input or settings.get(self._chosen[0], {}),
            ),
            errors=errors,
            description_placeholders={"devices": _names(self.hass, self._chosen)},
        )


def _with_own(
    settings: dict[str, Any], entity_ids: list[str], own: dict[str, Any]
) -> dict[str, Any]:
    """Geef deze toestellen eigen instellingen, of haal ze weg als alles leeg is."""
    kept = {key: value for key, value in settings.items() if key not in entity_ids}
    return kept | (dict.fromkeys(entity_ids, own) if own else {})


class SelectionFlow(ConfigSubentryFlow):
    """Eén keuze: wat erbij hoort, wat niet, en wat er anders is."""

    def __init__(self) -> None:
        self._selection: dict[str, Any] = {}
        self._chosen: list[str] = []

    @property
    def _new(self) -> bool:
        return self.source == "user"

    def _matched(self) -> list[str]:
        return match(self.hass, self._selection, reserved_entities(self._get_entry().options))

    def _taking_part(self) -> list[str]:
        """Geef wat meedoet via deze keuze, zonder de uitzonderingen."""
        chosen = resolve(self.hass, self._presence(), [("", self._selection)])
        return list(chosen.settings)

    def _presence(self) -> dict[str, Any]:
        options = self._get_entry().options
        return {key: options.get(key, []) for key in (CONF_PERSONS, CONF_AWAY_ENTITIES)}

    async def _save(self) -> SubentryFlowResult:
        title = await _title(self.hass, self._selection)
        if self._new:
            return self.async_create_entry(title=title, data=self._selection)
        return self.async_update_and_abort(
            self._get_entry(),
            self._get_reconfigure_subentry(),
            title=title,
            data=self._selection,
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Begin met een nieuwe keuze."""
        return await self.async_step_criteria()

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Toon wat er aangepast kan worden."""
        self._selection = dict(self._get_reconfigure_subentry().data)
        return self.async_show_menu(
            step_id="reconfigure", menu_options=["criteria", "exceptions", "settings", "device"]
        )

    async def async_step_criteria(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Vraag welke toestellen erbij horen."""
        errors = {}
        if user_input is not None:
            before = self._selection
            kept = {k: v for k, v in before.items() if k not in (*CRITERIA, CONF_NAME)}
            self._selection = kept | {key: value for key, value in user_input.items() if value}
            if not has_criteria(self._selection):
                errors["base"] = "no_criteria"
            elif not self._matched():
                errors["base"] = "nothing_matched"
            elif self._new:
                return await self.async_step_exceptions()
            else:
                return await self._save()
            self._selection = before
        return self.async_show_form(
            step_id="criteria",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {vol.Optional(CONF_NAME): selector.TextSelector(), **_criteria_fields()}
                ),
                user_input or self._selection,
            ),
            errors=errors,
        )

    async def async_step_exceptions(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Toon wat gevonden is en vraag wat niet mag meedoen."""
        errors = {}
        matched = self._matched()
        if user_input is not None:
            without = user_input.get(CONF_EXCLUDE, [])
            if set(without) >= set(matched):
                errors["base"] = "nothing_left"
            else:
                self._selection[CONF_EXCLUDE] = without
                return await (self.async_step_settings() if self._new else self._save())
        known = [e for e in self._selection.get(CONF_EXCLUDE, []) if e in matched]
        return self.async_show_form(
            step_id="exceptions",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Optional(CONF_EXCLUDE): selector.EntitySelector(
                            selector.EntitySelectorConfig(include_entities=matched, multiple=True)
                        )
                    }
                ),
                user_input or {CONF_EXCLUDE: known},
            ),
            errors=errors,
            description_placeholders={
                "count": str(len(matched)),
                "devices": _names(self.hass, matched),
            },
        )

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Vraag wat voor deze hele keuze anders is."""
        errors: dict[str, str] = {}
        taking_part = self._taking_part()
        if user_input is not None:
            own, errors = _read_settings(user_input, taking_part)
            if not errors:
                self._selection[CONF_SETTINGS] = own
                return await self._save()
        return self.async_show_form(
            step_id="settings",
            data_schema=self.add_suggested_values_to_schema(
                _settings_schema(self.hass, taking_part),
                user_input or self._selection.get(CONF_SETTINGS, {}),
            ),
            errors=errors,
            description_placeholders={"devices": _names(self.hass, taking_part)},
        )

    async def async_step_device(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Vraag welke toestellen binnen deze keuze iets anders krijgen."""
        errors = {}
        if user_input is not None:
            if user_input[CONF_DEVICES]:
                self._chosen = user_input[CONF_DEVICES]
                return await self.async_step_device_settings()
            errors[CONF_DEVICES] = "no_devices"
        special = self._selection.get(CONF_DEVICE_SETTINGS, {})
        return self.async_show_form(
            step_id="device",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_DEVICES): selector.EntitySelector(
                        selector.EntitySelectorConfig(
                            include_entities=self._taking_part(), multiple=True
                        )
                    )
                }
            ),
            errors=errors,
            description_placeholders={"special": _names(self.hass, list(special)) or "-"},
        )

    async def async_step_device_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Vraag wat voor deze toestellen anders is."""
        settings = dict(self._selection.get(CONF_DEVICE_SETTINGS, {}))
        errors: dict[str, str] = {}
        if user_input is not None:
            own, errors = _read_settings(user_input, self._chosen)
            if not errors:
                self._selection[CONF_DEVICE_SETTINGS] = _with_own(settings, self._chosen, own)
                return await self._save()
        return self.async_show_form(
            step_id="device_settings",
            data_schema=self.add_suggested_values_to_schema(
                _settings_schema(self.hass, self._chosen),
                user_input or settings.get(self._chosen[0], {}),
            ),
            errors=errors,
            description_placeholders={"devices": _names(self.hass, self._chosen)},
        )
