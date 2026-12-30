"""Een verzonnen gezin met vaste gewoontes en dagelijkse variatie."""

from datetime import date, datetime, timedelta
from random import Random
from zoneinfo import ZoneInfo

from astral import LocationInfo
from astral.sun import sun as astral_sun

from custom_components.simbright.habits import Rules, clock_offset

TZ = ZoneInfo("Europe/Brussels")
RULES = Rules(TZ)
HOME = LocationInfo("Brussel", "BE", "Europe/Brussels", 50.85, 4.35)


def sun_times(day):
    times = astral_sun(HOME.observer, date=day, tzinfo=TZ)
    return clock_offset(times["sunrise"], day, RULES), clock_offset(times["sunset"], day, RULES)


def stamp(day, hour):
    """Uren na middernacht van een woondag; 25 is 1 uur 's nachts."""
    naive = datetime.combine(day, datetime.min.time()) + timedelta(hours=hour)
    return naive.replace(tzinfo=TZ).timestamp()


def live(first: date, count: int, seed: int = 1, party: date | None = None, empty=()):
    """Geef het logboek van een aantal dagen."""
    rng = Random(seed)
    log = {
        e: []
        for e in (
            "light.keuken",
            "light.living",
            "light.slaapkamer",
            "light.badkamer",
            "cover.living",
            "media_player.tv",
        )
    }

    def use(entity, day, begin, end, extra=None):
        log[entity] += [[stamp(day, begin), 1, extra or {}], [stamp(day, end), 0, {}]]

    for index in range(count):
        day = first + timedelta(days=index)
        if day in empty:
            continue
        rise, down = (value / 3600 + 4 for value in sun_times(day))
        weekend = day.weekday() >= 5
        up = rng.gauss(9.0 if weekend else 6.75, 0.2)
        bed = rng.gauss(24.2 if weekend else 22.8, 0.3)
        if day == party:
            bed = 27.5
        dusk = down + rng.gauss(0, 0.15)
        use("light.badkamer", day, up, up + rng.uniform(0.2, 0.4))
        if up < rise:
            use("light.keuken", day, up + 0.3, max(up + 0.6, rise + 0.2))
        use("light.keuken", day, max(dusk, rng.gauss(17.8, 0.2)), rng.gauss(19.8, 0.2))
        use("light.living", day, dusk, bed, {"b": 180})
        use(
            "media_player.tv",
            day,
            rng.gauss(20, 0.2),
            bed - rng.uniform(0.1, 0.4),
            {"t": "channel", "i": "all/1", "v": 0.2},
        )
        use("light.slaapkamer", day, bed, bed + rng.uniform(0.2, 0.6))
        use("cover.living", day, max(up, rise), dusk + 0.2)
        if day == party:
            use("light.badkamer", day, 21, 27)
    for entries in log.values():
        entries.sort(key=lambda entry: entry[0])
    return log
