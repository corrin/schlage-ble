from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.schlage_ble import async_setup_entry
from custom_components.schlage_ble.config_flow import Flow
from custom_components.schlage_ble.runtime import Runtime
from schlage_ble.lock import Event


@pytest.fixture
def entry(hass):
    item = MockConfigEntry(
        domain="schlage_ble", title="Test", data={"address": "00:11:22:33:44:55"}
    )
    item.add_to_hass(hass)
    return item


async def test_preflight(hass):
    link = AsyncMock()

    @asynccontextmanager
    async def connect(*args):
        yield link

    with patch("custom_components.schlage_ble.config_flow.connect", connect):
        flow = Flow()
        flow.hass = hass
        flow.context = {"source": "user"}
        flow.handler = "schlage_ble"
        result = await flow.async_step_user(
            {"address": "00:11:22:33:44:55", "name": "Test"}
        )
        assert result["data"] == {"address": "00:11:22:33:44:55"}
        link.open.assert_awaited_once_with()
        link.exchange.assert_not_called()


async def test_unpaired(hass, entry):
    with patch("custom_components.schlage_ble.runtime.connect") as connect:
        assert await async_setup_entry(hass, entry)
        assert not entry.runtime_data.loaded
        connect.assert_not_called()


async def test_history(hass, entry):
    rt = Runtime(hass, entry)
    rt.names = {"a": "Guest"}
    seen = []

    async def listener(event):
        seen.append(event.data)

    hass.bus.async_listen("schlage_ble_activity", listener)
    await rt.record([Event(1700000000, n, "a", None) for n in (2, 3, 4, 3, 7, 6)])
    await hass.async_block_till_done()
    assert len(seen) == 6 and seen[0]["name"] == "Guest" and seen[1]["name"] is None
    restarted = Runtime(hass, entry)
    await restarted.record([])
    await hass.async_block_till_done()
    assert len(seen) == 6 and restarted.last["sequence"] == 6


async def test_logbook(hass, entry):
    from homeassistant.components.logbook import LOGBOOK_ENTRY_MESSAGE
    from homeassistant.core import Event as BusEvent

    from custom_components.schlage_ble.logbook import async_describe_events

    registrations = {}
    async_describe_events(
        hass, lambda domain, event, describe: registrations.update({event: describe})
    )
    render = registrations["schlage_ble_activity"]
    data = {
        "entry_id": entry.entry_id,
        "action": "unlocked_by_code",
        "occurred_at": "2026-01-01T01:02:03+00:00",
        "name": "Guest",
    }
    assert (
        "unlocked by code (Guest)"
        in render(BusEvent("schlage_ble_activity", data))[LOGBOOK_ENTRY_MESSAGE]
    )


async def test_active_entry(hass, entry):
    from custom_components.schlage_ble.lock import Bolt
    from custom_components.schlage_ble.sensor import Reading
    from schlage_ble.lock import State

    lock = AsyncMock()
    lock.state.return_value = State(True, False, 87)
    lock.codes.return_value = []

    @asynccontextmanager
    async def connected(self):
        yield lock

    with patch.object(Runtime, "locked_session", connected):
        rt = Runtime(hass, entry)
        await rt.async_refresh()
        assert rt.last_update_success and Bolt(rt).is_locked
        assert Reading(rt, "battery").native_value == 87
        lock.read_history.assert_awaited_once()
        rt.refresh_names = True
        lock.codes.side_effect = ValueError
        await rt.async_refresh()
        assert lock.read_history.await_count == 2


async def test_options(hass, entry):
    from custom_components.schlage_ble.config_flow import Options

    entry.runtime_data = Runtime(hass, entry)
    flow = Options()
    flow.hass = hass
    flow.handler = entry.entry_id
    assert (await flow.async_step_init())["step_id"] == "owner"
    await entry.runtime_data.keys.async_save({"stage": "claiming"})
    assert (await flow.async_step_init())["reason"] == "uncertain"
    await entry.runtime_data.keys.async_save({"stage": "ready"})
    assert (await flow.async_step_init())["step_id"] == "manage"


async def test_silent_storage_error(hass, entry):
    rt = Runtime(hass, entry)
    with (
        patch.object(rt.keys, "async_save", AsyncMock()),
        pytest.raises(OSError, match="persisted"),
    ):
        await rt.save_owner({"stage": "pairing"})


@pytest.mark.parametrize("delay", [240, 0])
async def test_restore_delay(hass, entry, tmp_path, delay):
    import json

    rt = Runtime(hass, entry)
    lock = AsyncMock()
    lock.setting.return_value = 0

    @asynccontextmanager
    async def session():
        yield lock

    path = tmp_path / "restore.json"
    path.write_text(
        json.dumps(
            {
                "address": rt.address,
                "access_codes": [],
                "remove_defaults": [],
                "auto_lock_seconds": delay,
            }
        )
    )
    with (
        patch.object(type(hass.config), "path", return_value=str(path)),
        patch.object(rt, "locked_session", session),
        patch.object(rt, "async_request_refresh", AsyncMock()),
        patch("custom_components.schlage_ble.runtime.restore", AsyncMock()) as apply,
    ):
        if delay:
            await rt.restore()
            apply.assert_awaited_once()
            lock.set_auto_lock.assert_awaited_once_with(delay)
            assert not path.exists()
        else:
            with pytest.raises(ValueError):
                await rt.restore()
            apply.assert_not_called()
            assert path.exists()
