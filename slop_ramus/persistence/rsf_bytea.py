"""Custom signed-byte (+128/-128 offset) hex encoder and decoder for Ramus ByteA fields.

Conforms strictly to legacy Ramus Java TableToXML.java (lines 96-106) and
XMLToTable.java (lines 125-142).
"""
from __future__ import annotations

# Precomputed 256-byte translation table for C-level high-performance XOR 0x80
XOR_80_TABLE: bytes = bytes(b ^ 0x80 for b in range(256))
_HEX_DIGITS: frozenset[str] = frozenset("0123456789abcdefABCDEF")


def encode_bytea(data: bytes | bytearray | memoryview) -> str:
    """Encode raw bytes to Ramus (+128 offset) uppercase hex format.

    In Java:
        int j = bytes[i]; // signed -128..127
        j += 128;         // unsigned 0..255
        retString.append(digits[j]); // uppercase hex

    Mathematically equivalent to (b ^ 0x80) for each byte, formatted as %02X.
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError(f"Expected bytes-like object, got {type(data).__name__}")
    if not data:
        return ""
    raw = bytes(data)
    shifted = raw.translate(XOR_80_TABLE)
    return shifted.hex().upper()


def decode_bytea(hex_str: str) -> bytes:
    """Decode Ramus (+128 offset) hex format back to raw bytes.

    In Java:
        int val = parse_hex_byte();
        bs[i / 2] = (byte)(val - 128);

    Mathematically equivalent to (val ^ 0x80) for each 2-character hex pair.
    """
    if not isinstance(hex_str, str):
        raise TypeError(f"Expected str, got {type(hex_str).__name__}")
    if len(hex_str) % 2 != 0:
        raise ValueError(f"Hex string length must be even, got {len(hex_str)}")
    if not hex_str:
        return b""
    if not _HEX_DIGITS.issuperset(hex_str):
        raise ValueError(f"Invalid hexadecimal digits in string: {hex_str!r}")

    raw = bytes.fromhex(hex_str)
    return raw.translate(XOR_80_TABLE)


class ByteACodec:
    """Pure-Python reference wrapper for Ramus signed ByteA hex encoding."""

    encode = staticmethod(encode_bytea)
    decode = staticmethod(decode_bytea)


# Convenience module aliases matching survey and conftest naming
encode_bytea_hex = encode_bytea
decode_bytea_hex = decode_bytea
