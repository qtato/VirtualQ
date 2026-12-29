"""4-Layer Mirrorless Lens & Camera Auto-Detector:
1. Windows USB/WPD PnP device scanner (Sony, Canon, Nikon, Fujifilm, Panasonic, Blackmagic, Elgato)
2. EXIF metadata parser (from tethered JPEG/RAW or uploaded reference photo)
3. Optical ChArUco focal-length fingerprinting (for manual/vintage lenses)
4. Live FIZ encoder mapping
"""

from __future__ import annotations

import io
import json
import subprocess
from typing import Any, Optional

import exifread

from openvp.models import LensProfile

_USB_VENDORS = {
    "054C": "Sony",
    "04A9": "Canon",
    "04B0": "Nikon",
    "04CB": "Fujifilm",
    "04DA": "Panasonic",
    "1EDB": "Blackmagic Design",
    "0FD9": "Elgato",
    "05AC": "Apple",
}


def scan_windows_usb_cameras() -> list[dict[str, str]]:
    """Query Windows PnP devices for connected mirrorless cameras and HDMI capture cards."""
    ps_cmd = (
        "Get-PnpDevice -PresentOnly | "
        "Where-Object { $_.InstanceId -match 'VID_(054C|04A9|04B0|04CB|04DA|1EDB|0FD9|05AC)' } | "
        "Select-Object FriendlyName, Class, InstanceId | ConvertTo-Json -Compress"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return []
        raw = json.loads(res.stdout)
        items = raw if isinstance(raw, list) else [raw]
        results = []
        for item in items:
            iid = str(item.get("InstanceId", ""))
            vendor = "Unknown"
            for vid, name in _USB_VENDORS.items():
                if f"VID_{vid}" in iid.upper():
                    vendor = name
                    break
            results.append(
                {
                    "vendor": vendor,
                    "name": str(item.get("FriendlyName", "USB Device")),
                    "class": str(item.get("Class", "")),
                    "instance_id": iid,
                }
            )
        return results
    except Exception:
        return []


def _ratio_to_float(tag: Any) -> Optional[float]:
    if tag is None or not getattr(tag, "values", None):
        return None
    v = tag.values[0]
    if hasattr(v, "num") and hasattr(v, "den") and v.den != 0:
        return float(v.num) / float(v.den)
    try:
        return float(v)
    except Exception:
        return None


def parse_exif_bytes(image_bytes: bytes) -> dict[str, Any]:
    """Extract camera make/model, lens model, focal length, and f-stop from image EXIF."""
    tags = exifread.process_file(io.BytesIO(image_bytes), details=False)
    make = str(tags.get("Image Make", "")).strip()
    model = str(tags.get("Image Model", "")).strip()
    lens_model = str(tags.get("EXIF LensModel", "")).strip()
    focal_mm = _ratio_to_float(tags.get("EXIF FocalLength"))
    fstop = _ratio_to_float(tags.get("EXIF FNumber"))
    return {
        "make": make,
        "model": model,
        "lens_model": lens_model,
        "focal_length_mm": focal_mm,
        "fstop": fstop,
    }


def match_lens_by_focal_length(
    focal_mm: float,
    lenses: list[LensProfile],
) -> Optional[LensProfile]:
    """Find the closest lens in the database to an optically measured focal length."""
    if not lenses:
        return None
    best = None
    best_dist = 1e9
    for lens in lenses:
        if lens.is_zoom and lens.min_focal_mm <= focal_mm <= lens.max_focal_mm:
            dist = abs(lens.current_focal_mm - focal_mm) * 0.1
        else:
            dist = abs(lens.nominal_focal_mm - focal_mm)
        if dist < best_dist:
            best_dist = dist
            best = lens
    return best
