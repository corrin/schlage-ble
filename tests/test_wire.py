"""The lock uses definite-length CBOR and numeric field identifiers."""

import pytest
from cbor2 import dumps

from schlage_ble.session import decode
from schlage_ble.transport import ProtocolError


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"\xa2\x01\x02\x01\x03",
        b"\x9f\x01\xff",
        b"\x5f\xff",
        b"\x1a\x00",
        b"\x58\x10x",
        b"\x61\xff",
        b"\x00\x01",
        b"\xa1\xf5\x00",
        b"\xa1\x20\x00",
        b"\xc0\x01",
        b"\x81" * 10 + b"\x00",
        b"\x5b" + b"\xff" * 8,
        b"\x00" * 2049,
        dumps([0] * 65),
    ],
)
def test_reject_invalid_frames(raw):
    with pytest.raises(ProtocolError):
        decode(raw)


def test_nested_fields():
    value = {0: [True, False, None, "guest", bytes(24)], 1: {3: -2, 4: 2**32}}
    assert decode(dumps(value)) == value
