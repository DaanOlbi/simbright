from datetime import date, datetime, time, timedelta
from random import Random
from statistics import correlation, mean

import pytest

from custom_components.simbright import habits
from custom_components.simbright.habits import (
    DAY,
    Event,
    default_plan,
    learn_days,
    make_plan,
    to_datetime,
)

from .family import TZ, live, stamp, sun_times

FIRST = date(2026, 11, 2)  # maandag


def learned(log, count=42, first=FIRST, presence=None, simulated=()):
    now = datetime.combine(first + timedelta(days=count), time(12), TZ)
    return learn_days(log, presence or {}, list(simulated), stamp(first, 4), now, TZ)


def plan_for(log, days, target, rng, recent=(), variation=12):
    return make_plan(log, days, target, list(recent), sun_times, TZ, variation, rng)


def as_log(plans):
    log = {}
    for plan in plans:
        for e in plan.events:
            log.setdefault(e.entity_id, []).append(
                [to_datetime(e.at, plan.day, TZ).timestamp(), int(e.on), e.extra]
            )
    return log


def shares(log, days):
    out = {}
    for e in log:
        rows = [habits._profile(log[e], *habits._bounds(d, TZ)) for d in days]
        out[e] = [mean(c) for c in zip(*rows, strict=True)]
    return out


def hours(plan, entity, on):
    return [e.at / 3600 + 4 for e in plan.events if e.entity_id == entity and e.on is on]


@pytest.mark.parametrize("weekend", [False, True])
def test_simulated_days_look_like_real_days(weekend, capsys):
    log = live(FIRST, 42)
    days = learned(log)
    assert len(days) == 42
    rng = Random(3)
    start = FIRST + timedelta(days=42)
    span = [start + timedelta(days=i) for i in range(28)]
    target = [d for d in span if (d.weekday() >= 5) is weekend]
    made = as_log([plan_for(log, days, d, rng) for d in target])
    # Vergelijk met wat het gezin in diezelfde weken echt gedaan zou hebben.
    real = shares(live(start, 28, seed=99), target)
    other = shares(live(start, 28, seed=98), target)
    fake = shares(made, target)
    for entity in real:
        gap = mean(abs(a - b) for a, b in zip(real[entity], fake[entity], strict=True))
        chance = mean(abs(a - b) for a, b in zip(real[entity], other[entity], strict=True))
        corr = correlation(real[entity], fake[entity])
        with capsys.disabled():
            print(
                f"{'weekend' if weekend else 'week':8}{entity:20} gelijkenis {corr:.2f} "
                f"verschil {gap:.3f}, toeval in het gezin zelf {chance:.3f}"
            )
        assert corr > 0.8 and gap < 0.04 and gap < 2.5 * chance + 0.01


def test_days_differ():
    log = live(FIRST, 42)
    days = learned(log)
    rng = Random(5)
    target = FIRST + timedelta(days=42)
    starts = {
        round(hours(plan_for(log, days, target, rng), "light.living", True)[0], 2)
        for _ in range(10)
    }
    assert len(starts) >= 8


def test_order_is_kept_per_device():
    log = live(FIRST, 42)
    days = learned(log)
    rng = Random(8)
    for i in range(150):
        plan = plan_for(log, days, FIRST + timedelta(days=42 + i), rng, variation=30)
        last = {}
        for e in plan.events:
            assert 0 <= e.at < DAY + 60
            assert last.get(e.entity_id) is not e.on
            last[e.entity_id] = e.on
        assert plan.events


def test_party_and_empty_days_do_not_count():
    party, empty = FIRST + timedelta(days=9), [FIRST + timedelta(days=i) for i in (14, 15, 16)]
    days = learned(live(FIRST, 42, party=party, empty=empty))
    by_day = {d.day: d for d in days}
    assert not set(empty) & set(by_day)
    assert by_day[party].typical < 0.2
    normal = [d.typical for d in days if d.day != party]
    assert mean(normal) > 0.7


def test_simulated_and_away_days_are_skipped():
    log = live(FIRST, 14)
    span = [stamp(FIRST + timedelta(days=3), 20), stamp(FIRST + timedelta(days=5), 10)]
    away = {
        "person.a": [
            [stamp(FIRST, 0), 1, {}],
            [stamp(FIRST + timedelta(days=8), 3), 0, {}],
            [stamp(FIRST + timedelta(days=10), 18), 1, {}],
        ]
    }
    got = {d.day for d in learned(log, 14, presence=away, simulated=[span])}
    skipped = {FIRST + timedelta(days=i) for i in (3, 4, 5, 8, 9)}
    assert not got & skipped
    assert len(got) == 14 - len(skipped)


def test_evening_follows_sunset():
    log = live(date(2026, 9, 1), 42)
    days = learned(log, first=date(2026, 9, 1))
    target = date(2026, 11, 3)  # na het winteruur
    rng = Random(1)
    lit = mean(
        hours(plan_for(log, days, target, rng, variation=0), "light.living", True)[-1]
        for _ in range(30)
    )
    sunset = sun_times(target)[1] / 3600 + 4
    bonds = habits.learn_sun(log, days, sun_times, TZ)
    assert bonds["light.living", 1, 1] is True
    learned_at = mean(sun_times(d.day)[1] / 3600 + 4 for d in days[-14:])
    assert learned_at - sunset > 1.5
    assert abs(lit - sunset) < 0.2


def test_clock_habit_does_not_follow_the_sun():
    first = date(2026, 9, 1)
    log = {
        "light.a": [
            x
            for i in range(42)
            for x in (
                [stamp(first + timedelta(days=i), 19 + (i % 3) / 20), 1, {}],
                [stamp(first + timedelta(days=i), 22), 0, {}],
            )
        ]
    }
    days = learned(log, first=first)
    plan = plan_for(log, days, date(2026, 11, 3), Random(1), variation=0)
    assert hours(plan, "light.a", True)[0] == pytest.approx(19.05, abs=0.1)


def test_media_pause_is_not_an_end():
    day = FIRST
    log = {
        "media_player.radio": [
            [stamp(day, 9), 1, {}],
            [stamp(day, 9.5), 0, {}],
            [stamp(day, 9.52), 1, {}],
            [stamp(day, 11), 0, {}],
        ]
    }
    days = learned(log, 1)
    plan = plan_for(log, days, day + timedelta(days=1), Random(1), variation=0)
    assert [e.on for e in plan.events] == [True, False]


def test_nothing_learned():
    assert make_plan({}, [], FIRST, [], sun_times, TZ, 10, Random(1)) is None


def test_default_evening():
    lamps = ["light.a", "light.b", "light.c"]
    for seed in range(60):
        plan = default_plan(lamps, FIRST, sun_times, time(7), time(23), Random(seed))
        ons = [e for e in plan.events if e.on]
        assert ons
        sunset = sun_times(FIRST)[1]
        # Tussen valavond en slapengaan brandt er bijna altijd iets.
        lit = 0
        for step in range(100):
            at = sunset + 1800 + step / 100 * (18.5 * 3600 - sunset - 1800)
            lit += any(e.on for e in habits._states(plan.events, at).values())
        assert lit > 85
        assert not any(e.on for e in habits._states(plan.events, 20.5 * 3600).values())
    assert default_plan([], FIRST, sun_times, time(7), time(23), Random(1)).events == []


def test_splice_has_no_stray_lamp():
    a = [Event(0, "light.a", False), Event(3600, "light.a", True)]
    b = [Event(0, "light.a", False), Event(15 * 3600, "light.a", True)]
    assert [e.on for e in habits._tidy(habits._splice(a, b))] == [False, True, False, True]
