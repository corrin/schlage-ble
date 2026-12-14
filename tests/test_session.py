import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from Crypto.PublicKey import ECC

from schlage_ble.session import Declined, Owner, Session, crypt, dumps, pair


def fixtures(name):
    return {
        k: bytes.fromhex(v)
        for k, v in json.loads(
            Path(__file__).with_name(name + ".json").read_text()
        ).items()
    }


F = fixtures("sense_fixtures")
P = fixtures("pair")
OWNER = Owner(F["cat"], F["sat"])


async def connected():
    link = AsyncMock()
    link.open.return_value = F["server"]
    link.exchange.side_effect = [bytes(16), F["auth_response"]]
    session = Session(link)
    with patch("schlage_ble.session.secrets.token_bytes", return_value=F["client"]):
        await session.authenticate(OWNER)
    assert [a.args[0] for a in link.exchange.await_args_list] == [
        F["sat_prime"],
        F["auth"],
    ]
    return session


async def test_session():
    session = await connected()
    session.link.exchange.side_effect = [F["state_locked"]]
    assert (await session.rpc(6, 3))[1][0][0][1][0] == 1
    session.link.exchange.assert_awaited_with(F["state_request"])


async def test_pair():
    link = AsyncMock()
    payload = crypt(P["test_key"], bytes([1]), dumps({0: OWNER.cat, 1: OWNER.sat}))
    link.exchange.side_effect = [
        dumps({2: 1, 17: {0: 7, 1: P["peer"]}}),
        dumps({2: 3, 17: {0: payload}}),
    ]
    private = ECC.construct(curve="P-224", d=int.from_bytes(bytes([17]) * 28))
    with (
        patch("schlage_ble.session.ECC.generate", return_value=private),
        patch("schlage_ble.session.time.time", return_value=1700000000),
    ):
        assert await pair(link, "123456") == OWNER
    link.exchange.assert_awaited_with(P["expected"])


async def test_declined():
    link = AsyncMock()
    link.exchange.return_value = dumps({2: 1, 3: {4: 145}})
    with pytest.raises(Declined, match="145"):
        await pair(link, "123456")
    assert link.exchange.await_count == 1
