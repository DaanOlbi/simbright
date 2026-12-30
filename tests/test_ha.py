"""Tests in een echte Home Assistant-kern met nagebootste toestellen."""

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.core import State
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,  # noqa: F401
    async_fire_time_changed,
)

from custom_components.simbright import const
from custom_components.simbright.const import DOMAIN
from custom_components.simbright.learner import read_state

from .family import TZ, live, stamp

FIRST = date(2026, 11, 2)
NOW = datetime(2026, 12, 14, 18, 30, tzinfo=TZ)  # maandagavond, na 42 dagen
DEVICES = [
    "light.keuken",
    "light.living",
    "light.slaapkamer",
    "light.badkamer",
    "cover.living",
    "media_player.tv",
]
TV = {"device_class": "tv", "supported_features": 128 | 256 | 512 | 4 | 2048}
SIM = "switch.simbright_simulation"


@pytest.fixture
async def house(hass, freezer, hass_storage):
    await hass.config.async_set_time_zone("Europe/Brussels")
    hass.config.latitude, hass.config.longitude = 50.85, 4.35
    freezer.move_to(NOW)
    calls = []

    def fake(domain, services):
        for service in services:

            async def handle(call, domain=domain, service=service):
                entity = call.data["entity_id"]
                entity = entity[0] if isinstance(entity, list) else entity
                calls.append((entity, service, dict(call.data)))
                old = hass.states.get(entity)
                new = {
                    "turn_on": "on",
                    "turn_off": "off",
                    "open_cover": "open",
                    "close_cover": "closed",
                    "play_media": "playing",
                }.get(service)
                if new and old:
                    attrs = dict(old.attributes)
                    attrs |= {k: v for k, v in call.data.items() if k == "brightness"}
                    if "media_content_id" in call.data:
                        attrs["media_content_id"] = call.data["media_content_id"]
                    hass.states.async_set(entity, new, attrs)

            hass.services.async_register(domain, service, handle)

    fake("light", ["turn_on", "turn_off"])
    fake("cover", ["open_cover", "close_cover"])
    fake("media_player", ["turn_on", "turn_off", "volume_set", "select_source", "play_media"])
    for e in DEVICES[:4]:
        hass.states.async_set(e, "off")
    hass.states.async_set("cover.living", "open")
    hass.states.async_set("media_player.tv", "off", TV)
    hass.states.async_set("person.bewoner", "home")
    hass.states.async_set("person.partner", "home")

    async def setup(learned=True, stored=None, **options):
        entry = MockConfigEntry(
            domain=DOMAIN,
            version=2,
            title="SimBright",
            options={
                "devices": DEVICES,
                "persons": ["person.bewoner", "person.partner"],
                "away_delay": 60,
                "linger": 10,
                "variation": 12,
                "wake": "07:00:00",
                "bedtime": "23:00:00",
                **options,
            },
        )
        data = (
            stored or {"learner": {"since": stamp(FIRST, 4), "log": live(FIRST, 42)}}
            if learned
            else None
        )
        if data:
            hass_storage[f"{DOMAIN}.{entry.entry_id}"] = {
                "version": 1,
                "minor_version": 1,
                "key": f"{DOMAIN}.{entry.entry_id}",
                "data": data,
            }
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        return entry

    async def run(minutes, step=1):
        for _ in range(int(minutes / step)):
            freezer.tick(timedelta(minutes=step))
            async_fire_time_changed(hass)
            await hass.async_block_till_done(wait_background_tasks=True)

    setup.run, setup.calls = run, calls
    return setup


def leave(hass):
    hass.states.async_set("person.bewoner", "not_home")
    hass.states.async_set("person.partner", "Werk")


async def test_leaves_and_comes_home(hass, house):
    await house()
    assert hass.states.get("sensor.simbright_learned_days").state == "42"
    assert hass.states.get("sensor.simbright_status").state == "ready"
    leave(hass)
    await house.run(50)
    # Van zone wisselen is geen nieuw vertrek.
    hass.states.async_set("person.partner", "not_home")
    assert hass.states.get(SIM).state == "off" and not house.calls
    await house.run(15)
    assert hass.states.get(SIM).state == "on"
    assert hass.states.get("sensor.simbright_status").state == "simulating"
    await house.run(60)  # 20.35 uur
    assert hass.states.get("light.living").state == "on"
    assert hass.states.get("light.living").attributes["brightness"] == 180
    assert hass.states.get("cover.living").state == "closed"
    await house.run(35)
    assert hass.states.get("media_player.tv").state == "playing"
    play = next(c for c in house.calls if c[1] == "play_media")
    assert play[2]["media_content_id"] == "all/1" and play[2]["media_content_type"] == "channel"

    hass.states.async_set("person.bewoner", "home")
    await hass.async_block_till_done()
    assert hass.states.get(SIM).state == "off"
    assert hass.states.get("light.living").state == "on"  # niet in het donker thuiskomen
    await house.run(2)
    hass.states.async_set("light.living", "off")
    hass.states.async_set("light.living", "on")  # zelf aangestoken
    await house.run(12)
    assert hass.states.get("light.living").state == "on"
    assert hass.states.get("media_player.tv").state == "off"
    assert hass.states.get("cover.living").state == "closed"


async def test_long_holiday_never_repeats_itself(hass, house):
    entry = await house()
    leave(hass)
    await house.run(9 * 1440, step=5)
    sim = entry.runtime_data
    assert sim.active and not sim.failures
    evenings = [c for c in house.calls if c[0] == "light.slaapkamer" and c[1] == "turn_on"]
    assert 8 <= len(evenings) <= 12
    # De nagebootste dagen tellen niet als gebruik, ook niet terwijl het nog loopt.
    assert int(hass.states.get("sensor.simbright_learned_days").state) == 42
    hass.states.async_set("person.bewoner", "home")
    await hass.async_block_till_done()
    await house.run(1440, step=30)
    assert int(hass.states.get("sensor.simbright_learned_days").state) <= 42


async def test_restart_continues(hass, house, hass_storage):
    entry = await house()
    leave(hass)
    await house.run(100)
    plan = entry.runtime_data._plan
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    again = entry.runtime_data
    assert again.active and again._plan.sources == plan.sources
    assert [e.at for e in again._plan.events] == [e.at for e in plan.events]
    await house.run(5)
    assert hass.states.get("light.living").state == "on"
    # Iemand kwam thuis terwijl Home Assistant uit stond.
    assert await hass.config_entries.async_unload(entry.entry_id)
    hass.states.async_set("person.bewoner", "home")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(SIM).state == "off"


async def test_manual_start_at_home_and_stop_while_away(hass, house):
    await house()
    await hass.services.async_call("switch", "turn_on", {"entity_id": SIM}, blocking=True)
    assert hass.states.get(SIM).state == "on"
    leave(hass)
    await house.run(120)
    assert hass.states.get(SIM).state == "on"
    await hass.services.async_call("switch", "turn_off", {"entity_id": SIM}, blocking=True)
    await house.run(180)
    assert hass.states.get(SIM).state == "off"  # niet meteen terug beginnen
    hass.states.async_set("person.bewoner", "home")
    await hass.async_block_till_done()
    leave(hass)
    await house.run(65)
    assert hass.states.get(SIM).state == "on"


async def test_auto_off_and_unknown_person(hass, house):
    await house()
    hass.states.async_set("person.bewoner", "not_home")
    hass.states.async_set("person.partner", "unknown")
    await house.run(120)
    assert hass.states.get(SIM).state == "off"
    auto = "switch.simbright_start_automatically"
    await hass.services.async_call("switch", "turn_off", {"entity_id": auto}, blocking=True)
    leave(hass)
    await house.run(120)
    assert hass.states.get(SIM).state == "off"
    await hass.services.async_call("switch", "turn_on", {"entity_id": auto}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(SIM).state == "on"


async def test_nothing_learned_still_gives_an_evening(hass, house):
    await house(learned=False)
    assert hass.states.get("sensor.simbright_status").state == "learning"
    leave(hass)
    await house.run(300)
    assert any(c[1] == "turn_on" and c[0].startswith("light.") for c in house.calls)
    await house.run(240)
    assert all(hass.states.get(e).state == "off" for e in DEVICES[:4])
    assert not [c for c in house.calls if c[0].startswith(("cover", "media"))]


async def test_tv_with_helper_media_and_repeat(hass, house, freezer):
    hass.states.async_set("media_player.tv", "unavailable")
    woken = []

    async def wake(call):
        woken.append(call.data["entity_id"])
        hass.states.async_set("media_player.tv", "on", TV)

    hass.services.async_register("homeassistant", "turn_on", wake)
    entry = await house(
        device_settings={
            "media_player.tv": {
                "media": {
                    "media_content_id": "media-source://film",
                    "media_content_type": "video/mp4",
                },
                "volume": 15,
                "on_entity": "script.tv_aan",
            }
        }
    )
    leave(hass)
    await house.run(170)
    assert woken == ["script.tv_aan"]
    assert not entry.runtime_data.failures
    plays = [c for c in house.calls if c[1] == "play_media"]
    assert len(plays) == 1 and plays[0][2]["media_content_id"] == "media-source://film"
    assert next(c for c in house.calls if c[1] == "volume_set")[2]["volume_level"] == 0.15
    # Dimmen of volume wijzigen mag de film niet herstarten; het einde wel.
    with patch.object(hass.loop, "time", return_value=hass.loop.time() + 4000):
        hass.states.async_set("media_player.tv", "idle", TV)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert len([c for c in house.calls if c[1] == "play_media"]) == 2


async def test_tv_that_cannot_turn_on_is_reported(hass, house):
    hass.states.async_set("media_player.tv", "off", TV | {"supported_features": 256 | 512})
    entry = await house()
    leave(hass)
    await house.run(170)
    assert "media_player.tv" in entry.runtime_data.failures
    assert "media_player.tv" in hass.states.get("sensor.simbright_status").attributes["failures"]
    assert hass.states.get("light.living").state == "on"


async def test_live_learning(hass, house, freezer):
    entry = await house(learned=False)
    for _ in range(3):
        await house.run(60, step=30)
        hass.states.async_set("light.living", "on", {"brightness": 100})
        await house.run(1)
        hass.states.async_set("light.living", "unavailable")
        hass.states.async_set("light.living", "on", {"brightness": 104})
        await house.run(120, step=30)
        hass.states.async_set("light.living", "off")
        await house.run(1440 - 181, step=30)
    log = entry.runtime_data.learner.log["light.living"]
    assert [x[1] for x in log] == [0, 1, 0, 1, 0, 1, 0]
    assert len(entry.runtime_data.learner.learned_days()) == 2


async def test_preview(hass, house):
    await house()
    result = await hass.services.async_call(
        DOMAIN, "preview", {"date": "2026-12-19"}, blocking=True, return_response=True
    )
    assert result["date"] == "2026-12-19" and result["events"]
    assert all(date.fromisoformat(d).weekday() >= 5 for d in result["based_on"])
    assert not house.calls


@pytest.mark.parametrize(
    ("entity", "state", "attrs", "expected"),
    [
        ("media_player.tv", "idle", {"device_class": "tv"}, 1),
        ("media_player.box", "idle", {}, 0),
        ("media_player.box", "paused", {}, 0),
        ("cover.a", "opening", {}, None),
        ("light.a", "unavailable", {}, None),
    ],
)
def test_read_state(entity, state, attrs, expected):
    result = read_state(State(entity, state, attrs))
    assert (result[0] if result else None) == expected


BEHAVIOR = {"away_delay": 30, "on_return": "turn_off", "linger": 5, "variation": 10, "spread": 60}
LEARNING = {
    "keep_days": 30,
    "enough_days": 5,
    "free_days": ["sun", "mon"],
    "mix": False,
    "day_start": "05:00:00",
    "fallback": True,
    "wake": "07:00:00",
    "bedtime": "23:00:00",
}


async def test_config_and_options_flow(hass, house):
    flow = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await flow.async_configure(result["flow_id"], {"devices": []})
    assert result["errors"] == {"devices": "no_devices"}
    hass.states.async_set("switch.vakantie", "off")
    result = await flow.async_configure(
        result["flow_id"], {"devices": ["switch.vakantie"], "away_entities": ["switch.vakantie"]}
    )
    assert result["errors"] == {"away_entities": "also_device"}
    result = await flow.async_configure(
        result["flow_id"],
        {
            "devices": ["light.living", "light.keuken", "media_player.tv"],
            "persons": ["person.bewoner"],
            "away_entities": ["switch.vakantie"],
        },
    )
    assert result["step_id"] == "behavior"
    result = await flow.async_configure(
        result["flow_id"], BEHAVIOR | {"away_match": "any", "window_start": "17:00:00"}
    )
    assert result["errors"] == {"window_end": "half_window"}
    result = await flow.async_configure(
        result["flow_id"],
        BEHAVIOR | {"away_match": "any", "window_start": "17:00:00", "window_end": "01:00:00"},
    )
    assert result["step_id"] == "learning"
    result = await flow.async_configure(result["flow_id"], LEARNING)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    await hass.async_block_till_done()
    rules = entry.runtime_data.rules
    assert rules.away_any and not rules.mix and rules.free_days == {6, 0}
    assert (rules.keep_days, rules.day_start.hour, rules.window[1].hour) == (30, 5, 1)

    options = hass.config_entries.options

    async def menu(choice):
        result = await options.async_init(entry.entry_id)
        assert result["type"] is FlowResultType.MENU
        return await options.async_configure(result["flow_id"], {"next_step_id": choice})

    # Twee lampen tegelijk, daarna een tv.
    result = await menu("device")
    wrong = await options.async_configure(
        result["flow_id"], {"devices": ["light.living", "media_player.tv"]}
    )
    assert wrong["errors"] == {"devices": "one_kind"}
    result = await options.async_configure(
        result["flow_id"], {"devices": ["light.living", "light.keuken"]}
    )
    result = await options.async_configure(
        result["flow_id"],
        {"variation": 0, "max_on": 120, "brightness": 40, "follow_sun": "never", "only_dark": True},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    own = entry.runtime_data.rules.device("light.keuken")
    assert (own.variation, own.max_on, own.follow_sun, own.only_dark) == (0, 120, "never", True)

    result = await menu("device")
    result = await options.async_configure(result["flow_id"], {"devices": ["media_player.tv"]})
    media = {"entity_id": "media_player.box", "media_content_id": "x", "media_content_type": "m"}
    result = await options.async_configure(result["flow_id"], {"media": media})
    assert result["errors"] == {"media": "other_player"}
    result = await options.async_configure(
        result["flow_id"], {"media": media | {"entity_id": "media_player.tv"}, "volume": 0}
    )
    await hass.async_block_till_done()
    assert entry.options["device_settings"]["media_player.tv"]["volume"] == 0

    # Alles terug op standaard wist de eigen instellingen.
    result = await menu("device")
    result = await options.async_configure(result["flow_id"], {"devices": ["light.keuken"]})
    await options.async_configure(result["flow_id"], {"follow_sun": "learn", "only_dark": False})
    await hass.async_block_till_done()
    assert set(entry.options["device_settings"]) == {"light.living", "media_player.tv"}

    # De uren weer leegmaken, en een toestel en de bewoners weglaten.
    result = await menu("behavior")
    await options.async_configure(result["flow_id"], BEHAVIOR | {"away_match": "all"})
    await hass.async_block_till_done()
    assert entry.runtime_data.rules.window is None
    result = await menu("devices")
    await options.async_configure(result["flow_id"], {"devices": ["light.living"]})
    await hass.async_block_till_done()
    assert set(entry.options["device_settings"]) == {"light.living"}
    assert entry.runtime_data.sources_of_presence == []
    result = await menu("learning")
    await options.async_configure(result["flow_id"], LEARNING | {"keep_days": 90})
    await hass.async_block_till_done()
    assert entry.runtime_data.rules.keep_days == 90


async def test_upgrade_from_0_1_0(hass, house):
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        options={
            "devices": DEVICES,
            "persons": ["person.bewoner"],
            "away_delay": 25,
            "linger": 3,
            "variation": 8,
            "wake": "06:00:00",
            "bedtime": "22:00:00",
            "players": {"media_player.tv": {"volume": 15}},
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.version == 2 and "players" not in entry.options
    assert entry.options["device_settings"] == {"media_player.tv": {"volume": 15}}
    sim = entry.runtime_data
    assert sim.options["away_delay"] == 25 and sim.rules.variation == 8
    assert sim.rules.keep_days == 56 and sim.rules.free_days == {5, 6}


async def test_alarm_decides(hass, house):
    alarm = "alarm_control_panel.huis"
    hass.states.async_set(alarm, "disarmed")
    await house(persons=[], away_entities=[alarm], away_delay=5, on_return="leave")
    hass.states.async_set(alarm, "arming")
    await house.run(10)
    assert hass.states.get(SIM).state == "off"
    hass.states.async_set(alarm, "armed_away")
    await house.run(120)
    assert hass.states.get(SIM).state == "on"
    assert hass.states.get("light.living").state == "on"
    hass.states.async_set(alarm, "triggered")
    await house.run(5)
    assert hass.states.get(SIM).state == "on"
    hass.states.async_set(alarm, "disarmed")
    await house.run(60)
    assert hass.states.get(SIM).state == "off"
    assert hass.states.get("light.living").state == "on"


async def test_device_settings_are_used(hass, house):
    await house(
        window_start="19:00:00",
        window_end="21:00:00",
        device_settings={
            "light.living": {"brightness": 40, "variation": 0},
            "media_player.tv": {"window_start": "22:00:00", "window_end": "22:30:00"},
        },
    )
    leave(hass)
    await house.run(75)
    assert hass.states.get("light.living").attributes["brightness"] == 102
    await house.run(80)  # 21.05 uur
    assert hass.states.get("light.living").state == "off"
    assert hass.states.get("media_player.tv").state == "off"
    await house.run(100)
    calls = [c[1] for c in house.calls if c[0] == "media_player.tv"]
    assert "play_media" in calls and calls[-1] == "turn_off"


async def test_changing_options_while_running(hass, house):
    entry = await house()
    leave(hass)
    await house.run(100)
    assert hass.states.get("light.living").state == "on"
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            "device_settings": {
                "light.living": {"window_start": "10:00:00", "window_end": "11:00:00"}
            },
        },
    )
    await hass.config_entries.async_reload(entry.entry_id)
    await house.run(5)
    assert hass.states.get(SIM).state == "on"
    assert hass.states.get("light.living").state == "off"


async def test_forget_a_day(hass, house):
    entry = await house()
    await hass.services.async_call(DOMAIN, "forget", {"date": "2026-12-05"}, blocking=True)
    days = {d.day for d in entry.runtime_data.learner.learned_days()}
    assert len(days) == 41 and date(2026, 12, 5) not in days


async def test_no_fallback(hass, house):
    await house(learned=False, fallback=False)
    leave(hass)
    await house.run(300)
    assert hass.states.get(SIM).state == "on" and not house.calls


def test_translations_complete():
    base = Path(__file__).parent.parent / "custom_components" / DOMAIN
    flow = (base / "config_flow.py").read_text()

    def keys(node):
        return {k: keys(v) for k, v in node.items()} if isinstance(node, dict) else None

    nl, en, strings = (
        json.loads((base / f).read_text())
        for f in ("translations/nl.json", "translations/en.json", "strings.json")
    )
    assert keys(nl) == keys(en) and en == strings
    texts = json.dumps(nl)
    for name in re.findall(r"CONF_[A-Z_]+", flow):
        if name != "CONF_DEVICE_SETTINGS":
            assert f'"{getattr(const, name)}"' in texts, name
