"""OpenCV 4.10+ AprilTag (DICT_APRILTAG_36h11) optical witness camera tracker."""

from __future__ import annotations

import math
import time
from typing import Optional

import cv2
import numpy as np

from openvp.models import Pose6DoF


class OpticalAprilTagTracker:
    """Detects printed AprilTag 36h11 stage anchors to provide drift-free 6DoF poses."""

    def __init__(self, tag_size_m: float = 0.12):
        self.tag_size_m = tag_size_m
        self.dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_APRILTAG_36h11)
        self.detector_params = cv2.aruco.DetectorParameters()
        self.detector = cv2.aruco.ArucoDetector(self.dictionary, self.detector_params)
        self.last_annotated_jpeg: Optional[bytes] = None

    def process_frame(
        self,
        frame_bgr: np.ndarray,
        camera_matrix: Optional[np.ndarray] = None,
        dist_coeffs: Optional[np.ndarray] = None,
    ) -> Optional[Pose6DoF]:
        """Detect AprilTags in a BGR frame and solve camera 6DoF pose."""
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        corners, ids, _ = self.detector.detectMarkers(gray)

        annotated = frame_bgr.copy()
        if ids is not None and len(ids) > 0:
            cv2.aruco.drawDetectedMarkers(annotated, corners, ids)

        h, w = gray.shape[:2]
        if camera_matrix is None:
            fx = float(w) * 1.1
            camera_matrix = np.array(
                [[fx, 0.0, w / 2.0], [0.0, fx, h / 2.0], [0.0, 0.0, 1.0]], dtype=np.float64
            )
        if dist_coeffs is None:
            dist_coeffs = np.zeros((5, 1), dtype=np.float64)

        pose: Optional[Pose6DoF] = None
        if ids is not None and len(ids) > 0:
            half = self.tag_size_m / 2.0
            obj_pts = np.array(
                [[-half, half, 0.0], [half, half, 0.0], [half, -half, 0.0], [-half, -half, 0.0]],
                dtype=np.float64,
            )
            img_pts = corners[0].reshape(4, 2).astype(np.float64)
            ok, rvec, tvec = cv2.solvePnP(
                obj_pts, img_pts, camera_matrix, dist_coeffs, flags=cv2.SOLVEPNP_IPPE_SQUARE
            )
            if ok:
                cv2.drawFrameAxes(annotated, camera_matrix, dist_coeffs, rvec, tvec, self.tag_size_m * 0.6)
                R_tag_cam, _ = cv2.Rodrigues(rvec)
                R_cam_world = R_tag_cam.T
                t_cam_world = -R_cam_world @ tvec.reshape(3)

                # Map OpenCV camera coords (X right, Y down, Z forward) -> OpenTrackIO (X right, Y forward, Z up)
                x_m = float(t_cam_world[0])
                y_m = float(t_cam_world[2])
                z_m = float(-t_cam_world[1])

                sy = math.sqrt(float(R_cam_world[0, 0]) ** 2 + float(R_cam_world[1, 0]) ** 2)
                if sy > 1e-6:
                    tilt = math.degrees(math.atan2(float(R_cam_world[2, 1]), float(R_cam_world[2, 2])))
                    roll = math.degrees(math.atan2(-float(R_cam_world[2, 0]), sy))
                    pan = math.degrees(math.atan2(float(R_cam_world[1, 0]), float(R_cam_world[0, 0])))
                else:
                    tilt = math.degrees(math.atan2(-float(R_cam_world[1, 2]), float(R_cam_world[1, 1])))
                    roll = math.degrees(math.atan2(-float(R_cam_world[2, 0]), sy))
                    pan = 0.0

                pose = Pose6DoF(
                    x=x_m,
                    y=y_m,
                    z=z_m,
                    pan=pan,
                    tilt=tilt,
                    roll=roll,
                    timestamp_s=time.monotonic(),
                    source="optical_apriltag",
                    quality=min(1.0, 0.7 + 0.1 * len(ids)),
                )

        ok_jpg, buf = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 80])
        if ok_jpg:
            self.last_annotated_jpeg = buf.tobytes()

        return pose
