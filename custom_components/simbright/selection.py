"""Zoekt uit welke toestellen meedoen: per type, ruimte, label, groep of één voor één."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from homeassistant.const import ATTR_DEVICE_CLASS, ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import (
    CONF_AREAS,
    CONF_AWAY_ENTITIES,
    CONF_BRIGHTNESS,
    CONF_DEVICE_SETTINGS,
    CONF_DEVICES,
    CONF_EXCLUDE,
    CONF_FLOORS,
    CONF_FOLLOW_SUN,
    CONF_GROUPS,
    CONF_LABELS,
    CONF_MAX_ON,
    CONF_MEDIA,
    CONF_ON_ENTITY,
    CONF_ONLY_DARK,
    CONF_PERSONS,
    CONF_SETTINGS,
    CONF_SOURCE,
    CONF_TYPES,
    CONF_VARIATION,
    CONF_VOLUME,
    CONF_WINDOW_END,
    CONF_WINDOW_START,
    DEVICE_DOMAINS,
    DOMAIN,
    TV_CLASSES,
)

# Poorten en deuren gaan nooit vanzelf mee open; één voor één kiezen kan wel.
UNSAFE_COVERS = ("door", "garage", "gate", "window", "damper")

_EVERY = {CONF_WINDOW_START, CONF_WINDOW_END, CONF_VARIATION}
SETTINGS_BY_DOMAIN = {
    "light": _EVERY | {CONF_MAX_ON, CONF_FOLLOW_SUN, CONF_ONLY_DARK, CONF_BRIGHTNESS},
    "cover": _EVERY | {CONF_FOLLOW_SUN},
    "switch": _EVERY | {CONF_MAX_ON, CONF_ONLY_DARK},
    "media_player": _EVERY | {CONF_MAX_ON, CONF_MEDIA, CONF_SOURCE, CONF_VOLUME, CONF_ON_ENTITY},
}


@dataclass(slots=True)
class Chosen:
    """De toestellen die meedoen, met hun instellingen en waar ze vandaan komen."""

    settings: dict[str, dict[str, Any]] = field(default_factory=dict)
    origin: dict[str, list[str]] = field(default_factory=dict)


def domain_of(entity_id: str) -> str:
    """Geef het domein van een entiteit."""
    return entity_id.partition(".")[0]


def _members(hass: HomeAssistant, entity_id: str) -> list[str] | None:
    """Geef de leden van een groep, of niets als het geen (geladen) groep is."""
    state = hass.states.get(entity_id)
    members = state.attributes.get(ATTR_ENTITY_ID) if state else None
    return list(members) if isinstance(members, (list, tuple, set)) else None


def expand(hass: HomeAssistant, entity_ids: Iterable[str]) -> list[str]:
    """Vervang groepen door hun leden, ook groepen in groepen."""
    found: dict[str, None] = {}
    seen: set[str] = set()
    todo = list(entity_ids)
    while todo:
        entity_id = todo.pop(0)
        if entity_id in seen:
            continue
        seen.add(entity_id)
        members = _members(hass, entity_id)
        if members is not None:
            todo = members + todo
        elif domain_of(entity_id) in DEVICE_DOMAINS:
            found[entity_id] = None
    return list(found)


def _device_class(hass: HomeAssistant, entity_id: str, entry: er.RegistryEntry | None) -> str:
    if entry and (found := entry.device_class or entry.original_device_class):
        return str(found)
    state = hass.states.get(entity_id)
    return str(state.attributes.get(ATTR_DEVICE_CLASS) or "") if state else ""


def _kind(hass: HomeAssistant, entity_id: str, entry: er.RegistryEntry | None) -> str:
    domain = domain_of(entity_id)
    if domain != "media_player":
        return domain
    return "tv" if _device_class(hass, entity_id, entry) in TV_CLASSES else "speaker"


def has_criteria(selection: Mapping[str, Any]) -> bool:
    """Is er iets gekozen?"""
    return any(
        selection.get(key)
        for key in (CONF_TYPES, CONF_AREAS, CONF_FLOORS, CONF_LABELS, CONF_GROUPS)
    )


def match(
    hass: HomeAssistant, selection: Mapping[str, Any], reserved: Iterable[str] = ()
) -> list[str]:
    """Zoek de toestellen van een keuze, nog zonder de uitzonderingen.

    Binnen één soort volstaat één treffer; verschillende soorten moeten allemaal kloppen.
    """
    if not has_criteria(selection):
        return []
    entities, devices, areas = er.async_get(hass), dr.async_get(hass), ar.async_get(hass)
    types = set(selection.get(CONF_TYPES, []))
    labels = set(selection.get(CONF_LABELS, []))
    floors = set(selection.get(CONF_FLOORS, []))
    wanted_areas = set(selection.get(CONF_AREAS, []))
    wanted_areas |= {area.id for area in areas.async_list_areas() if area.floor_id in floors}
    by_place = bool(wanted_areas or floors or selection.get(CONF_AREAS))
    reserved = set(reserved)

    def fits(entity_id: str) -> bool:
        entry = entities.async_get(entity_id)
        device = devices.async_get(entry.device_id) if entry and entry.device_id else None
        area_id = (entry.area_id if entry else None) or (device.area_id if device else None)
        if by_place and area_id not in wanted_areas:
            return False
        if labels:
            area = areas.async_get_area(area_id) if area_id else None
            own = set(entry.labels) if entry else set()
            own |= set(device.labels) if device else set()
            own |= set(area.labels) if area else set()
            if not own & labels:
                return False
        return True

    if groups := selection.get(CONF_GROUPS):
        # De leden van een groep hoeven zelf geen ruimte of label te hebben.
        found = [
            e
            for group in groups
            if fits(group) or not (by_place or labels)
            for e in expand(hass, [group])
        ]
        found += [e for e in expand(hass, groups) if fits(e)]
    else:
        candidates = {
            entry.entity_id
            for entry in entities.entities.values()
            if entry.domain in (*DEVICE_DOMAINS, "group")
            and not entry.disabled_by
            and not entry.hidden_by
            and not entry.entity_category
            and entry.platform != DOMAIN
        }
        candidates |= {
            state.entity_id
            for state in hass.states.async_all([*DEVICE_DOMAINS, "group"])
            if entities.async_get(state.entity_id) is None
        }
        found = []
        for entity_id in sorted(candidates):
            if domain_of(entity_id) == "group" and not (labels or by_place):
                continue
            if fits(entity_id):
                found += expand(hass, [entity_id])

    result = {}
    for entity_id in found:
        entry = entities.async_get(entity_id)
        if entity_id in reserved or (entry and (entry.disabled_by or entry.platform == DOMAIN)):
            continue
        if types and _kind(hass, entity_id, entry) not in types:
            continue
        if (
            domain_of(entity_id) == "cover"
            and _device_class(hass, entity_id, entry) in UNSAFE_COVERS
        ):
            continue
        result[entity_id] = None
    return sorted(result)


def _relevant(entity_id: str, settings: Mapping[str, Any]) -> dict[str, Any]:
    allowed = SETTINGS_BY_DOMAIN[domain_of(entity_id)]
    return {key: value for key, value in settings.items() if key in allowed}


def _merge(base: dict[str, Any], extra: dict[str, Any]) -> None:
    # Twee uren horen samen: een half overgenomen venster klopt niet.
    if CONF_WINDOW_START in extra:
        base.pop(CONF_WINDOW_START, None)
        base.pop(CONF_WINDOW_END, None)
    base.update(extra)


def reserved_entities(options: Mapping[str, Any]) -> list[str]:
    """Wat aangeeft of er iemand thuis is, kan zelf niet meedoen."""
    return [*options.get(CONF_PERSONS, []), *options.get(CONF_AWAY_ENTITIES, [])]


def resolve(
    hass: HomeAssistant,
    options: Mapping[str, Any],
    selections: Iterable[tuple[str, Mapping[str, Any]]],
) -> Chosen:
    """Breng alles samen. Hoe preciezer gekozen, hoe zwaarder de instelling weegt."""
    reserved = reserved_entities(options)
    chosen = Chosen()
    matched = []
    for title, selection in selections:
        without = set(expand(hass, selection.get(CONF_EXCLUDE, [])))
        without |= set(selection.get(CONF_EXCLUDE, []))
        found = [e for e in match(hass, selection, reserved) if e not in without]
        matched.append((title, selection, found))
    # De grootste keuze eerst, zodat een kleinere er bovenop komt.
    for title, selection, found in sorted(matched, key=lambda item: -len(item[2])):
        for entity_id in found:
            own = chosen.settings.setdefault(entity_id, {})
            _merge(own, _relevant(entity_id, selection.get(CONF_SETTINGS, {})))
            chosen.origin.setdefault(entity_id, []).append(title)
    for _, selection, found in matched:
        for entity_id, special in selection.get(CONF_DEVICE_SETTINGS, {}).items():
            if entity_id in found:
                _merge(chosen.settings[entity_id], _relevant(entity_id, special))
    for entity_id in options.get(CONF_DEVICES, []):
        own = chosen.settings.setdefault(entity_id, {})
        _merge(own, _relevant(entity_id, options.get(CONF_DEVICE_SETTINGS, {}).get(entity_id, {})))
        chosen.origin.setdefault(entity_id, [])
    return chosen


def chosen_groups(selections: Iterable[tuple[str, Mapping[str, Any]]]) -> list[str]:
    """Geef de groepen waarvan de leden kunnen veranderen."""
    return sorted({e for _, selection in selections for e in selection.get(CONF_GROUPS, [])})


def groups_ready(hass: HomeAssistant, groups: Iterable[str]) -> bool:
    """Zijn alle groepen geladen? Anders lijkt een groep onterecht leeg."""
    return all(_members(hass, group) is not None for group in groups)
