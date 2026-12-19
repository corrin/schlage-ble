import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import pytest
from test_lock import Sim
from test_session import OWNER, P

from schlage_ble.lock import Lock
from schlage_ble.recovery import commission, restore
from schlage_ble.session import Declined, dumps
from schlage_ble.transport import ProtocolError


@asynccontextmanager
async def connect():
    yield object()


@pytest.mark.parametrize("cancel_at", [None, "paired", "ready"])
async def test_checkpoint(cancel_at):
    records = []

    async def save(data):
        if data["stage"] == cancel_at:
            task.cancel()
            await asyncio.sleep(0)
        records.append(data)

    session = AsyncMock()
    session.rpc.side_effect = [{0: b"claim"}, {}, {1: {0: {0: {1: {0: 1}}}}}]
    from schlage_ble.session import Session

    session.claim = lambda: Session.claim(session)

    async def confirm(link, programming_code, *, before_confirm):
        await before_confirm()
        return OWNER

    with (
        patch("schlage_ble.recovery.pair", side_effect=confirm) as pair,
        patch("schlage_ble.recovery.Session", return_value=session),
    ):
        task = asyncio.create_task(commission(connect, save, None, "123456"))
        if cancel_at:
            with pytest.raises(asyncio.CancelledError):
                await task
            assert records[-1]["stage"] == cancel_at
            assert (await commission(connect, save, records[-1])).locked
        else:
            assert (await task).locked
        assert [r["stage"] for r in records] == [
            "pairing",
            "paired",
            "claiming",
            "ready",
        ]
        assert session.rpc.await_args_list[1].args == (25, 5, {0: b"claim"})
        for record in [records[0], records[2]]:
            with pytest.raises(ProtocolError):
                await commission(connect, save, record, "123456")
        pair.assert_awaited_once()


async def test_pairing_checkpoint():
    link = AsyncMock()
    save = AsyncMock()

    @asynccontextmanager
    async def radio():
        yield link

    link.open.side_effect = TimeoutError
    with pytest.raises(TimeoutError):
        await commission(radio, save, None, "123456")
    save.assert_not_awaited()

    link.open.side_effect = None
    link.exchange.return_value = dumps({2: 1, 3: {4: 145}})
    with pytest.raises(Declined):
        await commission(radio, save, None, "123456")
    save.assert_not_awaited()

    async def respond(packet):
        if packet == dumps({1: 2, 2: 1, 16: {0: 1, 1: 0}}):
            save.assert_not_awaited()
            return dumps({2: 1, 17: {0: 7, 1: P["peer"]}})
        save.assert_awaited_once_with({"stage": "pairing"})
        raise TimeoutError

    link.exchange.side_effect = respond
    with pytest.raises(TimeoutError):
        await commission(radio, save, None, "123456")
    save.assert_awaited_once_with({"stage": "pairing"})


async def test_restore():
    sim = Sim()
    lock = Lock(sim)
    users = [
        {"name": "Guest", "code": "0056", "enabled": False},
        {"name": "Resident", "code": "0001", "enabled": True},
    ]
    await restore(lock, users)
    await restore(lock, users)
    assert [row[5] for row in sim.rows] == [0, 1]
    with pytest.raises(ProtocolError):
        await restore(lock, users[1:])
    assert len(sim.writes) == 2


async def test_restore_case_variants():
    sim = Sim()
    sim.rows = [
        {0: bytes([n]) * 16, 1: name, 2: n, 5: 0}
        for n, name in enumerate(("Guest", "guest"), 1)
    ]
    users = [{"name": "Resident", "code": "0501", "enabled": True}]
    await restore(Lock(sim), users, remove_defaults=["0001", "0002"])
    assert [row[1] for row in sim.rows] == ["Resident"]


async def test_defaults_last():
    sim = Sim()
    lock = Lock(sim)
    await lock.change("add", "Default", "0500")
    users = [{"name": "Resident", "code": "0501", "enabled": True}]
    with pytest.raises(ProtocolError):
        await restore(lock, users)
    assert len(sim.writes) == 1
    await restore(lock, users, remove_defaults=["0500"])
    assert [w[1] for w in sim.writes] == [0, 0, 1]
