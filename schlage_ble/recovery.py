"""Explicit, resumable owner setup and access list reconciliation."""

import asyncio
import re
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from functools import partial

from .lock import Lock, State
from .session import Owner, Session, check, pair
from .transport import Link


def owner(record: dict[str, str]) -> Owner:
    return Owner(bytes.fromhex(record["cat"]), bytes.fromhex(record["sat"]))


async def commission(
    connect: Callable[[], AbstractAsyncContextManager[Link]],
    save: Callable[[dict[str, str]], Awaitable[None]],
    record: dict[str, str] | None,
    programming_code: str | None = None,
) -> State:
    """Caller serializes operations and reloads the durable record on every retry."""
    # Finish an outstanding ownership change before releasing the Bluetooth link.
    committing = cancelled = False

    async def checkpoint(data):
        nonlocal committing
        committing = True
        await save(data)
        if data["stage"] in ("paired", "ready"):
            committing = False
            if cancelled:
                raise asyncio.CancelledError

    task = asyncio.create_task(
        _commission(connect, checkpoint, record, programming_code)
    )
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
            if not committing:
                task.cancel()
    return task.result()


async def _commission(connect, save, record, programming_code):
    if record is None:
        check(
            isinstance(programming_code, str)
            and re.fullmatch("[0-9]{6}", programming_code)
        )
        async with connect() as link:
            keys = await pair(
                link,
                programming_code,
                before_confirm=partial(save, {"stage": "pairing"}),
            )
            record = {"stage": "paired", "cat": keys.cat.hex(), "sat": keys.sat.hex()}
            await save(record)
    check(record["stage"] in ("paired", "ready"))
    async with connect() as link:
        session = Session(link)
        await session.authenticate(owner(record))
        if record["stage"] == "paired":
            await save({**record, "stage": "claiming"})
            await session.claim()
            await save({**record, "stage": "ready"})
        return await Lock(session).state()


def validate(entries):
    check(isinstance(entries, list) and 0 < len(entries) <= 30)
    names = set()
    pins = set()
    result = []
    for item in entries:
        name, pin, enabled = item["name"], item["code"], item["enabled"]
        check(
            isinstance(name, str)
            and name.isprintable()
            and name.strip() == name
            and 0 < len(name.encode()) <= 32
        )
        check(
            isinstance(pin, str)
            and re.fullmatch("[0-9]{4}", pin)
            and type(enabled) is bool
        )
        check(name.casefold() not in names and pin not in pins)
        names.add(name.casefold())
        pins.add(pin)
        result.append((name, pin, not enabled))
    check(any(not disabled for _, _, disabled in result))
    return sorted(result, key=lambda row: row[2])


async def restore(lock, entries, *, remove_defaults=()):
    """Only replace explicitly identified defaults after verifying all replacements."""
    target = validate(entries)

    async def snapshot():
        rows = await lock.codes()
        check(all(not row.restricted for row in rows))
        return {(row.name, row.digits, row.disabled) for row in rows}

    current = await snapshot()
    defaults = set(remove_defaults)
    check(
        all(isinstance(pin, str) and re.fullmatch("[0-9]{4}", pin) for pin in defaults)
    )
    check(not defaults.intersection(pin for _, pin, _ in target))
    extra = current - set(target)
    check(all(pin in defaults for _, pin, _ in extra))
    check(len(extra) + len(target) <= 30)
    check(
        not {name.casefold() for name, _, _ in extra}.intersection(
            name.casefold() for name, _, _ in target
        )
    )
    for row in target:
        if row not in current:
            await lock.change("add", *row)
    check(await snapshot() == set(target) | extra)
    for name, pin, _ in extra:
        await lock.change("revoke", name, pin)
    check(await snapshot() == set(target))
