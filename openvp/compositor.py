"""Real-time Green/Blue Screen Chroma Keyer & Live 3D Layering Compositor."""

from __future__ import annotations

from typing import Optional

import cv2
import numpy as np

from openvp.models import ChromaKeyConfig


class LiveCompositor:
    """Captures live HDMI/webcam footage and keys green/blue screen with spill suppression."""

    def __init__(self):
        self.config = ChromaKeyConfig()
        self._cap: Optional[cv2.VideoCapture] = None
        self.last_raw_frame: Optional[np.ndarray] = None
        self.last_keyed_png: Optional[bytes] = None

    def open_device(self, device_index: int = 0) -> bool:
        self.close_device()
        cap = cv2.VideoCapture(device_index, cv2.CAP_DSHOW)
        if not cap.isOpened():
            return False
        self._cap = cap
        return True

    def close_device(self) -> None:
        if self._cap is not None:
            self._cap.release()
            self._cap = None

    def read_latest_frame(self) -> Optional[np.ndarray]:
        if self._cap is not None and self._cap.isOpened():
            ok, frame = self._cap.read()
            if ok and frame is not None:
                self.last_raw_frame = frame
                return frame
        return self.last_raw_frame

    @staticmethod
    def chroma_key_rgba(frame_bgr: np.ndarray, cfg: ChromaKeyConfig) -> np.ndarray:
        """Key out green/blue screen in HSV and apply spill suppression. Returns BGRA uint8."""
        if not cfg.enabled:
            bgra = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2BGRA)
            bgra[:, :, 3] = int(round(255 * cfg.overlay_opacity))
            return bgra

        hsv = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2HSV)
        h = hsv[:, :, 0].astype(np.int16)
        s = hsv[:, :, 1]
        v = hsv[:, :, 2]

        hue_c = 60 if cfg.key_color == "green" else (110 if cfg.key_color == "blue" else cfg.hue_center)
        dh = np.minimum(np.abs(h - hue_c), 180 - np.abs(h - hue_c))
        key_mask = (dh <= cfg.hue_range) & (s >= cfg.sat_min) & (v >= cfg.val_min)

        alpha = np.where(key_mask, 0, 255).astype(np.uint8)
        if cfg.feather_px >= 3:
            k = cfg.feather_px | 1
            alpha = cv2.GaussianBlur(alpha, (k, k), 0)

        out_bgr = frame_bgr.copy()
        if cfg.spill_suppress > 0.0:
            b = out_bgr[:, :, 0].astype(np.float32)
            g = out_bgr[:, :, 1].astype(np.float32)
            r = out_bgr[:, :, 2].astype(np.float32)
            sp = cfg.spill_suppress
            if cfg.key_color == "green":
                avg_rb = 0.5 * (r + b)
                g = np.minimum(g, (1.0 - sp) * g + sp * avg_rb)
                out_bgr[:, :, 1] = np.clip(g, 0, 255).astype(np.uint8)
            else:
                avg_rg = 0.5 * (r + g)
                b = np.minimum(b, (1.0 - sp) * b + sp * avg_rg)
                out_bgr[:, :, 0] = np.clip(b, 0, 255).astype(np.uint8)

        if cfg.overlay_opacity < 0.999:
            alpha = np.clip(alpha.astype(np.float32) * cfg.overlay_opacity, 0, 255).astype(np.uint8)

        bgra = cv2.cvtColor(out_bgr, cv2.COLOR_BGR2BGRA)
        bgra[:, :, 3] = alpha
        return bgra

    @staticmethod
    def composite_over_background(
        fg_bgr: np.ndarray, bg_bgr: np.ndarray, cfg: ChromaKeyConfig
    ) -> np.ndarray:
        """Composite foreground over background BGR image using ChromaKeyConfig."""
        h, w = fg_bgr.shape[:2]
        if bg_bgr.shape[:2] != (h, w):
            bg_bgr = cv2.resize(bg_bgr, (w, h), interpolation=cv2.INTER_LINEAR)

        bgra = LiveCompositor.chroma_key_rgba(fg_bgr, cfg)
        alpha = (bgra[:, :, 3:4].astype(np.float32)) / 255.0
        fg_f = bgra[:, :, :3].astype(np.float32)
        bg_f = bg_bgr.astype(np.float32)
        comp = alpha * fg_f + (1.0 - alpha) * bg_f
        return np.clip(comp, 0, 255).astype(np.uint8)

    def get_keyed_png_bytes(self) -> Optional[bytes]:
        frame = self.read_latest_frame()
        if frame is None:
            return self.last_keyed_png
        bgra = self.chroma_key_rgba(frame, self.config)
        ok, buf = cv2.imencode(".png", bgra)
        if ok:
            self.last_keyed_png = buf.tobytes()
            return self.last_keyed_png
        return None
