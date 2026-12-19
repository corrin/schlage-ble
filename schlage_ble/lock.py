"""Serialized, read-back verified operations for one authenticated Sense."""

import asyncio
import re
from dataclasses import dataclass, field
from uuid import uuid4

from .session import Session, check
from .transport import ProtocolError


@dataclass(frozen=True)
class State:
    locked: bool | None
    jammed: bool
    battery: int | None


@dataclass(frozen=True)
class Code:
    uid: bytes
    name: str = field(repr=False)
    digits: str = field(repr=False)
    disabled: bool = False
    restricted: bool = False


@dataclass(frozen=True)
class KeypadUser:
    """A keypad entry suitable for an administrator's user list."""

    uid: str
    name: str = field(repr=False)
    disabled: bool
    restricted: bool

    @classmethod
    def from_code(cls, code: Code):
        return cls(code.uid.hex(), code.name, code.disabled, code.restricted)


@dataclass(frozen=True)
class Event:
    timestamp: int
    kind: int
    actor: str | None
    device: str | None


def uid(value):
    if isinstance(value, bytes) and len(value) == 16 and any(value):
        return value.hex()
    return None


def parse_event(row):
    timestamp = row[1]
    detail = row[3]
    kind = detail[0]
    check(type(timestamp) is int and 0 < timestamp <= 0xFFFFFFFF and type(kind) is int)
    return Event(timestamp, kind, uid(row.get(0)), uid(detail.get(1)))


def count(value):
    check(type(value) is int and value >= 0)
    return value


def parse_code(item):
    check(
        uid(item[0])
        and isinstance(item[1], str)
        and type(item[2]) is int
        and 0 <= item[2] <= 9999
    )
    check(type(item[5]) is int and item[5] in (0, 1))
    # BE479 represents all seven days from 00:00 through 23:59 explicitly.
    schedule = item.keys() & {3, 4}
    all_day = item.get(3) == bytes.fromhex("0000173b7f") and item.get(4) == bytes(5)
    restricted = (
        bool(schedule and not all_day)
        or bool(item.keys() - {0, 1, 2, 3, 4, 5, 6, 7, 10})
        or item.get(6, 0) != 0
        or item.get(7, 0xFFFFFFFF) != 0xFFFFFFFF
    )
    return Code(item[0], item[1], f"{item[2]:04d}", bool(item[5]), restricted)


SETTINGS = {"auto_lock": 4, "beeper": 2, "alarm": 8, "one_touch": 12, "timezone": 20}


class Lock:
    def __init__(self, session: Session):
        self.session = session
        self._gate = asyncio.Lock()

    async def _state(self) -> State:
        attrs = (await self.session.rpc(6, 3))[1][0][0][1]
        bolt = attrs.get(0)
        check(type(bolt) is int)
        battery = attrs.get(21)
        if type(battery) is not int or not 0 <= battery <= 100:
            battery = None
        return State(
            True if bolt in (1, 2, 6) else False if bolt in (0, 5) else None,
            bolt in (2, 4),
            battery,
        )

    async def state(self) -> State:
        async with self._gate:
            return await self._state()

    async def _save(self, trait, key, value):
        await self.session.rpc(
            8, 7, {0: trait, 1: key, 2: {0: value, 1: b"schlage-ble-home"}}
        )

    async def set_locked(self, locked: bool) -> State:
        check(type(locked) is bool)
        async with self._gate:
            before = await self._state()
            check(before.locked is not None and not before.jammed)
            if before.locked is locked:
                return before
            await self._save(1, 0, int(locked))
            for _ in range(5):
                await asyncio.sleep(1)
                state = await self._state()
                if state.jammed:
                    break
                if state.locked is locked:
                    return state
            raise ProtocolError("Bolt position unverified")

    async def setting(self, name):
        async with self._gate:
            return (await self.session.rpc(8, 4, {0: 5, 1: SETTINGS[name] + 1}))[17]

    async def set_auto_lock(self, seconds):
        check(type(seconds) is int and seconds in (0, 15, 30, 60, 120, 240))
        async with self._gate:
            await self._save(5, 4, seconds)
            check((await self.session.rpc(8, 4, {0: 5, 1: 5}))[17] == seconds)

    async def _codes(self):
        rows = []
        if not count((await self.session.rpc(8, 3, {0: 4, 1: 6, 2: {0: 0}}))[17]):
            return rows
        for _ in range(30):
            item = (await self.session.rpc(8, 4, {0: 4, 1: 5}))[17]
            code = parse_code(item)
            check(
                all(
                    c.uid != code.uid
                    and c.name != code.name
                    and c.digits != code.digits
                    for c in rows
                )
            )
            rows.append(code)
            if not count(item.get(10, 0)):
                return rows
        raise ProtocolError("Incomplete code list")

    async def codes(self):
        async with self._gate:
            return await self._codes()

    async def keypad_users(self) -> list[KeypadUser]:
        """Read the current entries without returning their PINs."""
        return [KeypadUser.from_code(code) for code in await self.codes()]

    async def revoke_user(self, user: KeypadUser) -> None:
        """Resolve a selection against a fresh read before deleting by PIN."""
        async with self._gate:
            check((await self.session.rpc(8, 4, {0: 5, 1: 15}))[17] == 4)
            codes = await self._codes()
            for code in codes:
                if code.uid.hex() == user.uid:
                    check(KeypadUser.from_code(code) == user)
                    await self._revoke(codes, code)
                    return
            raise ProtocolError("Keypad entry no longer present")

    @staticmethod
    def _check_removal(codes: list[Code], found: Code) -> None:
        check(not found.restricted)
        if not found.disabled:
            check(
                any(c != found and not c.disabled and not c.restricted for c in codes)
            )

    async def _revoke(self, codes: list[Code], found: Code) -> None:
        self._check_removal(codes, found)
        await self.session.rpc(8, 2, {0: 4, 1: 1, 2: {2: int(found.digits)}})
        check(set(await self._codes()) == set(codes) - {found})

    async def change(
        self, operation: str, name: str, digits: str, disabled: bool = False
    ) -> None:
        check(operation in {"add", "disable", "enable", "revoke", "verify"})
        check(
            isinstance(name, str)
            and name.isprintable()
            and name == name.strip()
            and 0 < len(name.encode()) <= 32
        )
        check(re.fullmatch("[0-9]{4}", digits) and type(disabled) is bool)
        async with self._gate:
            check((await self.session.rpc(8, 4, {0: 5, 1: 15}))[17] == 4)
            codes = await self._codes()
            matches = [
                c
                for c in codes
                if c.name.casefold() == name.casefold() or c.digits == digits
            ]
            check(all(c.name == name and c.digits == digits for c in matches))
            found = matches[0] if matches else None
            if operation != "add":
                check(found)
            blocked = operation == "disable" or (
                operation in {"verify", "add"} and disabled
            )
            if operation in {"add", "verify"} and found:
                check(not found.restricted and found.disabled == blocked)
                return
            if found and operation != "revoke" and found.disabled == blocked:
                return
            if operation == "revoke":
                await self._revoke(codes, found)
                return
            if found:
                self._check_removal(codes, found)
            check(found or len(codes) < 30)
            identifier = found.uid if found else uuid4().bytes
            await self.session.rpc(
                8,
                3,
                {
                    0: 4,
                    1: 4 if found else 0,
                    2: {0: identifier, 1: name, 2: int(digits), 5: int(blocked)},
                },
            )
            after = await self._codes()
            expected = [c for c in codes if c != found]
            expected.append(Code(identifier, name, digits, blocked))
            check(set(expected) == set(after))

    async def read_history(self, commit, limit=8):
        """Commit each batch before issuing the next potentially draining read."""
        async with self._gate:
            if not count((await self.session.rpc(8, 2, {0: 3, 1: 0, 2: {0: 0}}))[17]):
                return
            for _ in range(limit):
                data = (await self.session.rpc(8, 3, {0: 3, 1: 1}))[17]
                rows = [data[k] for k in range(10, 15) if k in data]
                if not rows and 1 in data:
                    rows = [data]
                more = count(data.get(4, 0))
                check(rows or not more)
                if rows:
                    await commit([parse_event(r) for r in rows])
                if not more:
                    return
