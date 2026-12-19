# Schlage Sense Bluetooth

An asynchronous Python client for Schlage Sense deadbolts, based on
[schlage-uweave](https://github.com/huguesb/schlage-uweave) under the MIT
license. This project is independent of Schlage and Home Assistant.

The [upstream protocol notes](https://github.com/huguesb/schlage-uweave/blob/bc0f676e470fd7a1b999a7e453cb31f18b6763ce/PROTOCOL.md)
describe the BE459. The BE479 client uses 20-byte uWeave frames over Bleak.

The caller provides a connected Bleak client and durable private storage for
the pairing record. Keep the programming code, owner credentials and keypad
PINs out of logs. Pair only an unpaired lock with physical access to the door.

## Pair a Schlage Sense BE479

Keep the door open. Prepare the client
with the [six-digit programming code](https://www.schlage.com/content/dam/sch-us/documents/pdf/installation-manuals/Schlage-Sense-User-Guide-P516-991.pdf#page=4) before pairing.

1. Tap the outside Schlage button and enter the programming code.
2. When the orange light flashes, press **0**.
3. As soon as the light turns solid orange, call `recovery.commission`
   with `record=None` and the programming code.

## Recovery

Pass the saved record to `recovery.commission`. It resumes from `paired` or
`ready`. If a disconnect leaves `pairing` or `claiming`, verify ownership before
retrying. The lock may have accepted the request.

Read the bolt position after each command. An unknown position cannot establish
whether the door is secure. Keypad reads return masked identities through
`Lock.keypad_users`. Removal requires a matching entry and protects the last
active unrestricted code.

## Tests

Run `python -m pytest -q` with the package, pytest and pytest-asyncio installed.
The tests use synthetic data and require no live lock.
