"""Bepaalt of er iemand thuis is, uit bewoners en uit een alarm of schakelaar."""

from __future__ import annotations

from collections.abc import Iterable

from homeassistant.const import STATE_HOME, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import State

AWAY_STATES = ("on", "armed_away", "armed_vacation")
# Tijdens het in- en uitlopen of bij een alarm staat nog niets vast.
UNSURE_STATES = (STATE_UNAVAILABLE, STATE_UNKNOWN, "arming", "pending", "triggered")


def person_away(state: State | None) -> bool | None:
    """Is deze bewoner weg? Niets als het niet geweten is."""
    if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        return None
    return state.state != STATE_HOME


def indicator_away(state: State | None) -> bool | None:
    """Zegt dit alarm of deze schakelaar dat er niemand is?"""
    if state is None or state.state in UNSURE_STATES:
        return None
    return state.state in AWAY_STATES


def _all(values: list[bool | None]) -> bool | None:
    if False in values:
        return False
    return None if None in values else True


def _any(values: list[bool | None]) -> bool | None:
    if True in values:
        return True
    return None if None in values else False


def nobody_home(
    persons: Iterable[bool | None], indicators: Iterable[bool | None], match_any: bool
) -> bool | None:
    """Is het huis leeg? Niets als het niet zeker is of als er niets gekozen is."""
    persons, indicators = list(persons), list(indicators)
    groups = []
    if persons:
        groups.append(_all(persons))
    if indicators:
        groups.append(_any(indicators))
    if not groups:
        return None
    return _any(groups) if match_any else _all(groups)
