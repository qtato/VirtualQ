"""OpenTrackIO (SMPTE RIS-OSVP) UDP datagram encoder and decoder.

Verified byte-for-byte against Unreal Engine 5.8:
- LiveLinkOpenTrackIODatagram.h
- LiveLinkOpenTrackIOParser.cpp (Fletcher-16 modulo 256!)
- LiveLinkOpenTrackIOTypes.h
"""

from __future__ import annotations

import json
import struct
import time
import uuid
from typing import Any, Optional

from openvp.models import CameraBodyProfile, LensProfile, Pose6DoF

OPENTRACKIO_HEADER_ID = b"OTrk"
ENCODING_JSON = 0x01
ENCODING_CBOR = 0x02

_DEFAULT_SOURCE_UUID = f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_DNS, 'VirtualQ.local')}"


def fletcher16_mod256(data: bytes) -> int:
    """Compute Fletcher-16 checksum with modulo 256, matching UE 5.8 LiveLinkOpenTrackIOParser.cpp."""
    c0 = 0
    c1 = 0
    for b in data:
        c0 = (c0 + b) & 0xFF
        c1 = (c1 + c0) & 0xFF
    return (c1 << 8) | c0


def encode_opentrackio_packet(
    pose: Pose6DoF,
    camera: CameraBodyProfile,
    lens: LensProfile,
    seq_num: int,
    target_hz: int = 60,
    source_id: str = _DEFAULT_SOURCE_UUID,
    include_static: bool = True,
    recording: bool = False,
    take_name: str = "",
    rec_frame: int = 0,
) -> bytes:
    """Encode an OpenTrackIO v1.0.0 JSON UDP packet with 16-byte OTrk header."""
    seq_clamped = ((seq_num - 1) % 65535) + 1
    ts_ns_total = int((pose.timestamp_s if pose.timestamp_s > 0 else time.time()) * 1_000_000_000)
    sec = ts_ns_total // 1_000_000_000
    nsec = ts_ns_total % 1_000_000_000

    fps = max(1, int(round(camera.fps_num / max(1, camera.fps_denom))))
    total_frames = int((pose.timestamp_s if pose.timestamp_s > 0 else time.time()) * fps)
    frames = total_frames % fps
    secs = (total_frames // fps) % 60
    mins = (total_frames // (fps * 60)) % 60
    hrs = (total_frames // (fps * 3600)) % 24

    payload_dict: dict[str, Any] = {
        "protocol": {"name": "OpenTrackIO", "version": [1, 0, 0]},
        "sampleId": f"urn:uuid:{uuid.uuid4()}",
        "sourceId": source_id,
        "sourceNumber": 1,
        "timing": {
            "mode": "internal",
            "sampleRate": {"num": target_hz, "denom": 1},
            "sequenceNumber": seq_clamped,
            "sampleTimestamp": {"seconds": sec, "nanoseconds": nsec},
            "timecode": {
                "hours": hrs,
                "minutes": mins,
                "seconds": secs,
                "frames": frames,
                "frameRate": {"num": camera.fps_num, "denom": camera.fps_denom},
            },
        },
        "transforms": [
            {
                "id": "Camera",
                "translation": {
                    "x": round(pose.x, 6),
                    "y": round(pose.y, 6),
                    "z": round(pose.z, 6),
                },
                "rotation": {
                    "pan": round(pose.pan, 5),
                    "tilt": round(pose.tilt, 5),
                    "roll": round(pose.roll, 5),
                },
                "scale": {"x": 1.0, "y": 1.0, "z": 1.0},
            }
        ],
        "lens": {
            "pinholeFocalLength": round(lens.current_focal_mm, 4),
            "focusDistance": round(lens.current_focus_m, 4),
            "fStop": round(lens.current_fstop, 3),
            "entrancePupilOffset": 0.0,
            "distortionOffset": {
                "x": round(lens.distortion.cx_offset_mm, 5),
                "y": round(lens.distortion.cy_offset_mm, 5),
            },
            "projectionOffset": {
                "x": round(lens.distortion.cx_offset_mm, 5),
                "y": round(lens.distortion.cy_offset_mm, 5),
            },
            "distortion": [
                {
                    "model": lens.distortion.model,
                    "radial": [
                        round(lens.distortion.k1, 7),
                        round(lens.distortion.k2, 7),
                        round(lens.distortion.k3, 7),
                    ],
                    "tangential": [
                        round(lens.distortion.p1, 7),
                        round(lens.distortion.p2, 7),
                    ],
                    "overscan": round(lens.distortion.overscan, 4),
                }
            ],
        },
        "tracker": {
            "recording": bool(recording),
            "takeName": take_name,
            "recFrame": int(rec_frame),
        },
    }

    if include_static:
        payload_dict["static"] = {
            "camera": {
                "make": camera.make,
                "model": camera.model,
                "serialNumber": camera.serial_number,
                "label": camera.label,
                "activeSensorPhysicalDimensions": {
                    "width": camera.sensor_width_mm,
                    "height": camera.sensor_height_mm,
                },
                "activeSensorResolution": {
                    "width": camera.res_width,
                    "height": camera.res_height,
                },
                "captureFrameRate": {"num": camera.fps_num, "denom": camera.fps_denom},
            },
            "lens": {
                "make": lens.make,
                "model": lens.model,
                "serialNumber": lens.serial_number,
                "nominalFocalLength": lens.nominal_focal_mm,
                "distortionOverscanMax": lens.distortion.overscan,
                "undistortionOverscanMax": lens.distortion.overscan,
            },
            "tracker": {
                "make": "OpenVP",
                "model": "VirtualQ",
                "serialNumber": "VIRTUALQ-HUB-01",
            },
        }

    payload_bytes = json.dumps(payload_dict, separators=(",", ":")).encode("utf-8")
    last_seg_and_len = 0x8000 | (len(payload_bytes) & 0x7FFF)
    header_14 = struct.pack(
        ">4sBBHIH",
        OPENTRACKIO_HEADER_ID,
        0,
        ENCODING_JSON,
        seq_clamped,
        0,
        last_seg_and_len,
    )
    checksum = fletcher16_mod256(header_14 + payload_bytes)
    return header_14 + struct.pack(">H", checksum) + payload_bytes


def decode_opentrackio_packet(data: bytes) -> dict[str, Any]:
    """Decode and validate an OpenTrackIO UDP datagram."""
    if len(data) < 16:
        raise ValueError(f"OpenTrackIO packet too short: {len(data)} bytes")
    ident, _reserved, encoding, seq_num, seg_offset, seg_len_flag, checksum = struct.unpack(
        ">4sBBHIHH", data[:16]
    )
    if ident != OPENTRACKIO_HEADER_ID:
        raise ValueError(f"Invalid OpenTrackIO magic: {ident!r}")
    payload_len = seg_len_flag & 0x7FFF
    if len(data) < 16 + payload_len:
        raise ValueError("Truncated OpenTrackIO payload")
    payload = data[16 : 16 + payload_len]
    expected_cs = fletcher16_mod256(data[:14] + payload)
    if checksum != expected_cs:
        raise ValueError(
            f"OpenTrackIO Fletcher-16 checksum mismatch: got 0x{checksum:04x}, expected 0x{expected_cs:04x}"
        )
    if encoding != ENCODING_JSON:
        raise ValueError(f"Unsupported OpenTrackIO encoding: 0x{encoding:02x}")
    return json.loads(payload.decode("utf-8"))
