"""Bluetooth sessions and persistent device history."""

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

from bleak import BleakClient
from bleak_retry_connector import establish_connection
from homeassistant.components import bluetooth
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util.dt import utc_from_timestamp

from schlage_ble.lock import Lock
from schlage_ble.recovery import commission, owner, restore
from schlage_ble.session import Session
from schlage_ble.transport import Link

DOMAIN = "schlage_ble"
ACTIONS = {
    1: "locked_by_code",
    2: "unlocked_by_code",
    3: "locked_by_thumbturn",
    4: "unlocked_by_thumbturn",
    5: "locked_by_one_touch",
    6: "locked_by_bluetooth",
    7: "unlocked_by_bluetooth",
    8: "locked_by_time_delay",
    9: "unlocked_by_time_delay",
    10: "jammed",
}


@asynccontextmanager
async def connect(hass, address):
    device = bluetooth.async_ble_device_from_address(hass, address, connectable=True)
    if device is None:
        raise ConnectionError
    client = await establish_connection(BleakClient, device, address, max_attempts=2)
    try:
        yield Link(client)
    finally:
        await client.disconnect()


async def save_verified(hass, store, data):
    """Store logs some write errors internally. Read through a separate handle."""
    await store.async_save(data)
    if (
        await Store(hass, 1, store.key, private=True, atomic_writes=True).async_load()
        != data
    ):
        raise OSError("Sense checkpoint was not persisted")


class Runtime(DataUpdateCoordinator):
    loaded = False

    def __init__(self, hass, entry):
        super().__init__(
            hass,
            logging.getLogger(__name__),
            name=DOMAIN,
            config_entry=entry,
            update_interval=timedelta(minutes=2),
        )
        self.address = entry.data["address"]
        self.gate = asyncio.Lock()
        self.storage_id = self.address.replace(":", "").lower()
        self.keys = Store(
            hass,
            1,
            f"{DOMAIN}.{self.storage_id}.owner",
            private=True,
            atomic_writes=True,
        )
        self.history = Store(
            hass,
            1,
            f"{DOMAIN}.{self.storage_id}.history",
            private=True,
            atomic_writes=True,
        )
        self.last = None
        self.names = {}
        self.refresh_names = True

    def connect(self):
        return connect(self.hass, self.address)

    async def ready(self):
        return (await self.keys.async_load() or {}).get("stage") == "ready"

    async def save_owner(self, data):
        await save_verified(self.hass, self.keys, data)

    async def setup_owner(self, code):
        async with self.gate:
            await commission(
                self.connect, self.save_owner, await self.keys.async_load(), code
            )

    @asynccontextmanager
    async def locked_session(self):
        async with self.gate:
            record = await self.keys.async_load()
            if not record or record["stage"] != "ready":
                raise ConnectionError
            async with self.connect() as link:
                session = Session(link)
                await session.authenticate(owner(record))
                yield Lock(session)

    async def change(self, *args):
        async with self.locked_session() as lock:
            self.refresh_names = True
            await lock.change(*args)
        await self.async_request_refresh()

    async def restore(self):
        path = Path(
            self.hass.config.path(
                ".storage", f"{DOMAIN}.{self.config_entry.entry_id}.restore.json"
            )
        )
        inventory = json.loads(
            await self.hass.async_add_executor_job(path.read_text, "utf-8")
        )
        if inventory["address"] != self.address:
            raise ValueError
        if "auto_lock_seconds" in inventory:
            seconds = inventory["auto_lock_seconds"]
            if type(seconds) is not int or seconds not in (15, 30, 60, 120, 240):
                raise ValueError
        async with self.locked_session() as lock:
            self.refresh_names = True
            await restore(
                lock,
                inventory["access_codes"],
                remove_defaults=inventory["remove_defaults"],
            )
            if "auto_lock_seconds" in inventory:
                seconds = inventory["auto_lock_seconds"]
                if await lock.setting("auto_lock") != seconds:
                    await lock.set_auto_lock(seconds)
        await self.hass.async_add_executor_job(path.unlink)
        await self.async_request_refresh()

    async def command(self, value):
        async with self.locked_session() as lock:
            state = await lock.set_locked(value)
            self.async_set_updated_data(state)

    async def record(self, events):
        journal = await self.history.async_load() or {
            "rows": [],
            "pending": [],
            "sequence": 0,
        }
        for event in events:
            journal["sequence"] += 1
            row = {
                "sequence": journal["sequence"],
                "entry_id": self.config_entry.entry_id,
                "occurred_at": utc_from_timestamp(event.timestamp).isoformat(),
                "action": ACTIONS.get(event.kind, f"event_{event.kind}"),
                "actor": event.actor,
                "device": event.device,
                "name": self.names.get(event.actor) if event.kind in (1, 2) else None,
            }
            journal["rows"].append(row)
            journal["pending"].append(row)
            if event.kind in (14, 15):
                self.refresh_names = True
        journal["rows"] = journal["rows"][-2000:]
        if journal["pending"]:
            await save_verified(self.hass, self.history, journal)
            for row in journal["pending"]:
                self.hass.bus.async_fire("schlage_ble_activity", dict(row))
            await save_verified(self.hass, self.history, {**journal, "pending": []})
        if journal["rows"]:
            self.last = journal["rows"][-1]

    async def _async_update_data(self):
        try:
            await self.record([])
            async with self.locked_session() as lock:
                state = await lock.state()
                if self.refresh_names:
                    try:
                        self.names = {c.uid.hex(): c.name for c in await lock.codes()}
                        self.refresh_names = False
                    except Exception:  # noqa: BLE001 - history can be retrieved independently
                        self.names = {}
                        logging.getLogger(__name__).warning(
                            "Sense code names unavailable"
                        )
                await lock.read_history(self.record, limit=64)
                return state
        except Exception as exc:  # noqa: BLE001 - keep third-party exception details out of access logs
            raise UpdateFailed(f"Sense sync failed ({type(exc).__name__})") from None
