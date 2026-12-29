"""Core Pydantic v2 data models for OpenVP-Studio."""

from __future__ import annotations

from typing import Optional
from pydantic import BaseModel, Field


class Pose6DoF(BaseModel):
    """6-DoF camera pose in OpenTrackIO right-handed coordinates:
    X = camera-right (m), Y = camera-forward (m), Z = up (m).
    Rotations are intrinsic ZXY Euler angles in degrees: pan, tilt, roll.
    """

    x: float = 0.0
    y: float = 0.0
    z: float = 1.5
    pan: float = 0.0
    tilt: float = 0.0
    roll: float = 0.0
    timestamp_s: float = 0.0
    source: str = "simulator"
    quality: float = Field(default=1.0, ge=0.0, le=1.0)


class DistortionModel(BaseModel):
    """Brown-Conrady lens distortion parameters matching OpenLensIO / UE 5.8."""

    model: str = "Brown-Conrady D-U"
    k1: float = 0.0
    k2: float = 0.0
    k3: float = 0.0
    p1: float = 0.0
    p2: float = 0.0
    cx_offset_mm: float = 0.0
    cy_offset_mm: float = 0.0
    overscan: float = 1.05
    reprojection_error_px: float = 0.0


class ZoomStopCalibration(BaseModel):
    """Calibrated distortion & nodal offset at a specific focal length / focus distance."""

    focal_length_mm: float
    focus_distance_m: float = 2.0
    distortion: DistortionModel = Field(default_factory=DistortionModel)
    entrance_pupil_offset_m: float = 0.0


class LensProfile(BaseModel):
    """Physical lens profile with live FIZ state and optional zoom-curve calibrations."""

    id: str
    make: str
    model: str
    serial_number: str = "OPENVP-LENS-001"
    is_zoom: bool = False
    min_focal_mm: float = 35.0
    max_focal_mm: float = 35.0
    nominal_focal_mm: float = 35.0
    min_fstop: float = 1.8
    max_fstop: float = 22.0
    current_focal_mm: float = 35.0
    current_focus_m: float = 2.5
    current_fstop: float = 2.8
    distortion: DistortionModel = Field(default_factory=DistortionModel)
    zoom_stops: list[ZoomStopCalibration] = Field(default_factory=list)
    calibrated: bool = False
    calibrated_at: Optional[str] = None


class CameraBodyProfile(BaseModel):
    """Physical camera body / sensor filmback profile."""

    id: str
    make: str
    model: str
    serial_number: str = "OPENVP-CAM-001"
    label: str = "MainCam"
    sensor_width_mm: float = 35.9
    sensor_height_mm: float = 24.0
    res_width: int = 1920
    res_height: int = 1080
    fps_num: int = 24
    fps_denom: int = 1


class RigOffset(BaseModel):
    """Rigid physical offset from tracker/iPhone optical center to mirrorless sensor/nodal point."""

    dx_cm: float = 0.0
    dy_cm: float = 0.0
    dz_cm: float = 0.0
    dpan_deg: float = 0.0
    dtilt_deg: float = 0.0
    droll_deg: float = 0.0


class SyncFilterConfig(BaseModel):
    """One-Euro smoothing, HDMI capture delay alignment, and LED wall lookahead."""

    one_euro_enabled: bool = True
    min_cutoff: float = 8.0
    beta: float = 0.45
    d_cutoff: float = 1.0
    video_delay_ms: float = Field(default=0.0, ge=0.0, le=250.0)
    prediction_ms: float = Field(default=0.0, ge=0.0, le=40.0)


class OutputConfig(BaseModel):
    """Network output destinations for Unreal Engine 5.8, FreeD, and Blender."""

    opentrackio_enabled: bool = True
    opentrackio_host: str = "127.0.0.1"
    opentrackio_port: int = 55555
    freed_enabled: bool = True
    freed_host: str = "127.0.0.1"
    freed_port: int = 40000
    freed_camera_id: int = 1
    blender_enabled: bool = True
    blender_host: str = "127.0.0.1"
    blender_port: int = 55556
    target_hz: int = Field(default=60, ge=24, le=120)


class PhoneCameraSpec(BaseModel):
    """Phone camera sensor & focal length specification for viewport matching."""

    model: str = "iPhone 17 Pro (Main 24mm)"
    sensor_width_mm: float = 9.8
    sensor_height_mm: float = 7.35
    focal_length_mm: float = 6.86
    res_width: int = 1920
    res_height: int = 1080


class ViewportMatchResult(BaseModel):
    """Normalized crop box & FOV comparison to match phone viewport to mirrorless camera."""

    mirrorless_hfov_deg: float
    mirrorless_vfov_deg: float
    phone_hfov_deg: float
    phone_vfov_deg: float
    crop_scale_x: float
    crop_scale_y: float
    crop_box_norm: dict[str, float]
    phone_zoom_factor: float
    recommended_phone_preset: str = "iphone17_main_24mm"
    equiv_35mm_focal: float = 35.0
    warning: Optional[str] = None


class ChromaKeyConfig(BaseModel):
    """Real-time green/blue screen chroma key & spill suppression settings."""

    enabled: bool = True
    key_color: str = "green"
    hue_center: int = 60
    hue_range: int = 22
    sat_min: int = 55
    val_min: int = 40
    spill_suppress: float = Field(default=0.65, ge=0.0, le=1.0)
    feather_px: int = Field(default=3, ge=0, le=15)
    overlay_opacity: float = Field(default=1.0, ge=0.0, le=1.0)


class TakeFrame(BaseModel):
    """Single recorded frame of 3D camera pose + lens metadata."""

    frame_idx: int
    time_s: float
    timecode: str
    x: float
    y: float
    z: float
    pan: float
    tilt: float
    roll: float
    focal_length_mm: float
    focus_distance_m: float
    fstop: float
    k1: float = 0.0
    k2: float = 0.0
    k3: float = 0.0
    p1: float = 0.0
    p2: float = 0.0


class TakeMetadata(BaseModel):
    """Metadata for a recorded 3D camera take."""

    take_id: str
    name: str
    created_at: str
    fps: float
    frame_count: int
    duration_s: float
    camera: CameraBodyProfile
    lens: LensProfile
    has_video: bool = False
    video_filename: Optional[str] = None
