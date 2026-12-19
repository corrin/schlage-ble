from unittest.mock import AsyncMock

import pytest
from test_session import F, connected

from schlage_ble.lock import Lock, parse_code
from schlage_ble.transport import Link, ProtocolError


def test_explicit_all_day_schedule():
    entry = {0: bytes(range(16)), 1: "Guest", 2: 1234, 5: 0}
    full = {3: bytes.fromhex("0000173b7f"), 4: bytes(5)}
    assert parse_code(entry | full) == parse_code(entry)
    for change in ({3: bytes.fromhex("0000173b3f")}, {4: bytes([1])}, {6: 1}, {8: 0}):
        assert parse_code(entry | full | change).restricted
    assert parse_code(entry | {3: full[3]}).restricted


async def test_six():
    s = await connected()
    s.link.exchange.side_effect = [
        F["state_locked"],
        F["six_history_check_response"],
        *[F[f"six_event_{i}"] for i in range(6)],
    ]
    lock = Lock(s)
    assert (await lock.state()).locked
    store = AsyncMock()
    await lock.read_history(store)
    events = [c.args[0][0] for c in store.await_args_list]
    assert [e.timestamp - 1700000000 for e in events] == [0, 2, 5, 6, 29, 32]
    assert [e.kind for e in events] == [4, 3, 4, 3, 7, 6]
    assert s.link.exchange.await_args_list[3].args[0] == F["history_check_request"]


async def test_storage_error():
    s = await connected()
    s.link.exchange.side_effect = [
        F["state_locked"],
        F["history_check_response"],
        F["history_first"],
    ]
    lock = Lock(s)
    await lock.state()
    with pytest.raises(OSError):
        await lock.read_history(AsyncMock(side_effect=OSError))
    assert s.link.exchange.await_count == 5


async def test_identity():
    s = await connected()
    s.link.exchange.side_effect = [
        F["state_locked"],
        F["codes_check_response"],
        F["codes_identity"],
    ]
    lock = Lock(s)
    await lock.state()
    (code,) = await lock.codes()
    assert code.disabled and code.name == "demo" and code.digits == "0000"
    assert code.digits not in repr(code)


class Sim:
    def __init__(self):
        self.rows = []
        self.writes = []

    async def rpc(self, api, r, p):
        if p == {0: 5, 1: 15}:
            return {17: 4}
        assert api == 8 and p[0] == 4
        if p[1] == 6:
            self.index = 0
            return {17: int(bool(self.rows))}
        if p[1] == 5:
            self.index += 1
            return {17: {**self.rows[self.index - 1], 10: len(self.rows) - self.index}}
        self.writes.append(p)
        if p[1] == 1:
            self.rows = [c for c in self.rows if c[2] != p[2][2]]
        elif p[1] == 0:
            self.rows.append(p[2])
        elif p[1] == 4:
            self.rows = [p[2] if c[0] == p[2][0] else c for c in self.rows]
        else:
            raise AssertionError
        return {}


async def test_restore():
    sim = Sim()
    lock = Lock(sim)
    for i in range(11):
        await lock.change("add", f"Guest {i}", f"{i:04}", i == 10)
    assert len(sim.rows) == 11 and sum(c[5] for c in sim.rows) == 1
    assert sim.writes[-1][2][5] == 1
    await lock.change("enable", "Guest 10", "0010")
    await lock.change("disable", "Guest 10", "0010")
    await lock.change("revoke", "Guest 10", "0010")
    assert len(sim.rows) == 10
    with pytest.raises(ProtocolError):
        await lock.change("revoke", "Guest 1", "0002")
    assert len(sim.writes) == 14


async def test_last_active():
    sim = Sim()
    lock = Lock(sim)
    await lock.change("add", "Owner", "0012")
    for op in ("disable", "revoke"):
        with pytest.raises(ProtocolError):
            await lock.change(op, "Owner", "0012")
    assert len(sim.writes) == 1


async def test_lost_write():
    s = AsyncMock()
    s.rpc.side_effect = [{17: 4}, {17: 0}, TimeoutError]
    with pytest.raises(TimeoutError):
        await Lock(s).change("add", "Visitor", "0123")
    assert s.rpc.await_count == 3


async def test_packets():
    c = AsyncMock()
    link = Link(c)
    link.receive(None, b"\x18first")
    link.receive(None, b"\x24last")
    assert await link.exchange(bytes(20)) == b"firstlast"
    assert [x.args[1][0] for x in c.write_gatt_char.await_args_list] == [0x18, 0x24]
    link.receive(None, b"\x1cwrong")
    with pytest.raises(ProtocolError):
        await link.exchange(b"x")


async def test_wrong_pin_length():
    s = AsyncMock()
    s.rpc.return_value = {17: 6}
    with pytest.raises(ProtocolError):
        await Lock(s).change("add", "Guest", "0000")
    s.rpc.assert_awaited_once()


async def test_missing_bolt_position():
    session = AsyncMock()
    session.rpc.return_value = {1: {0: {0: {1: {21: 67}}}}}
    lock = Lock(session)
    assert (await lock.state()).locked is None
    with pytest.raises(ProtocolError):
        await lock.set_locked(False)
    assert session.rpc.await_count == 2


async def test_jammed():
    session = AsyncMock()
    session.rpc.return_value = {1: {0: {0: {1: {0: 2}}}}}
    with pytest.raises(ProtocolError):
        await Lock(session).set_locked(True)
    session.rpc.assert_awaited_once_with(6, 3)


@pytest.mark.parametrize("readback", [240, 0])
async def test_relock_readback(readback):
    session = AsyncMock()
    session.rpc.side_effect = [{}, {17: readback}]
    lock = Lock(session)
    if readback == 240:
        await lock.set_auto_lock(240)
    else:
        with pytest.raises(ProtocolError):
            await lock.set_auto_lock(240)
    assert session.rpc.await_count == 2
    assert session.rpc.await_args_list[0].args[2][2][0] == 240


async def test_add_conflicts():
    sim = Sim()
    lock = Lock(sim)
    await lock.change("add", "Guest", "0021")
    with pytest.raises(ProtocolError):
        await lock.change("add", "guest", "0022")
    sim.rows[0][6] = 1
    with pytest.raises(ProtocolError):
        await lock.change("add", "Guest", "0021")
    assert len(sim.writes) == 1


async def test_revoke_by_identity():
    sim = Sim()
    lock = Lock(sim)
    await lock.change("add", "Guest", "0021", True)
    (user,) = await lock.keypad_users()
    assert set(vars(user)) == {"uid", "name", "disabled", "restricted"}
    assert user.name == "Guest" and user.disabled
    assert user.uid == sim.rows[0][0].hex()
    await lock.revoke_user(user)
    assert sim.writes[-1] == {0: 4, 1: 1, 2: {2: 21}}
    assert await lock.keypad_users() == []


@pytest.mark.parametrize("change", [{0: b"x" * 16}, {1: "New"}, {5: 0}, {6: 1}])
async def test_stale_selection(change):
    sim = Sim()
    lock = Lock(sim)
    await lock.change("add", "Guest", "0021", True)
    (user,) = await lock.keypad_users()
    sim.rows[0].update(change)
    with pytest.raises(ProtocolError):
        await lock.revoke_user(user)
    assert len(sim.writes) == 1


async def test_revoke_last_active_user():
    sim = Sim()
    lock = Lock(sim)
    await lock.change("add", "Owner", "0021")
    (user,) = await lock.keypad_users()
    with pytest.raises(ProtocolError):
        await lock.revoke_user(user)
    assert len(sim.writes) == 1


async def test_revoke_must_be_read_back():
    session = AsyncMock()
    row = {0: b"x" * 16, 1: "Guest", 2: 21, 5: 1}
    scan = [{17: 1}, {17: row}]
    session.rpc.side_effect = [*scan, {17: 4}, *scan, {}, *scan]
    lock = Lock(session)
    (user,) = await lock.keypad_users()
    with pytest.raises(ProtocolError):
        await lock.revoke_user(user)
    assert session.rpc.await_count == 8
