"""Houdt bij hoe de gekozen toestellen gebruikt worden."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import partial
from typing import Any

from homeassistant.const import (
    ATTR_DEVICE_CLASS,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from .const import TV_CLASSES
from .habits import Entry, LearnedDay, Rules, learn_days, living_day
from .presence import indicator_away, person_away

_LOGGER = logging.getLogger(__name__)

MEDIA_ON = ("on", "playing", "buffering")
MEDIA_OFF = ("off", "standby")
MEDIA_WAITING = ("idle", "paused")
# Enkel een zender of app kan later opnieuw gestart worden.
REPLAYABLE = ("channel", "app")


def read_state(state: State) -> tuple[int, dict[str, Any]] | None:
    """Vertaal een toestand naar aan of uit, met wat nodig is om hem na te bootsen."""
    value = state.state
    if value in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        return None
    attributes = state.attributes
    domain = state.entity_id.partition(".")[0]
    if domain in ("light", "switch"):
        if value not in ("on", "off"):
            return None
        brightness = attributes.get("brightness")
        if domain == "light" and value == "on" and brightness:
            return 1, {"b": int(brightness)}
        return int(value == "on"), {}
    if domain == "cover":
        if value not in ("open", "closed"):
            return None
        position = attributes.get("current_position")
        return int(value == "open"), {} if position is None else {"p": int(position)}
    if domain == "media_player":
        is_tv = attributes.get(ATTR_DEVICE_CLASS) in TV_CLASSES
        if value in MEDIA_OFF or (value in MEDIA_WAITING and not is_tv):
            return 0, {}
        if value not in MEDIA_ON and value not in MEDIA_WAITING:
            return None
        extra: dict[str, Any] = {}
        if source := attributes.get("source"):
            extra["s"] = str(source)
        if (volume := attributes.get("volume_level")) is not None:
            extra["v"] = round(float(volume), 2)
        kind, content = attributes.get("media_content_type"), attributes.get("media_content_id")
        if kind in REPLAYABLE and content:
            extra |= {"t": str(kind), "i": str(content)}
        return 1, extra
    return None


def _same(old: Entry, on: int, extra: dict[str, Any]) -> bool:
    """Negeer kleine verschillen in helderheid, stand en volume."""
    if old[1] != on:
        return False
    before = old[2] or {}
    for key, margin in (("b", 13), ("p", 5), ("v", 0.05)):
        if (key in before) != (key in extra) or abs(
            before.get(key, 0) - extra.get(key, 0)
        ) > margin:
            return False
    return all(before.get(key) == extra.get(key) for key in ("s", "t", "i"))


class Learner:
    """Verzamelt het gebruik, uit de geschiedenis en terwijl het gebeurt."""

    def __init__(
        self,
        hass: HomeAssistant,
        devices: list[str],
        rules: Rules,
        stored: dict[str, Any],
        changed: Callable[[], None],
    ) -> None:
        self.hass = hass
        self.devices = devices
        self.rules = rules
        self.sources = [*rules.persons, *rules.indicators]
        self.since: float | None = stored.get("since")
        self.simulated: list[list[float]] = stored.get("simulated", [])
        self.log: dict[str, list[Entry]] = {
            # Ook wat nu niet meedoet: een groep of label kan straks weer kloppen.
            e: entries
            for e, entries in stored.get("log", {}).items()
        }
        self.running_since: float | None = None
        self._changed = changed
        self._days: tuple[Any, list[LearnedDay]] | None = None

    def as_dict(self) -> dict[str, Any]:
        """Geef wat bewaard moet blijven."""
        return {"since": self.since, "simulated": self.simulated, "log": self.log}

    async def async_start(self) -> Callable[[], None]:
        """Lees de geschiedenis in en volg de toestellen."""
        unsub = async_track_state_change_event(
            self.hass, [*self.devices, *self.sources], self._on_change
        )
        try:
            await self._import_history()
        except Exception:  # noqa: BLE001 - zonder geschiedenis leert SimBright gewoon vanaf nu
            _LOGGER.warning("De geschiedenis kon niet ingelezen worden", exc_info=True)
        now = dt_util.utcnow().timestamp()
        for entity_id in [*self.devices, *self.sources]:
            if state := self.hass.states.get(entity_id):
                self._add(entity_id, now, state)
        if self.since is None:
            self.since = now
        self._trim(now)
        self._days = None
        self._changed()
        return unsub

    async def _import_history(self) -> None:
        if "recorder" not in self.hass.config.components:
            return
        from homeassistant.components.recorder import get_instance, history

        now = dt_util.utcnow()
        oldest = now - timedelta(days=self.rules.keep_days)
        found: list[float] = []
        for entity_id in [*self.devices, *self.sources]:
            known = self.log.get(entity_id, [])
            start = max(oldest, dt_util.utc_from_timestamp(known[-1][0])) if known else oldest
            rows = await get_instance(self.hass).async_add_executor_job(
                partial(
                    history.get_significant_states,
                    self.hass,
                    start,
                    now,
                    [entity_id],
                    significant_changes_only=False,
                )
            )
            states = [row for row in rows.get(entity_id, []) if isinstance(row, State)]
            # Wat tijdens het inlezen al binnenkwam, komt opnieuw uit de geschiedenis.
            live = self.log.get(entity_id, [])[len(known) :]
            self.log[entity_id] = list(known)
            for state in states:
                ts = max(state.last_updated_timestamp, start.timestamp())
                # De eerste rij is de toestand net voor het begin; die is al bekend.
                if not known or ts > start.timestamp():
                    self._add(entity_id, ts, state)
            for entry in live:
                own = self.log[entity_id]
                if not own or entry[0] > own[-1][0]:
                    own.append(entry)
            if states and entity_id in self.devices:
                found.append(max(states[0].last_updated_timestamp, start.timestamp()))
        if self.since is None and found:
            self.since = min(found)

    @callback
    def _on_change(self, event: Event[EventStateChangedData]) -> None:
        if state := event.data["new_state"]:
            self._add(state.entity_id, state.last_updated_timestamp, state)
            self._changed()

    def _add(self, entity_id: str, ts: float, state: State) -> None:
        reading: tuple[int, dict[str, Any]] | None
        if entity_id in self.sources:
            judge = person_away if entity_id in self.rules.persons else indicator_away
            away = judge(state)
            reading = None if away is None else (int(not away), {})
        else:
            reading = read_state(state)
        if reading is None:
            return
        on, extra = reading
        entries = self.log.setdefault(entity_id, [])
        if entries:
            last = entries[-1]
            if ts < last[0] or _same(last, on, extra):
                return
            # Een lamp die dimt of een tv die opstart, meldt vlug na elkaar tussenstanden.
            if last[1] == on and ts - last[0] < 15:
                last[2] = extra
                return
        entries.append([round(ts, 1), on, extra])

    def _trim(self, now: float) -> None:
        oldest = now - (self.rules.keep_days + 1) * 86400
        for entries in self.log.values():
            while len(entries) > 1 and entries[1][0] < oldest:
                entries.pop(0)
        for entity_id in list(self.log):
            known = entity_id in self.devices or entity_id in self.sources
            if self.devices and not known and self.log[entity_id][-1][0] < oldest:
                del self.log[entity_id]
        self.simulated[:] = [span for span in self.simulated if span[1] > oldest]

    def mark_simulated(self, start: float, end: float) -> None:
        """Onthoud wanneer SimBright zelf schakelde: daar valt niets uit te leren."""
        self.simulated.append([start, end])
        self._days = None
        self._changed()

    def device_log(self) -> dict[str, list[Entry]]:
        """Geef het gebruik van de toestellen, zonder de personen."""
        return {e: self.log[e] for e in self.devices if self.log.get(e)}

    def learned_days(self, now: datetime | None = None) -> list[LearnedDay]:
        """Geef de bruikbare dagen; wordt één keer per woondag berekend."""
        now = now or dt_util.utcnow()
        key = (living_day(now, self.rules), len(self.simulated), self.running_since)
        if self._days is None or self._days[0] != key:
            self._trim(now.timestamp())
            presence = {e: self.log.get(e, []) for e in self.sources}
            simulated = list(self.simulated)
            if self.running_since is not None:
                simulated.append([self.running_since, now.timestamp()])
            days = learn_days(
                self.device_log(),
                presence,
                simulated,
                self.since or now.timestamp(),
                now,
                self.rules,
            )
            self._days = (key, days)
        return self._days[1]
