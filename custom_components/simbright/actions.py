"""Zet een toestel in de stand die bij de nagebootste dag hoort."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.components.cover import CoverEntityFeature
from homeassistant.components.media_player import MediaPlayerEntityFeature
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError

from .const import CONF_BRIGHTNESS, CONF_MEDIA, CONF_ON_ENTITY, CONF_SOURCE, CONF_VOLUME
from .learner import read_state

_LOGGER = logging.getLogger(__name__)

CALL_TIMEOUT = 30
START_TIMEOUT = 45


class ActionError(Exception):
    """Een toestel volgde niet."""


async def _call(
    hass: HomeAssistant, domain: str, service: str, entity_id: str, **data: Any
) -> None:
    async with asyncio.timeout(CALL_TIMEOUT):
        await hass.services.async_call(
            domain, service, {"entity_id": entity_id, **data}, blocking=True
        )


def _features(state: State) -> int:
    return int(state.attributes.get("supported_features") or 0)


async def async_apply(
    hass: HomeAssistant, entity_id: str, on: bool, extra: dict[str, Any], settings: dict[str, Any]
) -> bool:
    """Schakel een toestel. Geeft terug of er iets veranderde."""
    state = hass.states.get(entity_id)
    domain = entity_id.partition(".")[0]
    # Een tv in diepe stand-by is vaak onbereikbaar, maar soms wel nog te wekken.
    wakeable = domain == "media_player" and on and settings.get(CONF_ON_ENTITY)
    if domain == "media_player" and not on and not _awake(state):
        return False
    if state is None or (state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN) and not wakeable):
        raise ActionError("niet bereikbaar")
    try:
        if domain == "media_player":
            return await _media(hass, state, on, extra, settings)
        now = read_state(state)
        if domain == "cover":
            return await _cover(hass, state, on, extra, now)
        level = extra.get("b")
        if domain == "light" and (fixed := settings.get(CONF_BRIGHTNESS)):
            level = max(1, round(fixed * 2.55))
        if (
            now
            and now[0] == on
            and (not on or level is None or abs(now[1].get("b", level) - level) <= 13)
        ):
            return False
        data = {"brightness": level} if on and level else {}
        await _call(hass, domain, "turn_on" if on else "turn_off", entity_id, **data)
        return True
    except TimeoutError as err:
        raise ActionError("antwoordt niet") from err
    except (HomeAssistantError, ValueError) as err:
        raise ActionError(str(err) or type(err).__name__) from err


async def _cover(
    hass: HomeAssistant,
    state: State,
    on: bool,
    extra: dict[str, Any],
    now: tuple[int, dict[str, Any]] | None,
) -> bool:
    position = extra.get("p")
    if position is not None and _features(state) & CoverEntityFeature.SET_POSITION:
        if now and abs(now[1].get("p", -100) - position) <= 5:
            return False
        await _call(hass, "cover", "set_cover_position", state.entity_id, position=position)
        return True
    if now and now[0] == on:
        return False
    await _call(hass, "cover", "open_cover" if on else "close_cover", state.entity_id)
    return True


def _awake(state: State | None) -> bool:
    return state is not None and state.state not in (
        "off",
        "standby",
        STATE_UNAVAILABLE,
        STATE_UNKNOWN,
    )


async def _media(
    hass: HomeAssistant, state: State, on: bool, extra: dict[str, Any], settings: dict[str, Any]
) -> bool:
    entity_id = state.entity_id
    features = _features(state)
    playing = state.state in ("playing", "buffering")
    if not on:
        if features & MediaPlayerEntityFeature.TURN_OFF:
            await _call(hass, "media_player", "turn_off", entity_id)
        elif playing and features & MediaPlayerEntityFeature.STOP:
            await _call(hass, "media_player", "media_stop", entity_id)
        elif playing and features & MediaPlayerEntityFeature.PAUSE:
            await _call(hass, "media_player", "media_pause", entity_id)
        else:
            return False
        return True

    was_awake = _awake(state)
    if not was_awake:
        await _wake(hass, state, settings)
        state = hass.states.get(entity_id) or state
        features = _features(state)

    volume = settings.get(CONF_VOLUME)
    level = volume / 100 if volume is not None else extra.get("v")
    if level is not None and features & MediaPlayerEntityFeature.VOLUME_SET:
        await _call(hass, "media_player", "volume_set", entity_id, volume_level=level)

    media = settings.get(CONF_MEDIA)
    source = settings.get(CONF_SOURCE) or (None if media else extra.get("s"))
    if source and features & MediaPlayerEntityFeature.SELECT_SOURCE:
        if source != state.attributes.get("source"):
            await _call(hass, "media_player", "select_source", entity_id, source=source)
    if not media and "i" in extra and not settings.get(CONF_SOURCE):
        media = {"media_content_id": extra["i"], "media_content_type": extra["t"]}
        if state.attributes.get("media_content_id") == extra["i"]:
            media = None
    elif was_awake and playing:
        # De gekozen media speelt al; niet opnieuw beginnen.
        return True
    if media and features & MediaPlayerEntityFeature.PLAY_MEDIA:
        await _call(
            hass,
            "media_player",
            "play_media",
            entity_id,
            media_content_id=media["media_content_id"],
            media_content_type=media["media_content_type"],
        )
    elif state.state in ("idle", "paused") and features & MediaPlayerEntityFeature.PLAY:
        await _call(hass, "media_player", "media_play", entity_id)
    return True


async def _wake(hass: HomeAssistant, state: State, settings: dict[str, Any]) -> None:
    """Zet een speler aan en wacht tot hij luistert."""
    entity_id = state.entity_id
    if helper := settings.get(CONF_ON_ENTITY):
        await _call(hass, "homeassistant", "turn_on", helper)
    elif _features(state) & MediaPlayerEntityFeature.TURN_ON:
        await _call(hass, "media_player", "turn_on", entity_id)
    else:
        raise ActionError("kan niet aangezet worden vanuit Home Assistant")
    for _ in range(START_TIMEOUT):
        if _awake(hass.states.get(entity_id)):
            return
        await asyncio.sleep(1)
    raise ActionError("ging niet aan")
