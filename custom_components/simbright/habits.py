"""Leert uit het gebruik in huis en maakt er een nieuwe, geloofwaardige dag van.

Dit bestand kent Home Assistant niet. Een logboek is per toestel een oplopende
lijst van [tijdstip, aan (1) of uit (0), details]. Een moment in een dag is het
aantal seconden op de klok sinds het begin van de woondag (standaard 4 uur 's morgens).
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, tzinfo
from random import Random
from statistics import median
from typing import Any

from .const import SUN_ALWAYS, SUN_LEARN
from .presence import nobody_home

DAY = 86400
HOUR = 3600
SLOTS = 48
MAX_AWAY = 16 / 24
SUN_WINDOW = 2 * HOUR
MAX_SUN_SHIFT = 75 * 60
MAX_KNOWN_SHIFT = 150 * 60
JITTER_STEP = 3 * HOUR
MEDIA_PAUSE = 180

type Entry = list[Any]
type Log = Mapping[str, list[Entry]]
# Zonsopgang en zonsondergang van een dag, als moment in die woondag.
type SunTimes = Callable[[date], tuple[float, float] | None]
# Per toestel, aan of uit, en zonsopgang (0) of zonsondergang (1): volgt het de zon?
type SunBonds = dict[tuple[str, int, int], bool]


@dataclass(frozen=True, slots=True)
class DeviceRules:
    """Wat voor één toestel anders is."""

    # Tussen welke uren het iets mag doen.
    window: tuple[time, time] | None = None
    # Hoeveel minuten het hoogstens na elkaar aan blijft.
    max_on: float | None = None
    variation: float | None = None
    follow_sun: str = SUN_LEARN
    only_dark: bool = False


@dataclass(frozen=True, slots=True)
class Rules:
    """Hoe het huis leert en nabootst."""

    tz: tzinfo
    day_start: time = time(4)
    keep_days: int = 56
    free_days: frozenset[int] = frozenset((5, 6))
    mix: bool = True
    variation: float = 12
    window: tuple[time, time] | None = None
    away_any: bool = False
    persons: tuple[str, ...] = ()
    indicators: tuple[str, ...] = ()
    devices: Mapping[str, DeviceRules] = field(default_factory=dict)

    def device(self, entity_id: str) -> DeviceRules:
        """Geef de regels van een toestel."""
        return self.devices.get(entity_id, _NO_RULES)


_NO_RULES = DeviceRules()


@dataclass(slots=True)
class Event:
    """Een toestel dat op een moment aan of uit moet."""

    at: float
    entity_id: str
    on: bool
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class LearnedDay:
    """Een dag die bruikbaar is om uit te leren."""

    day: date
    profile: dict[str, list[float]]
    typical: float = 1.0


@dataclass(slots=True)
class Plan:
    """Het verloop van één woondag."""

    day: date
    events: list[Event]
    sources: list[date]


def day_start(day: date, rules: Rules) -> datetime:
    """Geef het begin van een woondag."""
    return datetime.combine(day, rules.day_start, rules.tz)


def living_day(moment: datetime, rules: Rules) -> date:
    """Geef de woondag waarin een tijdstip valt."""
    local = moment.astimezone(rules.tz)
    return local.date() if local.time() >= rules.day_start else local.date() - timedelta(days=1)


def clock_offset(moment: datetime, day: date, rules: Rules) -> float:
    """Geef het moment in de woondag volgens de klok (los van zomer- en winteruur)."""
    local = moment.astimezone(rules.tz).replace(tzinfo=None)
    return (local - datetime.combine(day, rules.day_start)).total_seconds()


def to_datetime(offset: float, day: date, rules: Rules) -> datetime:
    """Zet een moment in een woondag om naar een tijdstip."""
    naive = datetime.combine(day, rules.day_start) + timedelta(seconds=offset)
    return naive.replace(tzinfo=rules.tz)


def state_at(entries: list[Entry], ts: float) -> Entry | None:
    """Geef de laatst bekende toestand op een tijdstip."""
    index = bisect_right(entries, ts, key=lambda entry: entry[0])
    return entries[index - 1] if index else None


def _bounds(day: date, rules: Rules) -> tuple[float, float]:
    return (
        day_start(day, rules).timestamp(),
        day_start(day + timedelta(days=1), rules).timestamp(),
    )


def _between(entries: list[Entry], start: float, end: float) -> list[Entry]:
    first = bisect_right(entries, start, key=lambda entry: entry[0])
    last = bisect_right(entries, end - 0.001, key=lambda entry: entry[0])
    return entries[first:last]


def _profile(entries: list[Entry], start: float, end: float) -> list[float]:
    """Geef per half uur welk deel van de tijd een toestel aan was."""
    slots = [0.0] * SLOTS
    size = (end - start) / SLOTS
    first = state_at(entries, start)
    points = [(start, bool(first and first[1]))]
    points += [(entry[0], bool(entry[1])) for entry in _between(entries, start, end)]
    points.append((end, False))
    for (begin, on), (stop, _) in zip(points, points[1:], strict=False):
        while on and begin < stop:
            slot = min(int((begin - start) / size), SLOTS - 1)
            edge = min(stop, start + (slot + 1) * size)
            if edge <= begin:
                break
            slots[slot] += (edge - begin) / size
            begin = edge
    return slots


def _away_share(presence: Log, start: float, end: float, rules: Rules) -> float:
    """Geef het deel van de dag dat zeker niemand thuis was."""
    if not presence:
        return 0.0

    def read(entity_ids: tuple[str, ...], ts: float) -> list[bool | None]:
        states = [state_at(presence.get(e, []), ts) for e in entity_ids]
        return [None if state is None else not state[1] for state in states]

    away = 0
    for step in range(96):
        now = start + (step + 0.5) * (end - start) / 96
        away += (
            nobody_home(read(rules.persons, now), read(rules.indicators, now), rules.away_any)
            is True
        )
    return away / 96


def _distance(one: LearnedDay, center: Mapping[str, list[float]]) -> float:
    return sum(
        abs(value - middle)
        for entity_id, values in one.profile.items()
        for value, middle in zip(values, center[entity_id], strict=True)
    )


def _is_free(day: date, rules: Rules) -> bool:
    return day.weekday() in rules.free_days


def learn_days(
    log: Log,
    presence: Log,
    simulated: list[list[float]],
    since: float,
    now: datetime,
    rules: Rules,
) -> list[LearnedDay]:
    """Zoek de dagen waarop het huis gewoon gebruikt werd."""
    log = {entity_id: entries for entity_id, entries in log.items() if entries}
    counted = [e for e in log if not e.startswith("cover.")] or list(log)
    today = living_day(now, rules)
    found: list[tuple[date, int]] = []
    for age in range(rules.keep_days, 0, -1):
        day = today - timedelta(days=age)
        start, end = _bounds(day, rules)
        if start < since or any(begin < end and stop > start for begin, stop in simulated):
            continue
        if _away_share(presence, start, end, rules) >= MAX_AWAY:
            continue
        activity = sum(bool(entry[1]) for e in counted for entry in _between(log[e], start, end))
        found.append((day, activity))
    if not found:
        return []
    least = max(1.0, 0.3 * median(activity for _, activity in found))
    days = [
        LearnedDay(day, {e: _profile(entries, *_bounds(day, rules)) for e, entries in log.items()})
        for day, activity in found
        if activity >= least
    ]
    _rate_typical(days, log, rules)
    return days


def _rate_typical(days: list[LearnedDay], log: Log, rules: Rules) -> None:
    """Geef een feest of een ziektedag een klein gewicht."""
    for free in (False, True):
        group = [day for day in days if _is_free(day.day, rules) is free]
        if len(group) < 4:
            continue
        center = {
            e: [median(day.profile[e][slot] for day in group) for slot in range(SLOTS)] for e in log
        }
        distances = [_distance(day, center) for day in group]
        usual = median(distances)
        if usual <= 0:
            continue
        for day, distance in zip(group, distances, strict=True):
            day.typical = 1 / (1 + (distance / usual / 1.4) ** 6)


def _weights(days: list[LearnedDay], target: date, recent: list[date], rules: Rules) -> list[float]:
    weights = []
    for learned in days:
        if learned.day.weekday() == target.weekday():
            fit = 6.0
        elif _is_free(learned.day, rules) is _is_free(target, rules):
            fit = 2.0
        else:
            fit = 0.05
        age = max(0, (target - learned.day).days)
        weight = learned.typical * fit * 0.5 ** (age / 28)
        if learned.day in recent:
            weight *= 0.1
        weights.append(weight)
    return weights


def _slope(points: list[tuple[float, float]]) -> tuple[float, float] | None:
    """Geef hoe sterk een tijdstip met de zon meeschuift, en hoe onzeker dat is."""
    count = len(points)
    if count < 8:
        return None
    mean_x = sum(x for x, _ in points) / count
    mean_y = sum(y for _, y in points) / count
    spread = sum((x - mean_x) ** 2 for x, _ in points)
    if spread <= 0:
        return None
    slope = sum((x - mean_x) * (y - mean_y) for x, y in points) / spread
    rest = sum((y - mean_y - slope * (x - mean_x)) ** 2 for x, y in points)
    return slope, (rest / (count - 2) / spread) ** 0.5


def learn_sun(log: Log, days: list[LearnedDay], sun: SunTimes, rules: Rules) -> SunBonds:
    """Leer per toestel of aan- en uitgaan de zon volgt of de klok.

    Alleen wat duidelijk is, komt in het resultaat.
    """
    points: dict[tuple[str, int, int], list[tuple[float, float]]] = {}
    for learned in days:
        if learned.typical < 0.2 or (times := sun(learned.day)) is None:
            continue
        start, end = _bounds(learned.day, rules)
        for entity_id, entries in log.items():
            if not entity_id.startswith(("light.", "cover.")):
                continue
            nearest: dict[tuple[str, int, int], tuple[float, float]] = {}
            for ts, on, _ in _between(entries, start, end):
                at = clock_offset(datetime.fromtimestamp(ts, rules.tz), learned.day, rules)
                for which in (0, 1):
                    gap = abs(at - times[which])
                    key = (entity_id, on, which)
                    best = nearest.get(key)
                    if gap < SUN_WINDOW and (not best or gap < abs(best[1] - best[0])):
                        nearest[key] = (times[which], at)
            for key, point in nearest.items():
                points.setdefault(key, []).append(point)
    bonds = {}
    for key, found in points.items():
        if (result := _slope(found)) and result[1] < 0.25:
            if result[0] > 0.6:
                bonds[key] = True
            elif result[0] < 0.4:
                bonds[key] = False
    for entity_id in log:
        choice = rules.device(entity_id).follow_sun
        if choice != SUN_LEARN:
            for on in (0, 1):
                for which in (0, 1):
                    bonds[entity_id, on, which] = choice == SUN_ALWAYS
    return bonds


def _source_events(
    log: Log, day: date, target: date, sun: SunTimes, bonds: SunBonds, rules: Rules
) -> list[Event]:
    """Lees een geleerde dag en verschuif wat van de zon afhangt."""
    start, end = _bounds(day, rules)
    old, new = sun(day), sun(target)
    events = []
    for entity_id, entries in log.items():
        first = state_at(entries, start)
        found = [[start, *first[1:]]] if first else []
        found += _between(entries, start, end)
        if entity_id.startswith("media_player."):
            found = _merge_pauses(found)
        has_sun = old and new and entity_id.startswith(("light.", "cover."))
        for ts, on, extra in found:
            at = clock_offset(datetime.fromtimestamp(ts, rules.tz), day, rules)
            if has_sun and ts > start:
                shift = _sun_shift(at, old[1], new[1], bonds.get((entity_id, on, 1)))
                # 's Morgens volgt opstaan de klok, tenzij geleerd is dat het anders zit.
                known = bonds.get((entity_id, on, 0))
                if known is not None or not on or entity_id.startswith("cover."):
                    shift += _sun_shift(at, old[0], new[0], known)
                at += shift
            events.append(Event(at, entity_id, bool(on), dict(extra or {})))
    return events


def _merge_pauses(entries: list[Entry]) -> list[Entry]:
    """Een korte pauze tussen twee nummers is geen uitschakeling."""
    merged: list[Entry] = []
    for entry in entries:
        if merged and entry[1] and not merged[-1][1] and entry[0] - merged[-1][0] < MEDIA_PAUSE:
            merged.pop()
            if merged and merged[-1][1]:
                continue
        merged.append(entry)
    return merged


def _sun_shift(at: float, old: float, new: float, follows: bool | None) -> float:
    """Geef hoeveel een moment rond zonsopgang of zonsondergang mee opschuift."""
    if follows is False:
        return 0.0
    if follows:
        shift = max(-MAX_KNOWN_SHIFT, min(MAX_KNOWN_SHIFT, new - old))
        slack = max(75 * 60, 1.5 * abs(shift))
        return shift * min(1.0, max(0.0, 1 - (abs(at - old) - 45 * 60) / slack))
    shift = max(-MAX_SUN_SHIFT, min(MAX_SUN_SHIFT, new - old))
    return shift * max(0.0, 1 - abs(at - old) / SUN_WINDOW)


def _states(events: list[Event], at: float) -> dict[str, Event]:
    """Geef per toestel de laatste gebeurtenis tot en met een moment."""
    return {event.entity_id: event for event in events if event.at <= at}


def _splice(morning: list[Event], evening: list[Event]) -> list[Event]:
    """Plak een voormiddag en een avond aan elkaar waar de huizen het best passen."""
    morning = sorted(morning, key=lambda event: event.at)
    evening = sorted(evening, key=lambda event: event.at)

    def mismatch(at: float) -> int:
        one, two = _states(morning, at), _states(evening, at)
        return sum(one[e].on != two[e].on if e in one else two[e].on for e in two)

    # Tussen 12 en 16 uur.
    moments = [8 * HOUR + step * 900 for step in range(17)]
    cut = min(moments, key=mismatch)
    before = [event for event in morning if event.at <= cut]
    joint = [
        Event(cut, event.entity_id, event.on, event.extra)
        for event in _states(evening, cut).values()
    ]
    return before + joint + [event for event in evening if event.at > cut]


def _vary(events: list[Event], rules: Rules, rng: Random) -> list[Event]:
    """Verschuif het verloop vloeiend: wat samen hoorde, blijft samen en in volgorde."""
    anchors = [rng.uniform(-60, 60) for _ in range(DAY // JITTER_STEP + 2)]
    result = []
    for event in events:
        at = event.at
        if at > 0:
            place = min(max(at, 0), DAY) / JITTER_STEP
            index = int(place)
            part = place - index
            own = rules.device(event.entity_id).variation
            minutes = rules.variation if own is None else own
            at += minutes * (anchors[index] * (1 - part) + anchors[index + 1] * part)
            at += rng.uniform(-20, 20)
        else:
            at = rng.uniform(0, 120)
        result.append(Event(at, event.entity_id, event.on, event.extra))
    return result


def _tidy(events: list[Event]) -> list[Event]:
    """Laat per toestel enkel echte veranderingen over, in volgorde en binnen de dag."""
    per_entity: dict[str, list[Event]] = {}
    for event in events:
        per_entity.setdefault(event.entity_id, []).append(event)
    result = []
    for own in per_entity.values():
        last: Event | None = None
        for event in own:
            if last and event.on == last.on and event.extra == last.extra:
                continue
            low = last.at + 5 if last else 0
            event.at = max(low, min(event.at, DAY - 1))
            if event.at >= DAY:
                break
            result.append(event)
            last = event
    return sorted(result, key=lambda event: event.at)


def make_plan(
    log: Log,
    days: list[LearnedDay],
    target: date,
    recent: list[date],
    sun: SunTimes,
    rules: Rules,
    rng: Random,
) -> Plan | None:
    """Maak een nieuwe dag uit de geleerde dagen, of niets als er nog geen zijn."""
    if not days:
        return None
    log = {entity_id: entries for entity_id, entries in log.items() if entries}
    weights = _weights(days, target, recent, rules)
    bonds = learn_sun(log, days, sun, rules)
    first = rng.choices(days, weights)[0].day
    events = _source_events(log, first, target, sun, bonds, rules)
    sources = [first]
    alike = [
        (learned, weight)
        for learned, weight in zip(days, weights, strict=True)
        if learned.day != first and _is_free(learned.day, rules) is _is_free(target, rules)
    ]
    if (
        rules.mix
        and len(alike) >= 3
        and sum(weight for _, weight in alike) > 0
        and rng.random() < 0.6
    ):
        second = rng.choices([a[0] for a in alike], [a[1] for a in alike])[0].day
        events = _splice(events, _source_events(log, second, target, sun, bonds, rules))
        sources.append(second)
    else:
        events.sort(key=lambda event: event.at)
    planned = _tidy(_vary(events, rules, rng))
    return Plan(target, limit(planned, target, sun, rules), sources)


def _spans(window: tuple[time, time] | None, rules: Rules) -> list[tuple[float, float]]:
    """Geef de uren waarin iets mag, als stukken van de woondag."""
    if window is None or window[0] == window[1]:
        return [(0, DAY)]
    begin, end = (_clock(moment, rules) for moment in window)
    if begin < end:
        return [(begin, end)]
    return [(low, high) for low, high in ((0, end), (begin, DAY)) if low < high]


def _overlap(
    ones: list[tuple[float, float]], others: list[tuple[float, float]]
) -> list[tuple[float, float]]:
    return [(max(a, c), min(b, d)) for a, b in ones for c, d in others if max(a, c) < min(b, d)]


def limit(events: list[Event], target: date, sun: SunTimes, rules: Rules) -> list[Event]:
    """Pas de grenzen toe die voor het huis en per toestel ingesteld zijn."""
    per_entity: dict[str, list[Event]] = {}
    for event in events:
        per_entity.setdefault(event.entity_id, []).append(event)
    result: list[Event] = []
    for entity_id, own in per_entity.items():
        device = rules.device(entity_id)
        spans = _spans(device.window or rules.window, rules)
        if entity_id.startswith("cover."):
            result += _hold(own, spans)
            continue
        if device.only_dark and (times := sun(target)):
            rise, down = times
            dark = [(0, rise), (down, DAY)] if rise < down else [(down, rise)]
            spans = _overlap(spans, dark)
        if spans != [(0, DAY)] or device.max_on:
            own = _cut(own, spans, device.max_on)
        result += own
    return sorted(result, key=lambda event: event.at)


def _hold(events: list[Event], spans: list[tuple[float, float]]) -> list[Event]:
    """Een rolluik dat nog niet mag bewegen, wacht tot het wel mag."""
    moved: dict[float, Event] = {}
    for event in events:
        for begin, end in spans:
            if event.at < end:
                at = max(event.at, begin)
                # Van alles wat wachtte, telt enkel de laatste stand.
                moved[at] = Event(at, event.entity_id, event.on, event.extra)
                break
    return list(moved.values())


def _cut(
    events: list[Event], spans: list[tuple[float, float]], max_on: float | None
) -> list[Event]:
    """Laat een toestel enkel aan binnen de toegelaten uren en niet langer dan mag."""
    entity_id = events[0].entity_id
    allowed: list[tuple[float, float]] = []
    began: float | None = None
    for event in [*events, Event(DAY, entity_id, False)]:
        if event.on and began is None:
            began = event.at
        elif not event.on and began is not None:
            for begin, end in _overlap([(began, event.at)], spans):
                allowed.append((begin, min(end, begin + max_on * 60) if max_on else end))
            began = None
    result = [Event(events[0].at, entity_id, False)]
    for begin, end in allowed:
        active = [event for event in events if event.on and event.at <= begin][-1:]
        inside = [event for event in events if event.on and begin < event.at < end]
        for event in active + inside:
            at = max(event.at, begin)
            result.append(Event(at, entity_id, True, event.extra))
        if end < DAY:
            result.append(Event(end, entity_id, False))
    if len(result) > 1 and result[1].at <= result[0].at:
        result.pop(0)
    return result


def _clock(moment: time, rules: Rules) -> float:
    start = rules.day_start
    return ((moment.hour - start.hour) * HOUR + (moment.minute - start.minute) * 60) % DAY


def default_plan(
    lamps: list[str],
    target: date,
    sun: SunTimes,
    wake: time,
    bedtime: time,
    rules: Rules,
    rng: Random,
) -> Plan:
    """Maak een gewone avond zolang er niets geleerd is."""
    if not lamps:
        return Plan(target, [], [])
    times = sun(target)
    sunrise, sunset = times or (4 * HOUR, 14 * HOUR)
    events = [Event(rng.uniform(0, 120), lamp, False) for lamp in lamps]
    free = dict.fromkeys(lamps, 0.0)

    def use(begin: float, end: float) -> None:
        options = [lamp for lamp in lamps if free[lamp] < begin]
        if not options or end - begin < 300:
            return
        lamp = rng.choice(options)
        events.extend((Event(begin, lamp, True), Event(end, lamp, False)))
        free[lamp] = end + 300

    up = _clock(wake, rules) + rng.uniform(-10, 15) * 60
    if up < sunrise:
        use(up, min(up + rng.uniform(30, 60) * 60, sunrise + 900))
        use(up + rng.uniform(4, 12) * 60, up + rng.uniform(20, 35) * 60)
    bed = _clock(bedtime, rules) + rng.uniform(-20, 20) * 60
    at = sunset + rng.uniform(-15, 15) * 60
    while at < bed - 600:
        end = min(at + rng.uniform(35, 100) * 60, bed)
        use(at, end)
        if rng.random() < 0.5:
            begin = at + rng.uniform(5, 30) * 60
            use(begin, min(begin + rng.uniform(5, 40) * 60, bed))
        at = end - rng.uniform(1, 6) * 60 if end < bed else bed
    use(bed - 120, bed + rng.uniform(8, 25) * 60)
    events.sort(key=lambda event: event.at)
    return Plan(target, limit(_tidy(events), target, sun, rules), [])
