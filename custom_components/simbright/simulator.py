"""Bootst een bewoond huis na zolang er niemand is."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from random import Random
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import (
    CALLBACK_TYPE,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.core import Event as HassEvent
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_state_change_event,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.helpers.sun import get_astral_event_date
from homeassistant.util import dt as dt_util

from .actions import ActionError, async_apply
from .const import (
    CONF_AWAY_DELAY,
    CONF_BEDTIME,
    CONF_DEVICES,
    CONF_LINGER,
    CONF_MEDIA,
    CONF_PERSONS,
    CONF_PLAYERS,
    CONF_VARIATION,
    CONF_WAKE,
    DEFAULT_AWAY_DELAY,
    DEFAULT_BEDTIME,
    DEFAULT_LINGER,
    DEFAULT_VARIATION,
    DEFAULT_WAKE,
    DOMAIN,
    SAVE_DELAY,
)
from .habits import (
    Event,
    Plan,
    clock_offset,
    day_start,
    default_plan,
    living_day,
    make_plan,
    to_datetime,
)
from .learner import Learner, anyone_home, everyone_away, read_state

_LOGGER = logging.getLogger(__name__)

type SimBrightConfigEntry = ConfigEntry[Simulator]


class Simulator:
    """Start, volgt en stopt de simulatie."""

    def __init__(self, hass: HomeAssistant, entry: SimBrightConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        options = entry.options
        self.devices: list[str] = options[CONF_DEVICES]
        self.persons: list[str] = options.get(CONF_PERSONS, [])
        self.players: dict[str, dict[str, Any]] = options.get(CONF_PLAYERS, {})
        self.signal = f"{DOMAIN}_{entry.entry_id}"
        self.rng = Random()

        self.active = False
        self.auto = True
        self.failures: dict[str, str] = {}
        self.last_action: dict[str, Any] | None = None

        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self._started_at: float | None = None
        self._started_home = False
        self._suppressed = False
        self._recent: list[date] = []
        self._plan: Plan | None = None
        self._pending: list[Event] = []
        self._desired: dict[str, Event] = {}
        self._turned_on: set[str] = set()
        self._played_at: dict[str, float] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._timer: CALLBACK_TYPE | None = None
        self._away_timer: CALLBACK_TYPE | None = None
        self._linger_timer: CALLBACK_TYPE | None = None
        self._unsubs: list[Callable[[], None]] = []
        self.learner: Learner

    # Starten en bewaren

    async def async_setup(self) -> None:
        """Lees wat bewaard is; de rest volgt als Home Assistant gestart is."""
        stored = await self._store.async_load() or {}
        self.learner = Learner(
            self.hass, self.devices, self.persons, stored.get("learner", {}), self._save_later
        )
        self.auto = stored.get("auto", True)
        self._suppressed = stored.get("suppressed", False)
        self._recent = [date.fromisoformat(day) for day in stored.get("recent", [])]
        if run := stored.get("run"):
            self.active = True
            self._started_at = self.learner.running_since = run["started_at"]
            self._started_home = run["started_home"]
            self._turned_on = set(run["turned_on"]) & set(self.devices)
            self._plan = Plan(
                date.fromisoformat(run["day"]),
                [Event(*event) for event in run["events"] if event[1] in self.devices],
                [date.fromisoformat(day) for day in run["sources"]],
            )
        self._unsubs.append(async_at_started(self.hass, self._on_started))

    async def _on_started(self, _hass: HomeAssistant) -> None:
        self._unsubs.append(await self.learner.async_start())
        if self.persons:
            self._unsubs.append(
                async_track_state_change_event(self.hass, self.persons, self._on_person)
            )
        if players := [e for e in self.devices if e.startswith("media_player.")]:
            self._unsubs.append(async_track_state_change_event(self.hass, players, self._on_player))
        if self.active:
            if not self._started_home and anyone_home(self.hass, self.persons):
                self.stop()
            else:
                today = living_day(dt_util.utcnow(), dt_util.get_default_time_zone())
                self._begin(self._plan if self._plan and self._plan.day == today else None)
        self._check_away()
        self.notify()

    def _data(self) -> dict[str, Any]:
        run = None
        if self.active and self._plan:
            run = {
                "started_at": self._started_at,
                "started_home": self._started_home,
                "turned_on": sorted(self._turned_on),
                "day": self._plan.day.isoformat(),
                "events": [[e.at, e.entity_id, e.on, e.extra] for e in self._plan.events],
                "sources": [day.isoformat() for day in self._plan.sources],
            }
        return {
            "learner": self.learner.as_dict(),
            "auto": self.auto,
            "suppressed": self._suppressed,
            "recent": [day.isoformat() for day in self._recent],
            "run": run,
        }

    @callback
    def _save_later(self) -> None:
        self._store.async_delay_save(self._data, SAVE_DELAY)

    @callback
    def _save_soon(self) -> None:
        self._store.async_delay_save(self._data, 1)

    async def async_unload(self) -> None:
        """Stop alles zonder de toestellen aan te raken."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._cancel_timers()
        self._cancel_tasks()
        await self._store.async_save(self._data())

    async def async_remove_store(self) -> None:
        """Wis wat geleerd is."""
        await self._store.async_remove()

    @callback
    def notify(self) -> None:
        """Werk de entiteiten bij."""
        async_dispatcher_send(self.hass, self.signal)

    # Aanwezigheid

    @callback
    def set_auto(self, enabled: bool) -> None:
        """Zet het automatisch starten aan of uit."""
        self.auto = enabled
        self._suppressed = False
        self._check_away()
        self._save_soon()
        self.notify()

    @callback
    def _on_person(self, event: HassEvent[EventStateChangedData]) -> None:
        old, new = event.data["old_state"], event.data["new_state"]
        came_home = new and new.state == "home" and (old is None or old.state != "home")
        if came_home:
            self._suppressed = False
            # Een tracker die even wegviel, is geen thuiskomst als er al iemand was.
            if self.active and not self._started_home:
                self.stop()
        if everyone_away(self.hass, self.persons):
            self._started_home = False
        self._check_away()

    @callback
    def _check_away(self) -> None:
        if self._away_timer:
            self._away_timer()
            self._away_timer = None
        if (
            not self.auto
            or self.active
            or self._suppressed
            or not everyone_away(self.hass, self.persons)
        ):
            return
        since = self.learner.away_since() or max(
            self.hass.states.get(e).last_changed for e in self.persons
        )
        delay = timedelta(minutes=self.entry.options.get(CONF_AWAY_DELAY, DEFAULT_AWAY_DELAY))
        when = since + delay
        if when <= dt_util.utcnow():
            self.start()
            return
        self._away_timer = async_track_point_in_utc_time(self.hass, self._on_away, when)

    @callback
    def _on_away(self, _now: datetime) -> None:
        self._away_timer = None
        if everyone_away(self.hass, self.persons):
            self.start()

    # De simulatie zelf

    @callback
    def start(self) -> None:
        """Begin de dag na te bootsen."""
        if self.active:
            return
        self.active = True
        self._started_at = self.learner.running_since = dt_util.utcnow().timestamp()
        self._started_home = not self.persons or not everyone_away(self.hass, self.persons)
        self.failures = {}
        if self._linger_timer:
            self._linger_timer()
            self._linger_timer = None
        if self._away_timer:
            self._away_timer()
            self._away_timer = None
        self._begin(None)
        self._save_soon()
        self.notify()

    @callback
    def stop(self, by_user: bool = False) -> None:
        """Stop, en doof na een tijdje wat de simulatie aangestoken heeft."""
        if by_user and everyone_away(self.hass, self.persons):
            self._suppressed = True
        if not self.active:
            return
        self.active = False
        self._cancel_timers()
        self._cancel_tasks()
        now = dt_util.utcnow()
        self.learner.running_since = None
        self.learner.mark_simulated(self._started_at or now.timestamp(), now.timestamp())
        self._pending = []
        self._desired = {}
        self._plan = None
        self._started_at = None
        if self._turned_on:
            delay = self.entry.options.get(CONF_LINGER, DEFAULT_LINGER)

            @callback
            def linger(_now: datetime) -> None:
                self._linger_timer = None
                self._turn_off_leftovers(now)

            self._linger_timer = async_track_point_in_utc_time(
                self.hass, linger, now + timedelta(minutes=delay)
            )
        self._save_soon()
        self.notify()

    @callback
    def _turn_off_leftovers(self, stopped: datetime) -> None:
        left, self._turned_on = self._turned_on, set()
        for entity_id in left:
            state = self.hass.states.get(entity_id)
            # Wie intussen zelf schakelde, heeft het laatste woord.
            if state and state.last_changed <= stopped + timedelta(seconds=5):
                self._run(Event(0, entity_id, False))

    def make_plan(self, day: date) -> Plan:
        """Maak een dag, geleerd als het kan en anders een gewone avond."""
        tz = dt_util.get_default_time_zone()
        options = self.entry.options
        plan = make_plan(
            self.learner.device_log(),
            self.learner.learned_days(),
            day,
            self._recent,
            self._sun_times,
            tz,
            options.get(CONF_VARIATION, DEFAULT_VARIATION),
            self.rng,
        )
        if plan:
            return plan
        lamps = [e for e in self.devices if e.startswith("light.")] or [
            e for e in self.devices if e.startswith("switch.")
        ]
        return default_plan(
            lamps,
            day,
            self._sun_times,
            time.fromisoformat(options.get(CONF_WAKE, DEFAULT_WAKE)),
            time.fromisoformat(options.get(CONF_BEDTIME, DEFAULT_BEDTIME)),
            self.rng,
        )

    def _sun_times(self, day: date) -> tuple[float, float] | None:
        rise = get_astral_event_date(self.hass, "sunrise", day)
        down = get_astral_event_date(self.hass, "sunset", day)
        if rise is None or down is None:
            return None
        tz = dt_util.get_default_time_zone()
        return clock_offset(rise, day, tz), clock_offset(down, day, tz)

    @callback
    def _begin(self, plan: Plan | None) -> None:
        """Pik in op het punt van de dag waar het nu is."""
        tz = dt_util.get_default_time_zone()
        now = dt_util.utcnow()
        day = living_day(now, tz)
        if plan is None:
            plan = self._new_plan(day)
        self._plan = plan
        offset = clock_offset(now, day, tz)
        current: dict[str, Event] = {}
        later = []
        for event in plan.events:
            if event.at <= offset:
                current[event.entity_id] = event
            else:
                later.append(event)
        # Niet alles tegelijk: dat valt van buiten op.
        catch_up = []
        for event in current.values():
            at = offset + self.rng.uniform(3, 120)
            following = [e.at for e in later if e.entity_id == event.entity_id]
            if not following or at < min(following):
                catch_up.append(Event(at, event.entity_id, event.on, event.extra))
        self._pending = sorted(catch_up + later, key=lambda event: event.at)
        self._schedule()

    def _new_plan(self, day: date) -> Plan:
        plan = self.make_plan(day)
        self._recent = (self._recent + plan.sources)[-6:]
        return plan

    def next_event(self) -> tuple[datetime, Event] | None:
        """Geef wat er als volgende gebeurt."""
        if not self.active or not self._plan or not self._pending:
            return None
        event = self._pending[0]
        return to_datetime(event.at, self._plan.day, dt_util.get_default_time_zone()), event

    @property
    def sources(self) -> list[date]:
        """Geef de dagen waarop vandaag gebaseerd is."""
        return self._plan.sources if self._plan else []

    @callback
    def _schedule(self) -> None:
        if self._timer:
            self._timer()
        if upcoming := self.next_event():
            when = upcoming[0]
        else:
            tz = dt_util.get_default_time_zone()
            when = day_start(self._plan.day + timedelta(days=1), tz)
        self._timer = async_track_point_in_utc_time(self.hass, self._on_timer, when)

    @callback
    def _on_timer(self, _now: datetime) -> None:
        self._timer = None
        tz = dt_util.get_default_time_zone()
        now = dt_util.utcnow()
        today = living_day(now, tz)
        if self._plan.day != today:
            self._plan = self._new_plan(today)
            self._pending = list(self._plan.events)
            self._save_soon()
        offset = clock_offset(now, today, tz) + 0.5
        while self._pending and self._pending[0].at <= offset:
            self._run(self._pending.pop(0))
        self._schedule()
        self.notify()

    @callback
    def _run(self, event: Event) -> None:
        """Voer uit in de achtergrond; een nieuwe opdracht vervangt de vorige."""
        entity_id = event.entity_id
        if self.active:
            self._desired[entity_id] = event
        if running := self._tasks.pop(entity_id, None):
            running.cancel()
        self._tasks[entity_id] = self.entry.async_create_background_task(
            self.hass, self._apply(event), f"{DOMAIN} {entity_id}"
        )

    async def _apply(self, event: Event) -> None:
        entity_id = event.entity_id
        state = self.hass.states.get(entity_id)
        before = read_state(state) if state else None
        is_cover = entity_id.startswith("cover.")
        if event.on and not is_cover and not (before and before[0]):
            # Vooraf noteren: ook een half gelukte start moet later weer uit.
            self._turned_on.add(entity_id)
        try:
            if event.on:
                self._played_at[entity_id] = self.hass.loop.time()
            changed = await async_apply(
                self.hass, entity_id, event.on, event.extra, self.players.get(entity_id, {})
            )
        except ActionError as err:
            if self.failures.get(entity_id) != str(err):
                _LOGGER.warning("%s: %s", entity_id, err)
            self.failures[entity_id] = str(err)
        else:
            self.failures.pop(entity_id, None)
            if not event.on:
                self._turned_on.discard(entity_id)
            if changed:
                self.last_action = {
                    "entity_id": entity_id,
                    "on": event.on,
                    "at": dt_util.now().isoformat(timespec="seconds"),
                }
        self._save_soon()
        self.notify()

    @callback
    def _on_player(self, event: HassEvent[EventStateChangedData]) -> None:
        """Speel opnieuw af als de gekozen media gedaan is."""
        new, old = event.data["new_state"], event.data["old_state"]
        if not self.active or not new or new.state != "idle" or not old:
            return
        entity_id = new.entity_id
        desired = self._desired.get(entity_id)
        if (
            old.state == "playing"
            and desired
            and desired.on
            and self.players.get(entity_id, {}).get(CONF_MEDIA)
            and self.hass.loop.time() - self._played_at.get(entity_id, 0) > 60
        ):
            self._run(desired)

    @callback
    def _cancel_timers(self) -> None:
        for name in ("_timer", "_away_timer", "_linger_timer"):
            if cancel := getattr(self, name):
                cancel()
                setattr(self, name, None)

    @callback
    def _cancel_tasks(self) -> None:
        for task in self._tasks.values():
            task.cancel()
        self._tasks.clear()
