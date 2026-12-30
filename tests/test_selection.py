"""Toestellen kiezen per type, ruimte, label of groep, met uitzonderingen."""

from datetime import timedelta

import pytest
from homeassistant import config_entries
from homeassistant.const import EntityCategory
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
from homeassistant.helpers import label_registry as lr
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.simbright.const import DOMAIN
from custom_components.simbright.selection import match, resolve


@pytest.fixture
def home(hass):
    """Twee verdiepingen, een paar ruimtes, labels op alle niveaus en een groep."""
    floors, areas = fr.async_get(hass), ar.async_get(hass)
    labels, entities = lr.async_get(hass), er.async_get(hass)
    ids = {}
    for name in ("Avond", "Straatkant"):
        ids[name] = labels.async_create(name).label_id
    ids["boven"] = floors.async_create("Boven").floor_id
    ids["living"] = areas.async_create("Living").id
    ids["slaapkamer"] = areas.async_create(
        "Slaapkamer", floor_id=ids["boven"], labels={ids["Straatkant"]}
    ).id
    owner = MockConfigEntry(domain="test")
    owner.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=owner.entry_id, identifiers={("test", "1")}
    )
    dr.async_get(hass).async_update_device(device.id, area_id=ids["living"], labels={ids["Avond"]})

    def add(entity_id, state="off", area=None, label=None, cls=None, via=None, **extra):
        domain, name = entity_id.split(".")
        entities.async_get_or_create(
            domain,
            extra.pop("platform", "test"),
            name,
            suggested_object_id=name,
            original_device_class=cls,
            device_id=via,
            **extra,
        )
        entities.async_update_entity(
            entity_id, area_id=ids.get(area), labels={ids[label]} if label else set()
        )
        hass.states.async_set(entity_id, state, {"device_class": cls} if cls else {})

    add("light.living", area="living")
    add("light.hanglamp", via=device.id)
    add("light.bed", area="slaapkamer")
    add("light.gang", label="Avond")
    add("light.verborgen", hidden_by=er.RegistryEntryHider.USER)
    add("switch.instelling", area="living", entity_category=EntityCategory.CONFIG)
    add("switch.kerstboom", area="living")
    add("cover.raam", "open", area="living", cls="shutter")
    add("cover.poort", "closed", area="living", cls="garage")
    add("media_player.tv", area="living", cls="tv")
    add("media_player.radio", area="slaapkamer", cls="speaker")
    hass.states.async_set("light.yaml", "off")
    hass.states.async_set("group.beneden", "off", {"entity_id": ["light.living", "group.klein"]})
    hass.states.async_set("group.klein", "off", {"entity_id": ["switch.kerstboom", "sensor.x"]})
    ids["add"] = add
    return ids


def test_match(hass, home):
    lights = ["light.bed", "light.gang", "light.hanglamp", "light.living", "light.yaml"]
    assert match(hass, {"types": ["light"]}) == lights
    assert match(hass, {"types": ["light"], "areas": [home["living"]]}) == [
        "light.hanglamp",
        "light.living",
    ]
    # Label op het toestel, op zijn apparaat en op zijn ruimte.
    assert match(hass, {"labels": [home["Avond"]]}) == ["light.gang", "light.hanglamp"]
    assert match(hass, {"labels": [home["Straatkant"]]}) == ["light.bed", "media_player.radio"]
    assert match(hass, {"floors": [home["boven"]], "types": ["speaker"]}) == ["media_player.radio"]
    assert match(hass, {"types": ["tv"]}) == ["media_player.tv"]
    # Een groep in een groep; iets wat geen toestel is, valt weg.
    assert match(hass, {"groups": ["group.beneden"]}) == ["light.living", "switch.kerstboom"]
    assert match(hass, {"groups": ["group.beneden"], "types": ["switch"]}) == ["switch.kerstboom"]
    # Nooit vanzelf: poorten, instellingen van een toestel, en wat de aanwezigheid aangeeft.
    living = match(hass, {"areas": [home["living"]]}, reserved=["switch.kerstboom"])
    assert living == ["cover.raam", "light.hanglamp", "light.living", "media_player.tv"]
    assert match(hass, {}) == []


def test_exceptions_and_priority(hass, home):
    options = {
        "devices": ["light.gang", "cover.poort"],
        "persons": [],
        "device_settings": {"light.gang": {"max_on": 7}},
    }
    everything = {
        "types": ["light", "cover"],
        "exclude": ["light.yaml"],
        "settings": {"brightness": 50, "max_on": 100, "variation": 5},
        "device_settings": {"light.bed": {"max_on": 20}},
    }
    living = {
        "types": ["light"],
        "areas": [home["living"]],
        "settings": {"brightness": 80, "follow_sun": "learn"},
    }
    # De volgorde van toevoegen speelt geen rol: de kleinste keuze weegt zwaarder.
    for selections in (
        [("Alles", everything), ("Living", living)],
        [("Living", living), ("Alles", everything)],
    ):
        chosen = resolve(hass, options, selections)
        got = chosen.settings
        assert got["light.living"] == {
            "brightness": 80,
            "max_on": 100,
            "variation": 5,
            "follow_sun": "learn",
        }
        assert got["light.bed"] == {"brightness": 50, "max_on": 20, "variation": 5}
        assert got["light.gang"]["max_on"] == 7
        assert got["cover.raam"] == {"variation": 5}  # helderheid past niet bij een rolluik
        assert "light.yaml" not in got
        assert got["cover.poort"] == {}  # zelf gekozen mag wel
        assert chosen.origin["light.living"] == ["Alles", "Living"]


def test_excluded_in_one_but_not_the_other(hass, home):
    chosen = resolve(
        hass,
        {},
        [
            ("a", {"types": ["light"], "exclude": ["light.living"]}),
            ("b", {"areas": [home["living"]]}),
        ],
    )
    assert chosen.origin["light.living"] == ["b"]


async def settle(hass, freezer):
    for _ in range(3):
        freezer.tick(timedelta(seconds=6))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()


async def test_flow_and_new_devices_join(hass, home, freezer):
    flow = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    lamp_label = lr.async_get(hass).async_create("Leeg").label_id
    result = await flow.async_configure(result["flow_id"], {"labels": [lamp_label]})
    assert result["errors"] == {"base": "nothing_matched"}
    result = await flow.async_configure(
        result["flow_id"], {"types": ["light"], "areas": [home["living"]]}
    )
    assert result["step_id"] == "behavior"
    result = await flow.async_configure(result["flow_id"], {})
    result = await flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    await hass.async_block_till_done()
    assert [s.title for s in entry.subentries.values()] == ["Lights · Living"]
    assert set(entry.runtime_data.devices) == {"light.living", "light.hanglamp"}

    # Een tweede keuze, met uitzondering en eigen instelling.
    subs = hass.config_entries.subentries
    result = await subs.async_init(
        (entry.entry_id, "selection"), context={"source": config_entries.SOURCE_USER}
    )
    result = await subs.async_configure(result["flow_id"], {})
    assert result["errors"] == {"base": "no_criteria"}
    result = await subs.async_configure(
        result["flow_id"], {"name": "Avondlampen", "labels": [home["Avond"]]}
    )
    assert result["step_id"] == "exceptions"
    assert result["description_placeholders"]["count"] == "2"
    wrong = await subs.async_configure(
        result["flow_id"], {"exclude": ["light.gang", "light.hanglamp"]}
    )
    assert wrong["errors"] == {"base": "nothing_left"}
    result = await subs.async_configure(result["flow_id"], {"exclude": ["light.hanglamp"]})
    result = await subs.async_configure(result["flow_id"], {"brightness": 30})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    sim = entry.runtime_data
    assert sim.settings["light.gang"] == {"brightness": 30}
    assert sim.settings["light.hanglamp"] == {}
    sensor = hass.states.get("sensor.simbright_devices")
    assert sensor.state == "3"
    assert sensor.attributes["devices"]["light.gang"] == ["Avondlampen"]

    # Een nieuwe lamp met het label doet vanzelf mee, en ook weer niet meer.
    home["add"]("light.nieuw", label="Avond")
    await settle(hass, freezer)
    assert entry.runtime_data.settings["light.nieuw"] == {"brightness": 30}
    er.async_get(hass).async_update_entity("light.nieuw", labels=set())
    await settle(hass, freezer)
    assert "light.nieuw" not in entry.runtime_data.settings
    assert "light.nieuw" in entry.runtime_data.learner.log  # wat geleerd is, blijft

    # Achteraf één toestel binnen de keuze apart instellen.
    second = next(s for s in entry.subentries.values() if s.title == "Avondlampen")

    async def adjust(step):
        result = await subs.async_init(
            (entry.entry_id, "selection"),
            context={"source": "reconfigure", "subentry_id": second.subentry_id},
        )
        assert result["type"] is FlowResultType.MENU
        return await subs.async_configure(result["flow_id"], {"next_step_id": step})

    result = await adjust("device")
    result = await subs.async_configure(result["flow_id"], {"devices": ["light.gang"]})
    result = await subs.async_configure(result["flow_id"], {"max_on": 15})
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.runtime_data.settings["light.gang"] == {"brightness": 30, "max_on": 15}

    # De uitzondering terug opheffen; naam en instellingen blijven.
    result = await adjust("exceptions")
    await subs.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    assert entry.runtime_data.settings["light.hanglamp"] == {"brightness": 30}
    result = await adjust("criteria")
    await subs.async_configure(result["flow_id"], {"types": ["light"], "labels": [home["Avond"]]})
    await hass.async_block_till_done()
    assert entry.subentries[second.subentry_id].title == "Lights · Avond"
    assert entry.runtime_data.settings["light.gang"] == {"brightness": 30, "max_on": 15}

    hass.config_entries.async_remove_subentry(entry, second.subentry_id)
    await hass.async_block_till_done()
    assert set(entry.runtime_data.devices) == {"light.living", "light.hanglamp"}


async def test_group_that_loads_late_or_changes(hass, home, freezer):
    group = hass.states.get("group.beneden")
    hass.states.async_remove("group.beneden")
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        options={"devices": []},
        subentries_data=[
            {
                "data": {"groups": ["group.beneden"]},
                "subentry_type": "selection",
                "title": "Groep",
                "unique_id": None,
            }
        ],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass, freezer)
    assert entry.runtime_data.devices == []
    hass.states.async_set("group.beneden", "off", group.attributes)
    await settle(hass, freezer)
    assert set(entry.runtime_data.devices) == {"light.living", "switch.kerstboom"}
    # Even weg is geen lege groep.
    hass.states.async_set("group.beneden", "unavailable")
    await settle(hass, freezer)
    assert set(entry.runtime_data.devices) == {"light.living", "switch.kerstboom"}
    hass.states.async_set("group.beneden", "off", {"entity_id": ["light.bed"]})
    await settle(hass, freezer)
    assert entry.runtime_data.devices == ["light.bed"]


async def test_upgrade_from_0_2_0(hass, home):
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        options={
            "devices": ["light.bed"],
            "device_settings": {"light.bed": {"only_dark": True, "max_on": 9}},
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.version == 3
    assert entry.runtime_data.settings == {"light.bed": {"only_dark": "yes", "max_on": 9}}
    assert entry.runtime_data.rules.device("light.bed").only_dark
