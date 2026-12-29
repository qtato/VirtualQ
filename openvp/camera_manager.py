"""Unified thread-safe CameraManager shared across Live Layering, Calibration, AprilTag, and Phone Return."""

from __future__ import annotations

import threading
import time
from typing import Any, Optional

import cv2
import numpy as np


class CameraManager:
    """Single background capture thread so all VirtualQ modules share one camera without conflicts."""

    def __init__(self):
        self._lock = threading.Lock()
        self._cap: Optional[cv2.VideoCapture] = None
        self._device_index: Optional[int] = None
        self._latest_frame: Optional[np.ndarray] = None
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @property
    def is_open(self) -> bool:
        return self._cap is not None and self._cap.isOpened()

    @property
    def device_index(self) -> Optional[int]:
        return self._device_index if self.is_open else None

    def scan_devices(self, max_idx: int = 5) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for idx in range(max_idx):
            if self.is_open and idx == self._device_index:
                w = int(self._cap.get(cv2.CAP_PROP_FRAME_WIDTH)) if self._cap else 1920
                h = int(self._cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) if self._cap else 1080
                found.append({"index": idx, "width": w, "height": h, "active": True})
                continue
            cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
            if cap.isOpened():
                w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                found.append({"index": idx, "width": w, "height": h, "active": False})
                cap.release()
        return found

    def open(self, device_index: int = 0) -> bool:
        self.close()
        cap = cv2.VideoCapture(device_index, cv2.CAP_DSHOW)
        if not cap.isOpened():
            return False
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        self._cap = cap
        self._device_index = device_index
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._thread.start()
        return True

    def _capture_loop(self) -> None:
        while not self._stop_event.is_set() and self._cap is not None and self._cap.isOpened():
            ok, frame = self._cap.read()
            if ok and frame is not None:
                with self._lock:
                    self._latest_frame = frame
            else:
                time.sleep(0.01)

    def get_latest_frame(self) -> Optional[np.ndarray]:
        with self._lock:
            return None if self._latest_frame is None else self._latest_frame.copy()

    def set_uploaded_frame(self, frame_bgr: np.ndarray) -> None:
        with self._lock:
            self._latest_frame = frame_bgr.copy()

    def close(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        if self._cap is not None:
            self._cap.release()
            self._cap = None
        self._device_index = None
