from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import pytest
from test_lock import Sim
from test_session import OWNER

from schlage_ble.lock import Lock
from schlage_ble.recovery import commission, restore
from schlage_ble.transport import ProtocolError


@asynccontextmanager
async def connect():
    yield object()


async def test_checkpoint():
    save = AsyncMock()
    session = AsyncMock()
    session.rpc.side_effect = [{0: b"claim"}, {}, {1: {0: {0: {1: {0: 1}}}}}]
    from schlage_ble.session import Session

    session.claim = lambda: Session.claim(session)
    with (
        patch("schlage_ble.recovery.pair", return_value=OWNER) as pair,
        patch("schlage_ble.recovery.Session", return_value=session),
    ):
        assert (await commission(connect, save, None, "123456")).locked
        records = [c.args[0] for c in save.await_args_list]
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
