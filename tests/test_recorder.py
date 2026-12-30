from datetime import timedelta

from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.simbright.const import DOMAIN


async def test_history_is_imported(recorder_mock, enable_custom_integrations, hass, freezer):
    start = dt_util.utcnow()
    for day in range(5):
        for hour, state in ((17, "on"), (22, "off")):
            freezer.move_to(start + timedelta(days=day, hours=hour))
            hass.states.async_set(
                "light.living", state, {"brightness": 90} if state == "on" else {}
            )
            await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    freezer.move_to(start + timedelta(days=5, hours=12))
    entry = MockConfigEntry(
        domain=DOMAIN, version=3, options={"devices": ["light.living"], "persons": []}
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    log = entry.runtime_data.learner.log["light.living"]
    assert [x[1] for x in log] == [1, 0] * 5
    assert log[0][2] == {"b": 90}
    assert len(entry.runtime_data.learner.learned_days()) >= 3
    # Opnieuw inlezen verdubbelt niets.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.learner.log["light.living"] == log
