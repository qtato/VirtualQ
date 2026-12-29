"""OpenCV 4.10+ ChArUco Lens Distortion Calibration & Printable Target Generator."""

from __future__ import annotations

import io
import time
from datetime import datetime, timezone
from typing import Any, Optional

import cv2
import numpy as np
from PIL import Image, ImageDraw

from openvp.models import DistortionModel


def generate_charuco_board_png(
    squares_x: int = 7,
    squares_y: int = 5,
    square_mm: float = 35.0,
    marker_mm: float = 26.0,
    px_per_mm: float = 6.0,
) -> bytes:
    """Generate a crisp printable ChArUco calibration target PNG."""
    dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_5X5_100)
    board = cv2.aruco.CharucoBoard(
        (squares_x, squares_y),
        square_mm / 1000.0,
        marker_mm / 1000.0,
        dictionary,
    )
    w_px = int(round(squares_x * square_mm * px_per_mm))
    h_px = int(round(squares_y * square_mm * px_per_mm))
    img_gray = board.generateImage((w_px, h_px), marginSize=int(10 * px_per_mm), borderBits=1)

    pil_img = Image.fromarray(img_gray).convert("RGB")
    draw = ImageDraw.Draw(pil_img)
    draw.text(
        (20, 12),
        f"VirtualQ ChArUco ({squares_x}x{squares_y}) | Square={square_mm}mm | Marker={marker_mm}mm | Print at 100% Scale",
        fill=(30, 30, 30),
    )
    buf = io.BytesIO()
    pil_img.save(buf, format="PNG")
    return buf.getvalue()


def generate_apriltag_sheet_png(tag_ids: list[int] | None = None, tag_px: int = 320) -> bytes:
    """Generate a printable 2x2 sheet of AprilTag 36h11 stage anchors."""
    if tag_ids is None:
        tag_ids = [0, 1, 2, 3]
    dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_APRILTAG_36h11)
    pad = 80
    cols = 2
    rows = max(1, (len(tag_ids) + 1) // 2)
    canvas = Image.new("RGB", (cols * (tag_px + pad) + pad, rows * (tag_px + pad) + pad), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)

    for idx, tid in enumerate(tag_ids):
        r, c = divmod(idx, cols)
        x0 = pad + c * (tag_px + pad)
        y0 = pad + r * (tag_px + pad)
        tag_arr = cv2.aruco.generateImageMarker(dictionary, tid, tag_px)
        canvas.paste(Image.fromarray(tag_arr).convert("RGB"), (x0, y0))
        draw.text((x0, y0 + tag_px + 12), f"AprilTag 36h11 ID: {tid}", fill=(0, 0, 0))

    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    return buf.getvalue()


class CameraCalibratorSession:
    """Collects ChArUco frames and solves Brown-Conrady intrinsics & distortion."""

    def __init__(
        self,
        squares_x: int = 7,
        squares_y: int = 5,
        square_mm: float = 35.0,
        marker_mm: float = 26.0,
    ):
        self.squares_x = squares_x
        self.squares_y = squares_y
        self.square_mm = square_mm
        self.marker_mm = marker_mm
        self.dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_5X5_100)
        self.board = cv2.aruco.CharucoBoard(
            (squares_x, squares_y),
            square_mm / 1000.0,
            marker_mm / 1000.0,
            self.dictionary,
        )
        det_params = cv2.aruco.DetectorParameters()
        det_params.adaptiveThreshWinSizeMin = 3
        det_params.adaptiveThreshWinSizeMax = 53
        det_params.adaptiveThreshWinSizeStep = 10
        det_params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
        self.detector = cv2.aruco.CharucoDetector(
            self.board, cv2.aruco.CharucoParameters(), det_params
        )
        self.obj_points_list: list[np.ndarray] = []
        self.img_points_list: list[np.ndarray] = []
        self.image_size: Optional[tuple[int, int]] = None
        self.last_preview_jpeg: Optional[bytes] = None
        self.auto_capture: bool = False
        self.last_corners: int = 0
        self._last_centroid: Optional[np.ndarray] = None
        self._last_cap_t: float = 0.0

    def reset(self) -> None:
        self.obj_points_list.clear()
        self.img_points_list.clear()
        self.image_size = None
        self.last_corners = 0
        self._last_centroid = None
        self._last_cap_t = 0.0

    def should_auto_capture(self, charuco_corners: Optional[np.ndarray], now_s: float) -> bool:
        if not self.auto_capture or charuco_corners is None or len(charuco_corners) < 6:
            return False
        if len(self.obj_points_list) >= 15:
            return False
        if (now_s - self._last_cap_t) < 1.0:
            return False
        centroid = charuco_corners.reshape(-1, 2).mean(axis=0)
        if self._last_centroid is None:
            return True
        return float(np.linalg.norm(centroid - self._last_centroid)) >= 35.0

    def add_frame(self, frame_bgr: np.ndarray, capture: bool = True, allow_auto: bool = False) -> dict[str, Any]:
        """Detect ChArUco corners in a frame (downscaling >1920px photos); optionally store for calibration."""
        if frame_bgr.shape[1] > 1920:
            scale = 1920.0 / float(frame_bgr.shape[1])
            frame_bgr = cv2.resize(
                frame_bgr,
                (1920, int(round(frame_bgr.shape[0] * scale))),
                interpolation=cv2.INTER_AREA,
            )
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        h, w = gray.shape[:2]
        charuco_corners, charuco_ids, marker_corners, marker_ids = self.detector.detectBoard(gray)

        annotated = frame_bgr.copy()
        num_corners = 0 if charuco_ids is None else len(charuco_ids)
        self.last_corners = num_corners
        if marker_ids is not None and len(marker_ids) > 0:
            cv2.aruco.drawDetectedMarkers(annotated, marker_corners, marker_ids)
        if charuco_corners is not None and num_corners > 0:
            for pt in charuco_corners.reshape(-1, 2):
                cv2.circle(annotated, (int(round(pt[0])), int(round(pt[1]))), 6, (0, 255, 128), -1)

        now_s = time.monotonic()
        do_capture = capture or (allow_auto and self.should_auto_capture(charuco_corners, now_s))

        accepted = False
        if do_capture and num_corners >= 6:
            obj_pts, img_pts = self.board.matchImagePoints(charuco_corners, charuco_ids)
            if len(obj_pts) >= 6:
                self.obj_points_list.append(obj_pts)
                self.img_points_list.append(img_pts)
                self.image_size = (w, h)
                self._last_centroid = charuco_corners.reshape(-1, 2).mean(axis=0)
                self._last_cap_t = now_s
                accepted = True

        hud_color = (16, 185, 129) if num_corners >= 6 else (80, 140, 255)
        auto_tag = " [AUTO ON]" if self.auto_capture else ""
        hud_text = (
            f"ChArUco: {num_corners} corners | {len(self.obj_points_list)}/10 saved{auto_tag}"
            if num_corners >= 6
            else f"ChArUco: {num_corners} corners - Show board clearly{auto_tag}"
        )
        cv2.rectangle(annotated, (12, 12), (620, 50), (15, 20, 30), -1)
        cv2.putText(annotated, hud_text, (22, 38), cv2.FONT_HERSHEY_SIMPLEX, 0.7, hud_color, 2)

        ok_jpg, buf = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 82])
        if ok_jpg:
            self.last_preview_jpeg = buf.tobytes()

        return {
            "detected_corners": num_corners,
            "accepted": accepted,
            "frame_count": len(self.obj_points_list),
        }

    def solve(self, sensor_width_mm: float = 35.9, sensor_height_mm: float = 24.0) -> dict[str, Any]:
        """Run cv2.calibrateCamera and return Brown-Conrady distortion + focal length."""
        if len(self.obj_points_list) < 5 or self.image_size is None:
            raise ValueError(
                f"Need at least 5 valid ChArUco frames to solve, currently have {len(self.obj_points_list)}"
            )

        w, h = self.image_size
        rms, K, dist, _rvecs, _tvecs = cv2.calibrateCamera(
            self.obj_points_list,
            self.img_points_list,
            (w, h),
            None,
            None,
        )
        fx = float(K[0, 0])
        fy = float(K[1, 1])
        cx = float(K[0, 2])
        cy = float(K[1, 2])
        d = dist.ravel().tolist()
        k1 = float(d[0]) if len(d) > 0 else 0.0
        k2 = float(d[1]) if len(d) > 1 else 0.0
        p1 = float(d[2]) if len(d) > 2 else 0.0
        p2 = float(d[3]) if len(d) > 3 else 0.0
        k3 = float(d[4]) if len(d) > 4 else 0.0

        focal_mm = fx * sensor_width_mm / float(w)
        cx_offset_mm = (cx - w / 2.0) * (sensor_width_mm / float(w))
        cy_offset_mm = (cy - h / 2.0) * (sensor_height_mm / float(h))
        overscan = round(min(1.25, max(1.02, 1.0 + abs(k1) * 0.35)), 3)

        distortion = DistortionModel(
            model="Brown-Conrady D-U",
            k1=k1,
            k2=k2,
            k3=k3,
            p1=p1,
            p2=p2,
            cx_offset_mm=cx_offset_mm,
            cy_offset_mm=cy_offset_mm,
            overscan=overscan,
            reprojection_error_px=float(rms),
        )
        return {
            "rms_error_px": float(rms),
            "fx": fx,
            "fy": fy,
            "cx": cx,
            "cy": cy,
            "focal_length_mm": round(focal_mm, 2),
            "distortion": distortion,
            "calibrated_at": datetime.now(timezone.utc).isoformat(),
        }
