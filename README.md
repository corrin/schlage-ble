# Schlage Sense Bluetooth

Experimental asynchronous Python client and Home Assistant custom integration for Schlage Sense. Based on [Hugues Bruant's schlage-uweave](https://github.com/huguesb/schlage-uweave) under MIT. This project is independent of Schlage and Home Assistant.

A stock ESPHome Bluetooth proxy has completed the transport handshake with a Sense. Owner pairing, bolt commands, code updates and history retrieval have only been tested with synthetic data in this client. In particular, the update command for enabling and disabling codes still needs hardware verification. **Keep your existing pairing and avoid a factory reset for testing.** No virtual key import or iPhone co-ownership has been verified.

## Test the connection

Run `python build.py` and extract `dist/schlage_ble.zip` under your Home Assistant config directory. The bundle includes the protocol package. Restart Core and add **Schlage Sense Bluetooth**. Enter the lock Bluetooth address and a display name. Setup opens the transport, checks the reply and disconnects. HA selects a connectable adapter or proxy. No entities are created until the integration has an owner credential.

## Owner operations

The Configure dialog separates commissioning from the connection test. Only an unpaired Sense is a candidate for commissioning. Keep physical access and a verified recovery plan. The integration stores credentials in private local HA storage keyed by Bluetooth address. Protect backups and retain those files even when removing the integration. An interrupted pairing or ownership claim can leave the device in an unknown state. Automatic retries stop at that point.

The integration polls every two minutes. It exposes bolt position, battery level and last activity. The `schlage_ble_activity` event carries an entry ID, local sequence, UTC occurrence time, action and identifiers. A keypad name requires an exact actor UUID match. Bluetooth users can remain unidentified. Logbook displays the device time within each message. Its timeline uses ingestion time. Polling can miss intermediate bolt states. History completeness depends on lock retention and competing readers.

Private local storage keeps up to 2,000 recent history records. Pending deliveries replay on startup. Subscribers can use the entry ID and sequence to recognize replay. Bus dispatch does not confirm recorder persistence. Identical source records fetched twice can have different sequence numbers.

The Configure dialog accepts a name and four-digit PIN for verify, add, enable, disable and revoke. Changes require readback. Scheduled codes and removing the last unrestricted active code are unsupported. Check actual keypad operation before relying on changes.

Restore requires a private file at `.storage/schlage_ble.<entry_id>.restore.json` with the matching `address`, a list of `access_codes` (name, four-digit string code, boolean enabled), and an explicit list of `remove_defaults` PIN strings. An empty list allows no deletions. Unknown rows or conflicts stop restoration. Each replacement is read back before any listed default is removed. An optional `auto_lock_seconds` value of 15, 30, 60, 120 or 240 restores the automatic relock delay after the code list is verified. Successful restoration deletes the input file. A failed run may leave partial changes and the file in place. No backup PINs belong in this repository.

## Development

Use Python 3.12 or later for the library. Install with `pip install -e . pytest pytest-asyncio` and run `python -m pytest tests`. The tests use synthetic protocol transcripts. Run `python -m pytest ha_tests` in a Linux Home Assistant development environment with pytest-homeassistant, Bluetooth and USB dependencies. The adapter tests use HA 2026.12.1.
