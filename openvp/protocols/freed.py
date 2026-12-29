"""FreeD D1 (29-byte) UDP protocol encoder and decoder.

Verified byte-for-byte against Unreal Engine 5.8:
Engine/Plugins/VirtualProduction/LiveLinkFreeD/Source/LiveLinkFreeD/Private/LiveLinkFreeDSource.cpp
"""

from __future__ import annotations

import struct
from typing import Any

FREED_PACKET_TYPE_D1 = 0xD1
FREED_PACKET_SIZE_D1 = 29

_ROT_SCALE = 32768.0
_POS_SCALE = 64000.0  # 1/64 mm in meters -> UE5.8 divides by 640.0f to get cm


def _encode_signed_24(value: float, scale: float) -> bytes:
    raw = int(round(value * scale))
    raw = max(-0x800000, min(0x7FFFFF, raw))
    if raw < 0:
        raw += 0x1000000
    return bytes([(raw >> 16) & 0xFF, (raw >> 8) & 0xFF, raw & 0xFF])


def _decode_signed_24(b0: int, b1: int, b2: int, scale: float) -> float:
    raw = (b0 << 16) | (b1 << 8) | b2
    if b0 & 0x80:
        raw -= 0x1000000
    return float(raw) / scale


def _encode_unsigned_24(raw: int) -> bytes:
    raw = max(0, min(0xFFFFFF, int(raw)))
    return bytes([(raw >> 16) & 0xFF, (raw >> 8) & 0xFF, raw & 0xFF])


def _decode_unsigned_24(b0: int, b1: int, b2: int) -> int:
    return (b0 << 16) | (b1 << 8) | b2


def calculate_freed_checksum(data_28: bytes) -> int:
    """FreeD D1 checksum: (0x40 - sum(bytes[0:28])) & 0xFF."""
    return (0x40 - sum(data_28[:28])) & 0xFF


def encode_freed_d1(
    x_m: float,
    y_m: float,
    z_m: float,
    pan_deg: float,
    tilt_deg: float,
    roll_deg: float,
    zoom_norm: float = 0.5,
    focus_norm: float = 0.5,
    fstop: float = 2.8,
    camera_id: int = 1,
) -> bytes:
    """Encode a 29-byte FreeD D1 packet.

    Axis convention:
      - x_m: camera-right (meters)
      - y_m: camera-forward (meters)
      - z_m: up (meters)
      UE 5.8 LiveLinkFreeDSource.cpp swaps X/Y into UE's X-forward, Y-right automatically.
    """
    zoom_int = int(round(max(0.0, min(1.0, zoom_norm)) * 0xFFFF))
    focus_int = int(round(max(0.0, min(1.0, focus_norm)) * 0xFFFF))
    user_int = max(0, min(0xFFFF, int(round(fstop * 100.0))))

    payload = bytearray()
    payload.append(FREED_PACKET_TYPE_D1)
    payload.append(camera_id & 0xFF)
    payload.extend(_encode_signed_24(pan_deg, _ROT_SCALE))
    payload.extend(_encode_signed_24(tilt_deg, _ROT_SCALE))
    payload.extend(_encode_signed_24(roll_deg, _ROT_SCALE))
    payload.extend(_encode_signed_24(x_m, _POS_SCALE))
    payload.extend(_encode_signed_24(y_m, _POS_SCALE))
    payload.extend(_encode_signed_24(z_m, _POS_SCALE))
    payload.extend(_encode_unsigned_24(zoom_int))
    payload.extend(_encode_unsigned_24(focus_int))
    payload.extend(struct.pack(">H", user_int))
    payload.append(calculate_freed_checksum(payload))
    return bytes(payload)


def decode_freed_d1(data: bytes) -> dict[str, Any]:
    """Decode a 29-byte FreeD D1 packet into a dictionary."""
    if len(data) != FREED_PACKET_SIZE_D1:
        raise ValueError(f"Expected 29 bytes for FreeD D1, got {len(data)}")
    if data[0] != FREED_PACKET_TYPE_D1:
        raise ValueError(f"Invalid FreeD packet type: 0x{data[0]:02x}")
    expected_cs = calculate_freed_checksum(data[:28])
    if data[28] != expected_cs:
        raise ValueError(
            f"FreeD checksum mismatch: got 0x{data[28]:02x}, expected 0x{expected_cs:02x}"
        )

    pan = _decode_signed_24(data[2], data[3], data[4], _ROT_SCALE)
    tilt = _decode_signed_24(data[5], data[6], data[7], _ROT_SCALE)
    roll = _decode_signed_24(data[8], data[9], data[10], _ROT_SCALE)
    x_m = _decode_signed_24(data[11], data[12], data[13], _POS_SCALE)
    y_m = _decode_signed_24(data[14], data[15], data[16], _POS_SCALE)
    z_m = _decode_signed_24(data[17], data[18], data[19], _POS_SCALE)
    zoom_raw = _decode_unsigned_24(data[20], data[21], data[22])
    focus_raw = _decode_unsigned_24(data[23], data[24], data[25])
    user_raw = struct.unpack(">H", data[26:28])[0]

    return {
        "camera_id": data[1],
        "x": x_m,
        "y": y_m,
        "z": z_m,
        "pan": pan,
        "tilt": tilt,
        "roll": roll,
        "zoom_raw": zoom_raw,
        "focus_raw": focus_raw,
        "user_raw": user_raw,
        "fstop": user_raw / 100.0,
    }
