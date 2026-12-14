"""uWeave v1 framing on a connected Bleak client."""

import asyncio

from bleak import BleakClient

SERVICE = "883f45ec-14cb-46aa-9864-9a4e782b33d0"
RX = "ff530c78-cd50-4bb9-bbd4-0712f32b3796"
TX = "26002998-e001-4812-8c08-5cd2afda0830"
HELLO = bytes.fromhex("80000100010014")
CONFIRM = bytes.fromhex("8100010014")


class ProtocolError(Exception):
    pass


class Link:
    def __init__(self, client: BleakClient):
        self.client = client
        self.queue = asyncio.Queue(128)
        self.tx = self.rx = 1
        self.closed = False

    def receive(self, _, data):
        if self.queue.full():
            self.closed = True
            return
        self.queue.put_nowait(bytes(data))

    async def open(self, challenge=b""):
        if len(challenge) not in (0, 12):
            raise ValueError("Invalid challenge")
        service = self.client.services.get_service(SERVICE)
        if not service or not service.get_characteristic(RX):
            raise ProtocolError("Missing service")
        tx = service.get_characteristic(TX)
        if not tx:
            raise ProtocolError("Missing indication characteristic")
        async with asyncio.timeout(15):
            await self.client.start_notify(tx, self.receive)
            await asyncio.sleep(0.4)
            await self.client.write_gatt_char(
                RX, HELLO + bytes([2 if challenge else 0]) + challenge, response=True
            )
            reply = await self.queue.get()
            if not reply.startswith(CONFIRM) or len(reply) != 5 + len(challenge):
                raise ProtocolError("Invalid connection confirmation")
            return reply[5:]

    async def exchange(self, payload):
        if self.closed or not 0 < len(payload) <= 2048:
            raise ProtocolError("Invalid session")
        try:
            async with asyncio.timeout(20):
                for i in range(0, len(payload), 19):
                    flags = (
                        (self.tx << 4)
                        | (8 if i == 0 else 0)
                        | (4 if i + 19 >= len(payload) else 0)
                    )
                    self.tx = (self.tx + 1) % 8
                    await self.client.write_gatt_char(
                        RX, bytes([flags]) + payload[i : i + 19], response=True
                    )
                reply = bytearray()
                while True:
                    p = await self.queue.get()
                    if (
                        self.closed
                        or not 2 <= len(p) <= 20
                        or p[0] & 0x83
                        or p[0] >> 4 != self.rx
                        or bool(p[0] & 8) != (not reply)
                    ):
                        raise ProtocolError("Invalid fragment sequence")
                    self.rx = (self.rx + 1) % 8
                    reply.extend(p[1:])
                    if len(reply) > 2048:
                        raise ProtocolError("Oversized reply")
                    if p[0] & 4:
                        return bytes(reply)
        except BaseException:
            self.closed = True
            raise
