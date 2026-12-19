# schlage-ble

A Python port of the Go library [schlage-uweave](https://github.com/huguesb/schlage-uweave)
to support the Sense BE479 in Home Assistant's Schlage integration.
See the [upstream protocol specification](https://github.com/huguesb/schlage-uweave/blob/main/PROTOCOL.md).

## Usage

Install with `pip install schlage-ble` (Python 3.12+).

Provide an async context manager `connect()` that yields a fresh
`schlage_ble.transport.Link` wrapping a connected Bleak client.
The async callbacks `save(record)` and `load()` write and read the private pairing record.

```python
from schlage_ble.recovery import commission

# First pairing with the six-digit programming code
state = await commission(connect, save, record=None, programming_code=code)

# Reconnect
state = await commission(connect, save, record=await load())
print(state.locked)
```

[MIT license](https://github.com/corrin/schlage-ble/blob/main/LICENSE)
