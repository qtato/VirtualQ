"""Mirrorless Camera Auto-Detector, Tailored Step-by-Step Guide Generator,
and Universal Camera REC Trigger Engine (HDMI Red-Dot Tally, Canon CCAPI,
Panasonic Lumix Wi-Fi, Blackmagic REST, and 1-Tap Master Sync).
"""

from __future__ import annotations

import json
import threading
import time
import urllib.request
from typing import Any, Callable, Optional

import cv2
import numpy as np
from pydantic import BaseModel, Field

from openvp.lens.detector import scan_windows_usb_cameras


class CameraRecTriggerConfig(BaseModel):
    enabled: bool = False
    mode: str = "hdmi_tally"  # hdmi_tally | canon_ccapi | lumix_wifi | blackmagic_rest | manual_sync
    camera_ip: str = ""
    roi_x: float = Field(default=0.02, ge=0.0, le=0.95)
    roi_y: float = Field(default=0.02, ge=0.0, le=0.95)
    roi_w: float = Field(default=0.14, ge=0.02, le=0.5)
    roi_h: float = Field(default=0.12, ge=0.02, le=0.5)
    red_threshold: float = Field(default=0.04, ge=0.005, le=0.5)
    debounce_on: int = Field(default=3, ge=1, le=15)
    debounce_off: int = Field(default=5, ge=1, le=30)
    auto_record_video: bool = False
    take_prefix: str = "CamTake"


def build_camera_setup_guide(detected: dict[str, Any]) -> list[dict[str, Any]]:
    """Return tailored step-by-step instructions for all 5 camera-to-Blender REC sync options."""
    brand = detected.get("primary_brand", "Mirrorless Camera")
    has_hdmi = bool(detected.get("capture_devices"))
    hdmi_note = (
        f"Detected HDMI/Capture Device ({len(detected['capture_devices'])} found)."
        if has_hdmi
        else "No HDMI capture device open yet — plug in your HDMI capture card and click Open Camera."
    )

    return [
        {
            "id": "hdmi_tally",
            "title": "1. HDMI Red-Dot Tally Watcher (Universal — Works on Any Camera)",
            "badge": "Recommended" if has_hdmi else "Needs HDMI Card",
            "summary": f"{hdmi_note} Watches the camera's red ● REC indicator on HDMI; SD card stays 100% clean.",
            "steps": [
                f"On your {brand}, set HDMI Info Display = ON (only HDMI shows the red dot; internal SD/CFexpress recording stays clean).",
                "Plug the camera HDMI out into your PC's HDMI capture card (e.g. Cam Link / USB3 Capture).",
                "In VirtualQ (1. Setup & Phone -> Camera Auto-Detect & REC Sync), select 'HDMI Red-Dot Tally', click 'Open Capture Feed', and click directly on the red ● REC dot in the preview.",
                "Click 'ARM Auto-REC Watcher: ON'.",
                "In Blender 5.x (N-Panel -> VirtualQ), enable 'Auto-Play & Record on REC' and click 'Start VirtualQ Listener'.",
                "Press REC on your camera: VirtualQ + Blender automatically start playing the timeline and keyframing the 3D camera!",
            ],
        },
        {
            "id": "canon_ccapi",
            "title": "2. Canon CCAPI (Wi-Fi / USB-C — Clean HDMI)",
            "badge": "Best for Canon" if brand == "Canon" else "Canon EOS R",
            "summary": "Polls Canon Camera Control API over Wi-Fi so HDMI stays 100% clean.",
            "steps": [
                "On your Canon camera, enable Wi-Fi / Camera Control API (CCAPI) and connect to the same Wi-Fi as this PC.",
                "Note the camera IP shown on the Canon screen (e.g. 192.168.100.55).",
                "In VirtualQ, select 'Canon CCAPI', enter the Camera IP, and click 'ARM Auto-REC Watcher: ON'.",
                "In Blender 5.x (N-Panel -> VirtualQ), enable 'Auto-Play & Record on REC' and click 'Start VirtualQ Listener'.",
                "Press REC on your Canon (or tap ● REC in VirtualQ / iPhone) to start both camera + Blender together!",
            ],
        },
        {
            "id": "lumix_wifi",
            "title": "3. Panasonic Lumix Wi-Fi HTTP (Clean HDMI)",
            "badge": "Best for Lumix" if brand == "Panasonic" else "Lumix S / GH",
            "summary": "Polls Lumix Wi-Fi state so HDMI stays 100% clean.",
            "steps": [
                "Connect your Lumix camera to the same Wi-Fi network as this PC (LUMIX Sync / Wi-Fi Direct).",
                "In VirtualQ, select 'Panasonic Lumix Wi-Fi', enter the camera IP, and click 'ARM Auto-REC Watcher: ON'.",
                "In Blender 5.x (N-Panel -> VirtualQ), enable 'Auto-Play & Record on REC' and click 'Start VirtualQ Listener'.",
                "Press REC on your Lumix to auto-start VirtualQ + Blender timeline playback & keyframing.",
            ],
        },
        {
            "id": "blackmagic_rest",
            "title": "4. Blackmagic Camera REST API (Wi-Fi / Ethernet — Clean HDMI)",
            "badge": "Best for Blackmagic" if brand == "Blackmagic Design" else "BMPCC / Pyxis",
            "summary": "Polls Blackmagic REST transport endpoint over Wi-Fi or Ethernet.",
            "steps": [
                "Connect your Blackmagic camera to the same LAN/Wi-Fi as this PC and note its IP.",
                "In VirtualQ, select 'Blackmagic REST', enter the Camera IP, and click 'ARM Auto-REC Watcher: ON'.",
                "In Blender 5.x (N-Panel -> VirtualQ), enable 'Auto-Play & Record on REC' and click 'Start VirtualQ Listener'.",
                "Press REC on the camera (or in VirtualQ) to sync Blender playback & keyframing.",
            ],
        },
        {
            "id": "manual_sync",
            "title": "5. 1-Tap Master REC Sync (Zero Camera Cable — SD Card Only)",
            "badge": "Always Works",
            "summary": "Tap ● REC on iPhone HUD, PC, or Blender to start VirtualQ + Blender + visual SLATE.",
            "steps": [
                "In Blender 5.x (N-Panel -> VirtualQ), enable 'Auto-Play & Record on REC' and click 'Start VirtualQ Listener'.",
                "Press REC on your mirrorless camera, then tap ● REC on your iPhone VirtualQ HUD (or 'REC / Stop (Sync PC)' in Blender).",
                "Tap SLATE on your iPhone in front of the lens for a 1-frame sync flash if needed in post.",
            ],
        },
    ]


def detect_connected_cameras(camera_mgr: Any) -> dict[str, Any]:
    """Scan USB PnP devices + OpenCV capture devices and recommend the best REC trigger."""
    usb_devs = scan_windows_usb_cameras()
    cap_devs = camera_mgr.scan_devices() if camera_mgr else []

    primary_brand = "Mirrorless Camera"
    matched_camera_id = None
    for d in usb_devs:
        v = d.get("vendor", "")
        if v in ("Sony", "Canon", "Panasonic", "Fujifilm", "Nikon", "Blackmagic Design"):
            primary_brand = v
            break

    brand_to_profile = {
        "Sony": "sony_a7iv",
        "Canon": "canon_r5",
        "Panasonic": "panasonic_s5ii",
        "Blackmagic Design": "bmpcc_6k_pro",
    }
    matched_camera_id = brand_to_profile.get(primary_brand)

    if primary_brand == "Canon":
        recommended_mode = "canon_ccapi"
    elif primary_brand == "Panasonic":
        recommended_mode = "lumix_wifi"
    elif primary_brand == "Blackmagic Design":
        recommended_mode = "blackmagic_rest"
    elif cap_devs:
        recommended_mode = "hdmi_tally"
    else:
        recommended_mode = "manual_sync"

    detected = {
        "primary_brand": primary_brand,
        "usb_devices": usb_devs,
        "capture_devices": cap_devs,
        "matched_camera_id": matched_camera_id,
        "recommended_mode": recommended_mode,
    }
    detected["guides"] = build_camera_setup_guide(detected)
    return detected


def analyze_hdmi_tally_frame(
    frame_bgr: np.ndarray, cfg: CameraRecTriggerConfig
) -> tuple[bool, float, bytes]:
    """Inspect ROI of an HDMI frame for a bright-red REC tally dot and return annotated JPEG."""
    h, w = frame_bgr.shape[:2]
    x0 = max(0, min(w - 2, int(round(cfg.roi_x * w))))
    y0 = max(0, min(h - 2, int(round(cfg.roi_y * h))))
    x1 = max(x0 + 2, min(w, int(round((cfg.roi_x + cfg.roi_w) * w))))
    y1 = max(y0 + 2, min(h, int(round((cfg.roi_y + cfg.roi_h) * h))))

    roi = frame_bgr[y0:y1, x0:x1]
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    mask1 = cv2.inRange(hsv, np.array([0, 120, 120]), np.array([12, 255, 255]))
    mask2 = cv2.inRange(hsv, np.array([168, 120, 120]), np.array([180, 255, 255]))
    red_mask = cv2.bitwise_or(mask1, mask2)
    red_ratio = float(np.count_nonzero(red_mask)) / float(max(1, red_mask.size))
    is_red = red_ratio >= cfg.red_threshold

    vis = frame_bgr.copy()
    if vis.shape[1] > 960:
        scale = 960.0 / float(vis.shape[1])
        vis = cv2.resize(vis, (960, int(round(vis.shape[0] * scale))), interpolation=cv2.INTER_AREA)
        sx0, sy0 = int(round(x0 * scale)), int(round(y0 * scale))
        sx1, sy1 = int(round(x1 * scale)), int(round(y1 * scale))
    else:
        sx0, sy0, sx1, sy1 = x0, y0, x1, y1

    color = (0, 0, 255) if is_red else (0, 255, 128)
    cv2.rectangle(vis, (sx0, sy0), (sx1, sy1), color, 3)
    cv2.putText(
        vis,
        f"REC_RED: {red_ratio * 100:.1f}%",
        (sx0, max(22, sy0 - 8)),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.6,
        color,
        2,
    )
    ok, buf = cv2.imencode(".jpg", vis, [cv2.IMWRITE_JPEG_QUALITY, 75])
    return is_red, round(red_ratio, 4), (buf.tobytes() if ok else b"")


class CameraRecTriggerManager:
    """Watches HDMI tally or camera Wi-Fi/REST APIs and fires on_rec_change(active, reason)."""

    def __init__(
        self,
        camera_mgr: Any,
        on_rec_change: Callable[[bool, str], None],
    ):
        self.camera_mgr = camera_mgr
        self.on_rec_change = on_rec_change
        self.config = CameraRecTriggerConfig()
        self.camera_recording: bool = False
        self.red_ratio: float = 0.0
        self.last_event: str = "Idle"
        self.last_error: str = ""
        self.last_preview_jpeg: bytes = b""
        self._on_streak = 0
        self._off_streak = 0
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def update_config(self, cfg: CameraRecTriggerConfig) -> None:
        self.config = cfg
        self._on_streak = 0
        self._off_streak = 0
        self.last_error = ""
        if cfg.enabled:
            self.start()
        else:
            self.stop()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        self.camera_recording = False
        self._on_streak = 0
        self._off_streak = 0

    def process_tally_sample(self, is_active: bool, reason: str) -> None:
        if is_active:
            self._on_streak += 1
            self._off_streak = 0
            if not self.camera_recording and self._on_streak >= self.config.debounce_on:
                self.camera_recording = True
                self.last_event = f"REC ON ({reason})"
                self.on_rec_change(True, reason)
        else:
            self._off_streak += 1
            self._on_streak = 0
            if self.camera_recording and self._off_streak >= self.config.debounce_off:
                self.camera_recording = False
                self.last_event = f"REC OFF ({reason})"
                self.on_rec_change(False, reason)

    def _poll_network_camera(self) -> Optional[bool]:
        ip = self.config.camera_ip.strip()
        if not ip:
            return None
        mode = self.config.mode
        try:
            if mode == "canon_ccapi":
                url = f"http://{ip}:8080/ccapi/ver100/event/polling?continue=off"
                with urllib.request.urlopen(url, timeout=1.5) as r:
                    data = json.loads(r.read().decode("utf-8"))
                rec = data.get("recstatus", {}).get("status", "")
                return str(rec).lower() in ("recording", "on", "true")
            elif mode == "lumix_wifi":
                url = f"http://{ip}/cam.cgi?mode=getstate"
                with urllib.request.urlopen(url, timeout=1.5) as r:
                    txt = r.read().decode("utf-8", errors="ignore")
                return "<rec>on</rec>" in txt.lower()
            elif mode == "blackmagic_rest":
                url = f"http://{ip}/control/api/v1/transports/0/record"
                with urllib.request.urlopen(url, timeout=1.5) as r:
                    data = json.loads(r.read().decode("utf-8"))
                return bool(data.get("recording", False))
        except Exception as exc:
            self.last_error = str(exc)
        return None

    def trigger_remote_camera_rec(self, start: bool) -> bool:
        ip = self.config.camera_ip.strip()
        if not ip:
            return False
        mode = self.config.mode
        try:
            if mode == "canon_ccapi":
                req = urllib.request.Request(
                    f"http://{ip}:8080/ccapi/ver100/shooting/control/recbutton",
                    data=json.dumps({"action": "start" if start else "stop"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                urllib.request.urlopen(req, timeout=1.5).close()
                return True
            elif mode == "lumix_wifi":
                cmd = "video_recstart" if start else "video_recstop"
                urllib.request.urlopen(f"http://{ip}/cam.cgi?mode=camcmd&value={cmd}", timeout=1.5).close()
                return True
            elif mode == "blackmagic_rest":
                req = urllib.request.Request(
                    f"http://{ip}/control/api/v1/transports/0/record",
                    data=json.dumps({"recording": bool(start)}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="PUT",
                )
                urllib.request.urlopen(req, timeout=1.5).close()
                return True
        except Exception as exc:
            self.last_error = str(exc)
        return False

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            mode = self.config.mode
            if mode == "hdmi_tally":
                frame = self.camera_mgr.get_latest_frame() if self.camera_mgr else None
                if frame is not None:
                    is_red, ratio, jpg = analyze_hdmi_tally_frame(frame, self.config)
                    self.red_ratio = ratio
                    self.last_preview_jpeg = jpg
                    self.process_tally_sample(is_red, "hdmi_tally")
                time.sleep(0.08)
            elif mode in ("canon_ccapi", "lumix_wifi", "blackmagic_rest"):
                state = self._poll_network_camera()
                if state is not None:
                    self.last_error = ""
                    self.process_tally_sample(state, mode)
                time.sleep(0.2)
            else:
                time.sleep(0.25)

    def get_status(self) -> dict[str, Any]:
        return {
            "enabled": self.config.enabled,
            "mode": self.config.mode,
            "camera_recording": self.camera_recording,
            "red_ratio": self.red_ratio,
            "last_event": self.last_event,
            "last_error": self.last_error,
            "config": self.config.model_dump(),
        }
