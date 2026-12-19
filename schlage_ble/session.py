"""Single-use owner sessions matching schlage-uweave (MIT)."""

import asyncio
import hmac
import io
import re
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from hashlib import sha256

from cbor2 import dumps
from Crypto.Cipher import AES
from Crypto.Hash import SHA256
from Crypto.Protocol.KDF import HKDF
from Crypto.PublicKey import ECC

from .points import M, N
from .transport import Link, ProtocolError

SALT = bytes.fromhex("008a393622041f5f0fc75d97daee6e81cbbb2bc74f9ccc91e75e77a56b4a4b05")


def check(value):
    if not value:
        raise ProtocolError("Invalid protocol response")


def _take(stream, size):
    check(size <= 2048)
    data = stream.read(size)
    check(len(data) == size)
    return data


def _read(stream, depth):
    """Read the definite-length uWeave subset. Map keys are unsigned integers."""
    check(depth > 0)
    major, value = divmod(_take(stream, 1)[0], 32)
    if major == 7:
        check(value in (20, 21, 22))
        return {20: False, 21: True, 22: None}[value]
    check(value <= 27)
    if value >= 24:
        value = int.from_bytes(_take(stream, 1 << (value - 24)))
    if major == 0:
        return value
    if major == 1:
        return -1 - value
    if major == 2:
        return _take(stream, value)
    if major == 3:
        try:
            return _take(stream, value).decode()
        except UnicodeDecodeError:
            raise ProtocolError("Invalid text") from None
    check(value <= 64)
    if major == 4:
        return [_read(stream, depth - 1) for _ in range(value)]
    check(major == 5)
    result = {}
    for _ in range(value):
        key = _read(stream, depth - 1)
        check(type(key) is int and key >= 0 and key not in result)
        result[key] = _read(stream, depth - 1)
    return result


def decode(raw):
    check(isinstance(raw, bytes) and len(raw) <= 2048)
    stream = io.BytesIO(raw)
    result = _read(stream, 10)
    check(not stream.read())
    return result


def crypt(key, nonce, data, *, opening=False):
    cipher = AES.new(key, AES.MODE_EAX, nonce=nonce, mac_len=12)
    if opening:
        return cipher.decrypt_and_verify(data[:-12], data[-12:])
    msg, tag = cipher.encrypt_and_digest(data)
    return msg + tag


def point(raw):
    check(isinstance(raw, bytes) and len(raw) == 56)
    return ECC.EccPoint(
        int.from_bytes(raw[:28]), int.from_bytes(raw[28:]), curve="P-224"
    )


def commitment(peer, code, private):
    w = int.from_bytes(sha256(code.encode("ascii")).digest()[:28])
    client = private.pointQ + point(M) * w
    other = point(peer) + (-(point(N) * w))
    check(not other.is_point_at_infinity() and not client.is_point_at_infinity())
    shared = other * private.d
    return int(client.x).to_bytes(28) + int(client.y).to_bytes(28), int(
        shared.x
    ).to_bytes(28)[:16]


def parse_token(token):
    check(isinstance(token, bytes) and 0 < len(token) <= 512)
    body = decode(token)
    check(isinstance(body, bytes))
    stream = io.BytesIO(body)
    rules, tag = _read(stream, 4), _read(stream, 4)
    check(
        isinstance(rules, list)
        and len(rules) <= 16
        and all(isinstance(r, bytes) for r in rules)
    )
    check(isinstance(tag, bytes) and len(tag) == 16 and not stream.read())
    return rules, tag


@dataclass(frozen=True, repr=False)
class Owner:
    cat: bytes
    sat: bytes

    def __post_init__(self):
        parse_token(self.cat)
        parse_token(self.sat)


class Declined(ProtocolError):
    def __init__(self, code: int) -> None:
        self.code = code
        super().__init__(f"Lock declined request ({code})")


def result(raw, expected):
    msg = decode(raw)
    check(isinstance(msg, dict) and msg.get(2) == expected)
    if 3 in msg:
        code = msg[3][4]
        check(type(code) is int and 0 < code <= 65535)
        raise Declined(code)
    check(isinstance(msg.get(17), dict))
    return msg[17]


async def pair(
    link: Link,
    programming_code: str,
    *,
    before_confirm: Callable[[], Awaitable[None]] | None = None,
) -> Owner:
    """Perform one explicit owner pairing. Persist the result before reconnecting."""
    if not re.fullmatch("[0-9]{6}", programming_code):
        raise ValueError("Invalid programming code format")
    await link.open()
    start = result(await link.exchange(dumps({1: 2, 2: 1, 16: {0: 1, 1: 0}})), 1)
    check(type(start[0]) is int and 0 <= start[0] <= 0xFFFFFFFF)
    public, key = commitment(start[1], programming_code, ECC.generate(curve="P-224"))
    clock = crypt(key, b"\0", dumps({0: int(time.time())}))
    confirm = dumps({1: 3, 2: 3, 16: {0: start[0], 1: public, 2: clock}})
    # A lost confirmation reply can strand the owner credentials on the lock.
    if before_confirm is not None:
        await before_confirm()
    reply = result(await link.exchange(confirm), 3)
    tokens = decode(crypt(key, b"\1", reply[0], opening=True))
    return Owner(tokens[0], tokens[1])


class Session:
    def __init__(self, link: Link):
        self.link = link
        self._keys = None
        self._counter = 1
        self._lock = asyncio.Lock()
        self._started = False

    async def authenticate(self, owner: Owner) -> None:
        check(not self._started)
        self._started = True
        client = secrets.token_bytes(12)
        server = await self.link.open(client)
        rules, tag = parse_token(owner.sat)
        context = client + server
        digest = hmac.digest(tag, dumps(b"\x14" + dumps(b"\1" + context)), "sha256")[
            :16
        ]
        response = await self.link.exchange(
            dumps(dumps([*rules, b"\x14"]) + dumps(digest))
        )
        check(len(response) == 16)
        self._keys = HKDF(
            b"\2" + context + tag, 32, SALT, SHA256, context=b"session key"
        )
        try:
            await self.rpc(5, 3, {0: 1, 2: owner.cat})
        except BaseException:
            self._keys = None
            raise

    async def rpc(self, api, request_id, params=None):
        async with self._lock:
            check(self._keys and self._counter <= 0xFFFFFF)
            key, base = self._keys[:16], self._keys[16:]
            seq = self._counter.to_bytes(3)
            self._counter += 1
            msg = {1: api, 2: request_id}
            if params is not None:
                msg[16] = params
            try:
                reply = await self.link.exchange(
                    crypt(key, base + b"\1" + seq, dumps(msg))
                )
                return result(
                    crypt(key, base + b"\3" + seq, reply, opening=True), request_id
                )
            except Declined:
                raise
            except BaseException:
                self._keys = None
                raise

    async def claim(self):
        """Only for initial commissioning, with a durable pending marker."""
        token = (await self.rpc(24, 4))[0]
        check(isinstance(token, bytes) and 0 < len(token) <= 512)
        await self.rpc(25, 5, {0: token})
