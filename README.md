# Schlage Sense Bluetooth

An asynchronous Python client for Schlage Sense deadbolts, based on
[schlage-uweave](https://github.com/huguesb/schlage-uweave) under the MIT
license. This project is independent of Schlage and Home Assistant.

The caller provides a connected Bleak client and durable private storage for
the pairing record. Keep the programming code, owner credentials and keypad
PINs out of logs. Pair only an unpaired lock with physical access to the door.

## Pair a Schlage Sense BE479

Keep the door open and have the mechanical key handy. Prepare the client
with the [six-digit programming code](https://www.schlage.com/content/dam/sch-us/documents/pdf/installation-manuals/Schlage-Sense-User-Guide-P516-991.pdf#page=4) before pairing.

1. Tap the outside Schlage button and enter the programming code.
2. When the orange light flashes, press **0**.
3. As soon as the light turns solid orange, call `recovery.commission`
   with `record=None` and the programming code.

## Recovery

Use `recovery.commission` with the saved record on reconnect. A failure before
confirmation allows a fresh attempt. If confirmation or the ownership claim
is interrupted, preserve the record and establish ownership before retrying.

Read the bolt position after each command. An unknown position cannot establish
whether the door is secure. Keypad reads return masked identities through
`Lock.keypad_users`. Removal requires a matching entry and protects the last
active unrestricted code.

## Tests

Run `python -m pytest -q` with the package, pytest and pytest-asyncio installed.
The tests use synthetic data and require no live lock.
