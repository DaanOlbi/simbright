"""Tests in een echte Home Assistant-kern met nagebootste toestellen."""

from datetime import date, datetime, timedelta
from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.core import State
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,  # noqa: F401
    async_fire_time_changed,
)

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
            title="SimBright",
            options={
                "devices": DEVICES,
                "persons": ["person.bewoner", "person.partner"],
                "away_delay": 60,
                "linger": 10,
                "variation": 12,
                "wake": "07:00:00",
                "bedtime": "23:00:00",
                "players": {},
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
        players={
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
        ("person.a", "Werk", {}, 0),
    ],
)
def test_read_state(entity, state, attrs, expected):
    result = read_state(State(entity, state, attrs))
    assert (result[0] if result else None) == expected


async def test_config_and_options_flow(hass, house):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    flow = hass.config_entries.flow
    result = await flow.async_configure(result["flow_id"], {"devices": [], "persons": []})
    assert result["errors"] == {"devices": "no_devices"}
    result = await flow.async_configure(
        result["flow_id"],
        {"devices": ["light.living", "media_player.tv"], "persons": ["person.bewoner"]},
    )
    assert result["step_id"] == "behavior"
    result = await flow.async_configure(
        result["flow_id"],
        {"away_delay": 30, "linger": 5, "variation": 10, "wake": "07:00:00", "bedtime": "23:00:00"},
    )
    assert result["step_id"] == "player"
    media = {
        "entity_id": "media_player.box",
        "media_content_id": "x",
        "media_content_type": "music",
    }
    result = await flow.async_configure(result["flow_id"], {"media": media})
    assert result["errors"] == {"media": "other_player"}
    result = await flow.async_configure(
        result["flow_id"], {"media": media | {"entity_id": "media_player.tv"}, "volume": 20}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.options["players"]["media_player.tv"]["volume"] == 20
    await hass.async_block_till_done()

    options = hass.config_entries.options
    result = await options.async_init(entry.entry_id)
    result = await options.async_configure(result["flow_id"], {"devices": ["light.living"]})
    result = await options.async_configure(
        result["flow_id"], {"linger": 5, "variation": 10, "wake": "07:00:00", "bedtime": "23:00:00"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options["persons"] == [] and entry.options["players"] == {}
    assert hass.states.get("switch.simbright_start_automatically").state == "unavailable"
