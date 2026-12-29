"""Phone-to-Mirrorless Viewport Matcher & Dual-View 6-DoF ChArUco Rig Aligner."""

from __future__ import annotations

import math
from typing import Any

import cv2
import numpy as np

from openvp.models import (
    CameraBodyProfile,
    LensProfile,
    PhoneCameraSpec,
    RigOffset,
    ViewportMatchResult,
)
from openvp.tracking.filters import _mat_to_zxy_deg

PHONE_PRESETS: dict[str, PhoneCameraSpec] = {
    "iphone17_ultrawide_13mm": PhoneCameraSpec(
        model="iPhone 17 Pro (0.5x Ultra-Wide 13mm eq)",
        sensor_width_mm=5.6,
        sensor_height_mm=4.2,
        focal_length_mm=2.22,
    ),
    "iphone17_main_24mm": PhoneCameraSpec(
        model="iPhone 17 Pro (1x Main 24mm eq)",
        sensor_width_mm=9.8,
        sensor_height_mm=7.35,
        focal_length_mm=6.86,
    ),
    "iphone17_tele_100mm": PhoneCameraSpec(
        model="iPhone 17 Pro (4x/5x Tele 100mm eq)",
        sensor_width_mm=7.0,
        sensor_height_mm=5.25,
        focal_length_mm=18.0,
    ),
}


def auto_select_phone_spec(
    camera: CameraBodyProfile,
    lens: LensProfile,
) -> tuple[str, PhoneCameraSpec]:
    """Automatically pick the best iPhone 17 Pro rear lens for the active mirrorless lens."""
    equiv_35mm = max(1.0, lens.current_focal_mm) * (36.0 / max(1.0, camera.sensor_width_mm))
    if equiv_35mm < 23.0:
        preset_id = "iphone17_ultrawide_13mm"
    elif equiv_35mm >= 95.0:
        preset_id = "iphone17_tele_100mm"
    else:
        preset_id = "iphone17_main_24mm"
    return preset_id, PHONE_PRESETS[preset_id].model_copy()


def compute_viewport_match(
    camera: CameraBodyProfile,
    lens: LensProfile,
    phone: PhoneCameraSpec,
) -> ViewportMatchResult:
    """Compute exact FOVs and normalized crop frame-lines on the phone to match the mirrorless lens."""
    m_focal = max(1.0, lens.current_focal_mm)
    p_focal = max(0.5, phone.focal_length_mm)

    m_hfov = 2.0 * math.degrees(math.atan(camera.sensor_width_mm / (2.0 * m_focal)))
    m_vfov = 2.0 * math.degrees(math.atan(camera.sensor_height_mm / (2.0 * m_focal)))
    p_hfov = 2.0 * math.degrees(math.atan(phone.sensor_width_mm / (2.0 * p_focal)))
    p_vfov = 2.0 * math.degrees(math.atan(phone.sensor_height_mm / (2.0 * p_focal)))

    crop_scale_x = math.tan(math.radians(m_hfov / 2.0)) / max(1e-6, math.tan(math.radians(p_hfov / 2.0)))
    crop_scale_y = math.tan(math.radians(m_vfov / 2.0)) / max(1e-6, math.tan(math.radians(p_vfov / 2.0)))
    phone_zoom_factor = round(1.0 / max(0.1, crop_scale_x), 2)

    warning = None
    if crop_scale_x > 1.0 or crop_scale_y > 1.0:
        warning = (
            "Mirrorless lens is wider than this iPhone lens — switch iPhone to "
            "0.5x Ultra-Wide (13mm eq) for full framing preview."
        )

    cx = max(0.05, min(1.0, crop_scale_x))
    cy = max(0.05, min(1.0, crop_scale_y))
    crop_box_norm = {
        "x": round((1.0 - cx) / 2.0, 4),
        "y": round((1.0 - cy) / 2.0, 4),
        "w": round(cx, 4),
        "h": round(cy, 4),
    }

    equiv_35mm = round(m_focal * (36.0 / max(1.0, camera.sensor_width_mm)), 1)
    rec_preset, _ = auto_select_phone_spec(camera, lens)

    return ViewportMatchResult(
        mirrorless_hfov_deg=round(m_hfov, 2),
        mirrorless_vfov_deg=round(m_vfov, 2),
        phone_hfov_deg=round(p_hfov, 2),
        phone_vfov_deg=round(p_vfov, 2),
        crop_scale_x=round(crop_scale_x, 4),
        crop_scale_y=round(crop_scale_y, 4),
        crop_box_norm=crop_box_norm,
        phone_zoom_factor=phone_zoom_factor,
        recommended_phone_preset=rec_preset,
        equiv_35mm_focal=equiv_35mm,
        warning=warning,
    )


def solve_dual_camera_rig_offset(
    mirrorless_bgr: np.ndarray,
    phone_bgr: np.ndarray,
    mirrorless_K: np.ndarray,
    mirrorless_dist: np.ndarray,
    phone_K: np.ndarray,
    phone_dist: np.ndarray,
    squares_x: int = 7,
    squares_y: int = 5,
    square_mm: float = 35.0,
    marker_mm: float = 26.0,
) -> dict[str, Any]:
    """Solve rigid 6-DoF offset from phone camera to mirrorless camera using a shared ChArUco view."""
    dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_5X5_100)
    board = cv2.aruco.CharucoBoard(
        (squares_x, squares_y), square_mm / 1000.0, marker_mm / 1000.0, dictionary
    )
    detector = cv2.aruco.CharucoDetector(board)

    def _solve_cam(img_bgr: np.ndarray, K: np.ndarray, dist: np.ndarray, label: str):
        gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
        corners, ids, _, _ = detector.detectBoard(gray)
        n = 0 if ids is None else len(ids)
        if corners is None or ids is None or n < 6:
            raise ValueError(f"Detected only {n} ChArUco corners in {label} image (need >= 6).")
        obj_pts, img_pts = board.matchImagePoints(corners, ids)
        if len(obj_pts) < 6:
            raise ValueError(f"Matched only {len(obj_pts)} ChArUco points in {label} image (need >= 6).")
        ok, rvec, tvec = cv2.solvePnP(obj_pts, img_pts, K, dist, flags=cv2.SOLVEPNP_ITERATIVE)
        if not ok:
            raise ValueError(f"solvePnP failed for {label} image.")
        R, _ = cv2.Rodrigues(rvec)
        T = np.eye(4, dtype=np.float64)
        T[:3, :3] = R
        T[:3, 3] = tvec.reshape(3)
        return T, n

    T_cam_from_board, n_cam = _solve_cam(mirrorless_bgr, mirrorless_K, mirrorless_dist, "mirrorless")
    T_phone_from_board, n_phone = _solve_cam(phone_bgr, phone_K, phone_dist, "phone")

    # Relative transform: mirrorless camera pose expressed in phone camera coordinates (OpenCV frame)
    T_p_c = T_phone_from_board @ np.linalg.inv(T_cam_from_board)

    # Convert OpenCV (X right, Y down, Z forward) -> OpenTrackIO (X right, Y forward, Z up)
    S = np.array(
        [[1.0, 0.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [0.0, -1.0, 0.0, 0.0], [0.0, 0.0, 0.0, 1.0]],
        dtype=np.float64,
    )
    T_ot = S @ T_p_c @ S.T
    dx_cm, dy_cm, dz_cm = (T_ot[:3, 3] * 100.0).tolist()
    dpan, dtilt, droll = _mat_to_zxy_deg(T_ot[:3, :3])

    rig_offset = RigOffset(
        dx_cm=round(float(dx_cm), 2),
        dy_cm=round(float(dy_cm), 2),
        dz_cm=round(float(dz_cm), 2),
        dpan_deg=round(float(dpan), 2),
        dtilt_deg=round(float(dtilt), 2),
        droll_deg=round(float(droll), 2),
    )
    return {
        "rig_offset": rig_offset,
        "mirrorless_corners": n_cam,
        "phone_corners": n_phone,
    }
