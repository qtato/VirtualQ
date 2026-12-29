"""Persistent JSON database of Camera Bodies, Lenses, and Zoom-Curve Distortion."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from openvp.models import CameraBodyProfile, DistortionModel, LensProfile


def _default_cameras() -> list[CameraBodyProfile]:
    return [
        CameraBodyProfile(
            id="sony_a7iv",
            make="Sony",
            model="ILCE-7M4 (A7 IV)",
            sensor_width_mm=35.9,
            sensor_height_mm=24.0,
            res_width=1920,
            res_height=1080,
        ),
        CameraBodyProfile(
            id="sony_fx3",
            make="Sony",
            model="ILME-FX3",
            sensor_width_mm=35.6,
            sensor_height_mm=23.8,
            res_width=1920,
            res_height=1080,
        ),
        CameraBodyProfile(
            id="canon_r5",
            make="Canon",
            model="EOS R5",
            sensor_width_mm=36.0,
            sensor_height_mm=24.0,
            res_width=1920,
            res_height=1080,
        ),
        CameraBodyProfile(
            id="nikon_z6iii",
            make="Nikon",
            model="Z 6III",
            sensor_width_mm=35.9,
            sensor_height_mm=23.9,
            res_width=1920,
            res_height=1080,
        ),
        CameraBodyProfile(
            id="fuji_xt5",
            make="Fujifilm",
            model="X-T5 (APS-C)",
            sensor_width_mm=23.5,
            sensor_height_mm=15.6,
            res_width=1920,
            res_height=1080,
        ),
        CameraBodyProfile(
            id="iphone_17_pro",
            make="Apple",
            model="iPhone 17 Pro (Main 24mm)",
            sensor_width_mm=9.8,
            sensor_height_mm=7.3,
            res_width=1920,
            res_height=1080,
            fps_num=60,
            fps_denom=1,
        ),
    ]


def _default_lenses() -> list[LensProfile]:
    return [
        LensProfile(
            id="prime_24mm_f14",
            make="Generic",
            model="24mm f/1.4 Prime",
            is_zoom=False,
            min_focal_mm=24.0,
            max_focal_mm=24.0,
            nominal_focal_mm=24.0,
            current_focal_mm=24.0,
            min_fstop=1.4,
            distortion=DistortionModel(k1=-0.08, k2=0.015, overscan=1.06),
        ),
        LensProfile(
            id="prime_35mm_f18",
            make="Generic",
            model="35mm f/1.8 Prime",
            is_zoom=False,
            min_focal_mm=35.0,
            max_focal_mm=35.0,
            nominal_focal_mm=35.0,
            current_focal_mm=35.0,
            min_fstop=1.8,
            distortion=DistortionModel(k1=-0.04, k2=0.008, overscan=1.04),
        ),
        LensProfile(
            id="prime_50mm_f18",
            make="Generic",
            model="50mm f/1.8 Prime",
            is_zoom=False,
            min_focal_mm=50.0,
            max_focal_mm=50.0,
            nominal_focal_mm=50.0,
            current_focal_mm=50.0,
            min_fstop=1.8,
            distortion=DistortionModel(k1=-0.015, k2=0.003, overscan=1.02),
        ),
        LensProfile(
            id="zoom_24_70_f28",
            make="Generic",
            model="24-70mm f/2.8 Zoom",
            is_zoom=True,
            min_focal_mm=24.0,
            max_focal_mm=70.0,
            nominal_focal_mm=35.0,
            current_focal_mm=35.0,
            min_fstop=2.8,
            distortion=DistortionModel(k1=-0.05, k2=0.01, overscan=1.05),
        ),
        LensProfile(
            id="iphone_17_pro_main",
            make="Apple",
            model="iPhone 17 Pro 24mm f/1.78",
            is_zoom=False,
            min_focal_mm=6.86,
            max_focal_mm=6.86,
            nominal_focal_mm=6.86,
            current_focal_mm=6.86,
            min_fstop=1.78,
            distortion=DistortionModel(k1=-0.02, k2=0.005, overscan=1.03),
        ),
    ]


class ProfileDatabase:
    """Loads and persists camera and lens profiles in JSON."""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.cameras: dict[str, CameraBodyProfile] = {}
        self.lenses: dict[str, LensProfile] = {}
        self.load()

    def load(self) -> None:
        if self.db_path.exists():
            data = json.loads(self.db_path.read_text(encoding="utf-8"))
            self.cameras = {c["id"]: CameraBodyProfile(**c) for c in data.get("cameras", [])}
            self.lenses = {l["id"]: LensProfile(**l) for l in data.get("lenses", [])}
        if not self.cameras:
            for c in _default_cameras():
                self.cameras[c.id] = c
        if not self.lenses:
            for l in _default_lenses():
                self.lenses[l.id] = l
        self.save()

    def save(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "cameras": [c.model_dump() for c in self.cameras.values()],
            "lenses": [l.model_dump() for l in self.lenses.values()],
        }
        self.db_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def upsert_lens(self, lens: LensProfile) -> None:
        self.lenses[lens.id] = lens
        self.save()

    def upsert_camera(self, cam: CameraBodyProfile) -> None:
        self.cameras[cam.id] = cam
        self.save()

    def interpolate_distortion(self, lens: LensProfile, focal_mm: float) -> DistortionModel:
        """Linearly interpolate Brown-Conrady distortion across calibrated zoom stops."""
        if not lens.zoom_stops:
            return lens.distortion
        stops = sorted(lens.zoom_stops, key=lambda s: s.focal_length_mm)
        if focal_mm <= stops[0].focal_length_mm:
            return stops[0].distortion
        if focal_mm >= stops[-1].focal_length_mm:
            return stops[-1].distortion
        for i in range(len(stops) - 1):
            a, b = stops[i], stops[i + 1]
            if a.focal_length_mm <= focal_mm <= b.focal_length_mm:
                t = (focal_mm - a.focal_length_mm) / max(1e-6, b.focal_length_mm - a.focal_length_mm)
                return DistortionModel(
                    model=a.distortion.model,
                    k1=a.distortion.k1 + t * (b.distortion.k1 - a.distortion.k1),
                    k2=a.distortion.k2 + t * (b.distortion.k2 - a.distortion.k2),
                    k3=a.distortion.k3 + t * (b.distortion.k3 - a.distortion.k3),
                    p1=a.distortion.p1 + t * (b.distortion.p1 - a.distortion.p1),
                    p2=a.distortion.p2 + t * (b.distortion.p2 - a.distortion.p2),
                    cx_offset_mm=a.distortion.cx_offset_mm + t * (b.distortion.cx_offset_mm - a.distortion.cx_offset_mm),
                    cy_offset_mm=a.distortion.cy_offset_mm + t * (b.distortion.cy_offset_mm - a.distortion.cy_offset_mm),
                    overscan=a.distortion.overscan + t * (b.distortion.overscan - a.distortion.overscan),
                    reprojection_error_px=max(a.distortion.reprojection_error_px, b.distortion.reprojection_error_px),
                )
        return lens.distortion
