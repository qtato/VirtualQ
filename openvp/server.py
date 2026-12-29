"""FastAPI Studio Server for VirtualQ."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

import cv2
import numpy as np
from PIL import Image, ImageDraw
import segno
from fastapi import FastAPI, File, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from openvp.camera_manager import CameraManager
from openvp.camera_trigger import (
    CameraRecTriggerConfig,
    CameraRecTriggerManager,
    analyze_hdmi_tally_frame,
    detect_connected_cameras,
)
from openvp.compositor import LiveCompositor
from openvp.lens.calibration import (
    CameraCalibratorSession,
    generate_apriltag_sheet_png,
    generate_charuco_board_png,
)
from openvp.lens.database import ProfileDatabase
from openvp.lens.detector import (
    match_lens_by_focal_length,
    parse_exif_bytes,
    scan_windows_usb_cameras,
)
from openvp.lens.viewport_match import (
    PHONE_PRESETS,
    auto_select_phone_spec,
    compute_viewport_match,
    solve_dual_camera_rig_offset,
)
from openvp.models import (
    CameraBodyProfile,
    ChromaKeyConfig,
    LensProfile,
    OutputConfig,
    PhoneCameraSpec,
    Pose6DoF,
    RigOffset,
    SyncFilterConfig,
)
from openvp import __version__
from openvp.paths import get_app_dir, get_data_dir, get_recordings_dir, get_static_dir, is_frozen
from openvp.recorder import TakeRecorder
from openvp.tls import build_ios_mobileconfig, ensure_self_signed_cert, get_root_ca_path
from openvp.tracking.hub import TrackingHub
from openvp.tracking.optical_tracker import OpticalAprilTagTracker
from openvp.updater import GitHubUpdater

DATA_DIR = get_data_dir()
STATIC_DIR = get_static_dir()

db = ProfileDatabase(DATA_DIR / "profiles.json")
default_cam = next(iter(db.cameras.values()))
default_lens = next(iter(db.lenses.values()))
hub = TrackingHub(camera=default_cam, lens=default_lens)
calibrator = CameraCalibratorSession()
optical_tracker = OpticalAprilTagTracker()
camera_mgr = CameraManager()
compositor = LiveCompositor()
recorder = TakeRecorder(get_recordings_dir())
phone_spec = PhoneCameraSpec()
auto_match_phone = True
updater = GitHubUpdater()


def _sync_auto_phone_spec() -> None:
    global phone_spec
    if auto_match_phone:
        _, phone_spec = auto_select_phone_spec(hub.camera, hub.lens)


def _on_hub_step(pose: Pose6DoF, lens: LensProfile) -> None:
    if recorder.recording:
        frame = camera_mgr.get_latest_frame()
        if frame is None:
            frame = compositor.last_raw_frame
        recorder.record_sample(pose, lens, frame)
        hub.recorded_frame_idx = len(recorder.frames)


def _start_recording_synced(
    name: str = "", fps: float = 30.0, record_video: bool = False, source: str = "manual"
):
    meta = recorder.start_take(
        name or rec_trigger.config.take_prefix,
        hub.camera,
        hub.lens,
        fps=fps,
        record_video=record_video,
    )
    hub.is_recording = True
    hub.active_take_name = meta.take_id
    hub.recorded_frame_idx = 0
    if source == "manual" and rec_trigger.config.mode in ("canon_ccapi", "lumix_wifi", "blackmagic_rest"):
        rec_trigger.trigger_remote_camera_rec(True)
    return meta


def _stop_recording_synced(source: str = "manual"):
    meta = recorder.stop_take()
    hub.is_recording = False
    hub.active_take_name = ""
    hub.recorded_frame_idx = len(recorder.frames)
    if source == "manual" and rec_trigger.config.mode in ("canon_ccapi", "lumix_wifi", "blackmagic_rest"):
        rec_trigger.trigger_remote_camera_rec(False)
    return meta


def _on_camera_rec_change(active: bool, reason: str) -> None:
    if active and not recorder.recording:
        _start_recording_synced(
            name=rec_trigger.config.take_prefix,
            fps=float(hub.output_config.target_hz),
            record_video=rec_trigger.config.auto_record_video,
            source=reason,
        )
    elif not active and recorder.recording:
        _stop_recording_synced(source=reason)
    hub.trigger_status = rec_trigger.get_status()


rec_trigger = CameraRecTriggerManager(camera_mgr, on_rec_change=_on_camera_rec_change)


hub.on_step_callback = _on_hub_step

_capture_device: Optional[cv2.VideoCapture] = None
_optical_task: Optional[asyncio.Task] = None


def get_lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def get_all_lan_ips() -> list[dict[str, str]]:
    """Enumerate all non-loopback IPv4 addresses on this PC for multi-NIC QR selection."""
    ips: list[dict[str, str]] = []
    seen: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in seen and not ip.startswith("127.") and not ip.startswith("169.254."):
                seen.add(ip)
                label = "LAN" if ip.startswith("192.168.") or ip.startswith("10.") else "VPN/Other"
                ips.append({"label": label, "ip": ip})
    except Exception:
        pass
    primary = get_lan_ip()
    if primary not in seen and not primary.startswith("127."):
        ips.insert(0, {"label": "Primary", "ip": primary})
    ips.sort(key=lambda x: (0 if x["ip"] == primary else 1, 0 if x["ip"].startswith("192.168.") else 1, x["ip"]))
    return ips or [{"label": "Localhost", "ip": "127.0.0.1"}]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await hub.start()
    yield
    global _capture_device, _optical_task
    if _optical_task:
        _optical_task.cancel()
    if _capture_device is not None:
        _capture_device.release()
    rec_trigger.stop()
    await hub.stop()


app = FastAPI(title="VirtualQ", version=__version__, lifespan=lifespan)
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", response_class=HTMLResponse)
async def index_page():
    return (STATIC_DIR / "index.html").read_text(encoding="utf-8")


@app.get("/companion", response_class=HTMLResponse)
async def companion_page():
    hub.last_companion_seen_s = time.monotonic()
    return (STATIC_DIR / "companion.html").read_text(encoding="utf-8")


@app.get("/favicon.ico")
def favicon():
    return Response(status_code=204)


@app.post("/api/companion/ping")
def companion_ping() -> dict[str, Any]:
    hub.last_companion_seen_s = time.monotonic()
    return {"ok": True}


@app.post("/api/system/fix-firewall")
def fix_firewall() -> dict[str, Any]:
    bat = get_app_dir() / "Configure_Windows_Firewall.bat"
    if not bat.exists():
        raise HTTPException(status_code=404, detail="Configure_Windows_Firewall.bat not found")
    subprocess.Popen(["cmd", "/c", str(bat)])
    return {"status": "launched"}


@app.get("/docs-guide", response_class=HTMLResponse)
async def docs_guide_page():
    return (STATIC_DIR / "guide.html").read_text(encoding="utf-8")


@app.get("/api/health")
async def health_check() -> dict[str, Any]:
    port = int(os.environ.get("OPENVP_PORT", "8865"))
    return {"app": "VirtualQ", "status": "ok", "version": __version__, "port": port}


class UpdateConfigReq(BaseModel):
    github_repo: Optional[str] = None
    github_token: Optional[str] = None
    auto_check_on_startup: Optional[bool] = None


class UpdateInstallReq(BaseModel):
    download_url: str
    asset_name: str = ""


@app.get("/api/update/config")
async def get_update_config() -> dict[str, Any]:
    return updater.public_config()


@app.post("/api/update/config")
async def set_update_config(req: UpdateConfigReq) -> dict[str, Any]:
    updater.save_config(req.github_repo, req.github_token, req.auto_check_on_startup)
    return updater.public_config()


@app.get("/api/update/check")
def check_updates() -> dict[str, Any]:
    return updater.check_for_updates()


@app.post("/api/update/install")
async def install_update(req: UpdateInstallReq) -> dict[str, Any]:
    try:
        return updater.start_download_and_apply(req.download_url, req.asset_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/update/status")
async def get_update_status() -> dict[str, Any]:
    return updater.status


@app.get("/api/diagnostics")
async def get_diagnostics() -> dict[str, Any]:
    port = int(os.environ.get("OPENVP_PORT", "8865"))
    return {
        "lan_ip": get_lan_ip(),
        "port": port,
        "frozen": is_frozen(),
        "app_dir": str(get_app_dir()),
        "opencv_version": cv2.__version__,
        "ports": {
            "freed_in": 40001,
            "opentrackio_in": 55550,
            "fiz_in": 55552,
            "opentrackio_out": hub.output_config.opentrackio_port,
            "freed_out": hub.output_config.freed_port,
            "blender_out": hub.output_config.blender_port,
        },
        "recording": recorder.recording,
        "active_source": hub.active_source,
        "out_hz": hub.out_hz,
    }


@app.get("/api/qr/companion.png")
def qr_companion(ip: Optional[str] = None, https: int = 0) -> Response:
    port = int(os.environ.get("OPENVP_HTTPS_PORT", "8866")) if https else int(os.environ.get("OPENVP_PORT", "8865"))
    scheme = "https" if https else "http"
    chosen_ip = ip if (ip and re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", ip)) else get_lan_ip()
    url = f"{scheme}://{chosen_ip}:{port}/companion"
    qr = segno.make(url)
    buf = io.BytesIO()
    qr.save(buf, kind="png", scale=8, border=2)
    return Response(content=buf.getvalue(), media_type="image/png")


@app.get("/manifest.json")
def pwa_manifest():
    return JSONResponse(
        {
            "name": "VirtualQ",
            "short_name": "VirtualQ",
            "start_url": "/companion",
            "display": "standalone",
            "background_color": "#090b10",
            "theme_color": "#090b10",
            "icons": [{"src": "/apple-touch-icon.png", "sizes": "180x180", "type": "image/png"}],
        }
    )


@app.get("/apple-touch-icon.png")
def apple_touch_icon() -> Response:
    img = Image.new("RGBA", (180, 180), (15, 23, 42, 255))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([10, 10, 170, 170], radius=34, fill=(20, 24, 33, 255), outline=(59, 130, 246, 255), width=6)
    draw.polygon([(48, 125), (90, 48), (132, 125)], outline=(16, 185, 129, 255), width=8)
    draw.ellipse([76, 88, 104, 116], fill=(59, 130, 246, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return Response(content=buf.getvalue(), media_type="image/png")


@app.post("/api/tracking/pose")
def ingest_http_pose(pose: Pose6DoF) -> dict[str, Any]:
    hub.active_source = pose.source or "iphone_pwa"
    hub.simulator_enabled = False
    hub.last_companion_seen_s = time.monotonic()
    if pose.timestamp_s <= 0:
        pose.timestamp_s = time.monotonic()
    hub.ingest_pose(pose)
    return {"ok": True}


@app.get("/api/certs/root-ca.crt")
def download_root_ca() -> Response:
    cert_dir = get_data_dir() / "certs"
    ca_path = get_root_ca_path(cert_dir)
    if not ca_path.exists():
        ensure_self_signed_cert(cert_dir, [x["ip"] for x in get_all_lan_ips()])
    return Response(
        content=ca_path.read_bytes(),
        media_type="application/x-x509-ca-cert",
        headers={"Content-Disposition": 'attachment; filename="VirtualQ-Root-CA.crt"'},
    )


@app.get("/api/certs/virtualq.mobileconfig")
def download_ios_mobileconfig() -> Response:
    cert_dir = get_data_dir() / "certs"
    ca_path = get_root_ca_path(cert_dir)
    if not ca_path.exists():
        ensure_self_signed_cert(cert_dir, [x["ip"] for x in get_all_lan_ips()])
    return Response(
        content=build_ios_mobileconfig(cert_dir),
        media_type="application/x-apple-aspen-config",
        headers={"Content-Disposition": 'attachment; filename="VirtualQ-Trust.mobileconfig"'},
    )


class CaptureStartReq(BaseModel):
    device_index: int = 0


@app.get("/api/camera/devices")
def api_camera_devices() -> dict[str, Any]:
    return {"devices": camera_mgr.scan_devices()}


@app.post("/api/camera/open")
def api_camera_open(req: CaptureStartReq) -> dict[str, Any]:
    if not camera_mgr.open(req.device_index):
        raise HTTPException(status_code=400, detail=f"Cannot open video device {req.device_index}")
    return {"status": "opened", "device_index": req.device_index}


@app.post("/api/camera/close")
def api_camera_close() -> dict[str, str]:
    camera_mgr.close()
    return {"status": "closed"}


@app.get("/api/camera/status")
def api_camera_status() -> dict[str, Any]:
    return {"open": camera_mgr.is_open, "device_index": camera_mgr.device_index}


@app.get("/api/camera/live.mjpeg")
async def api_camera_live_mjpeg() -> StreamingResponse:
    async def gen():
        while True:
            frame = camera_mgr.get_latest_frame()
            if frame is not None:
                ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 75])
                if ok:
                    yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + buf.tobytes() + b"\r\n"
            await asyncio.sleep(0.05)

    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame")


@app.get("/api/calibration/preview.mjpeg")
async def api_calibration_preview_mjpeg() -> StreamingResponse:
    async def gen():
        while True:
            frame = camera_mgr.get_latest_frame()
            if frame is not None:
                await asyncio.to_thread(calibrator.add_frame, frame, False, True)
            jpg = calibrator.last_preview_jpeg
            if jpg is not None:
                yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpg + b"\r\n"
            await asyncio.sleep(0.08)

    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame")


@app.delete("/api/takes/{take_id}")
async def delete_take(take_id: str) -> dict[str, str]:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", take_id):
        raise HTTPException(status_code=400, detail="Invalid take_id")
    target = recorder.recordings_dir / take_id
    if not target.exists():
        raise HTTPException(status_code=404, detail="Take not found")
    shutil.rmtree(target)
    return {"status": "deleted", "take_id": take_id}


class OpenFolderReq(BaseModel):
    target: str = "recordings"


@app.post("/api/system/open-folder")
async def open_folder(req: OpenFolderReq) -> dict[str, str]:
    mapping = {
        "recordings": recorder.recordings_dir,
        "data": DATA_DIR,
        "app": get_app_dir(),
    }
    target_dir = mapping.get(req.target, recorder.recordings_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    if hasattr(os, "startfile"):
        os.startfile(str(target_dir))
    return {"opened": str(target_dir)}


_optical_stop_event = threading.Event()
_optical_thread: Optional[threading.Thread] = None


def _optical_worker(device_index: int) -> None:
    if not camera_mgr.is_open or camera_mgr.device_index != device_index:
        if not camera_mgr.open(device_index):
            return
    while not _optical_stop_event.is_set():
        frame = camera_mgr.get_latest_frame()
        if frame is not None:
            pose = optical_tracker.process_frame(frame)
            if pose is not None:
                hub.active_source = "optical_apriltag"
                hub.simulator_enabled = False
                hub.ingest_pose(pose)
        time.sleep(0.015)


@app.post("/api/optical/start")
async def start_optical(req: CaptureStartReq) -> dict[str, Any]:
    global _optical_thread
    _optical_stop_event.clear()
    if _optical_thread is None or not _optical_thread.is_alive():
        _optical_thread = threading.Thread(target=_optical_worker, args=(req.device_index,), daemon=True)
        _optical_thread.start()
    return {"status": "started", "device_index": req.device_index}


@app.post("/api/optical/stop")
async def stop_optical() -> dict[str, str]:
    _optical_stop_event.set()
    return {"status": "stopped"}


@app.get("/api/state")
async def get_state() -> dict[str, Any]:
    snap = hub.get_telemetry_snapshot()
    snap["version"] = __version__
    snap["lan_ip"] = get_lan_ip()
    snap["lan_ips"] = get_all_lan_ips()
    snap["port"] = int(os.environ.get("OPENVP_PORT", "8865"))
    snap["https_port"] = int(os.environ.get("OPENVP_HTTPS_PORT", "8866"))
    snap["camera_open"] = camera_mgr.is_open
    snap["camera_index"] = camera_mgr.device_index
    snap["rx_hz"] = hub.in_hz
    snap["calibrator_frames"] = len(calibrator.obj_points_list)
    snap["calibrator_auto_capture"] = calibrator.auto_capture
    snap["calibrator_last_corners"] = calibrator.last_corners
    snap["optical_running"] = bool(_optical_thread and _optical_thread.is_alive() and not _optical_stop_event.is_set())
    snap["recording"] = recorder.recording
    snap["recorded_frames"] = len(recorder.frames)
    snap["active_take_id"] = recorder.current_take.take_id if recorder.current_take else None
    snap["camera_trigger"] = rec_trigger.get_status()
    _sync_auto_phone_spec()
    snap["auto_match_phone"] = auto_match_phone
    snap["phone_spec"] = phone_spec.model_dump()
    snap["viewport_match"] = compute_viewport_match(hub.camera, hub.lens, phone_spec).model_dump()
    return snap


class SimulatorToggle(BaseModel):
    enabled: bool


@app.post("/api/simulator")
async def toggle_simulator(body: SimulatorToggle) -> dict[str, Any]:
    hub.simulator_enabled = body.enabled
    if body.enabled:
        hub.active_source = "simulator"
    return {"simulator_enabled": hub.simulator_enabled, "active_source": hub.active_source}


@app.post("/api/zero")
async def zero_stage() -> dict[str, str]:
    hub.set_stage_zero()
    return {"status": "zeroed"}


@app.post("/api/rig-offset")
async def update_rig_offset(offset: RigOffset) -> dict[str, Any]:
    hub.rig_offset = offset
    return {"rig_offset": hub.rig_offset.model_dump()}


@app.post("/api/sync-config")
async def update_sync_config(cfg: SyncFilterConfig) -> dict[str, Any]:
    hub.sync_config = cfg
    return {"sync_config": hub.sync_config.model_dump()}


@app.post("/api/output-config")
async def update_output_config(cfg: OutputConfig) -> dict[str, Any]:
    hub.output_config = cfg
    return {"output_config": hub.output_config.model_dump()}


@app.get("/api/cameras")
async def list_cameras() -> list[dict[str, Any]]:
    return [c.model_dump() for c in db.cameras.values()]


class IdSelect(BaseModel):
    id: str


@app.post("/api/cameras/select")
async def select_camera(body: IdSelect) -> dict[str, Any]:
    if body.id not in db.cameras:
        raise HTTPException(status_code=404, detail="Camera profile not found")
    hub.camera = db.cameras[body.id]
    _sync_auto_phone_spec()
    return {"camera": hub.camera.model_dump()}


@app.get("/api/cameras/scan-usb")
def scan_usb() -> dict[str, Any]:
    return {"devices": scan_windows_usb_cameras()}


@app.get("/api/lenses")
async def list_lenses() -> list[dict[str, Any]]:
    return [l.model_dump() for l in db.lenses.values()]


@app.post("/api/lenses")
async def upsert_lens(lens: LensProfile) -> dict[str, Any]:
    db.upsert_lens(lens)
    return {"lens": lens.model_dump()}


@app.post("/api/lenses/select")
async def select_lens(body: IdSelect) -> dict[str, Any]:
    if body.id not in db.lenses:
        raise HTTPException(status_code=404, detail="Lens profile not found")
    hub.lens = db.lenses[body.id]
    _sync_auto_phone_spec()
    return {"lens": hub.lens.model_dump()}


class LiveLensValues(BaseModel):
    focal_mm: Optional[float] = None
    focus_m: Optional[float] = None
    fstop: Optional[float] = None


@app.post("/api/lenses/live-values")
async def update_live_lens_values(vals: LiveLensValues) -> dict[str, Any]:
    if vals.focal_mm is not None:
        hub.lens.current_focal_mm = vals.focal_mm
        hub.lens.distortion = db.interpolate_distortion(hub.lens, vals.focal_mm)
    if vals.focus_m is not None:
        hub.lens.current_focus_m = vals.focus_m
    if vals.fstop is not None:
        hub.lens.current_fstop = vals.fstop
    _sync_auto_phone_spec()
    return {"lens": hub.lens.model_dump()}


@app.post("/api/lenses/detect-exif")
async def detect_lens_from_exif(file: UploadFile = File(...)) -> dict[str, Any]:
    raw = await file.read()
    info = parse_exif_bytes(raw)
    matched_lens = None
    if info.get("focal_length_mm"):
        matched_lens = match_lens_by_focal_length(
            float(info["focal_length_mm"]), list(db.lenses.values())
        )
        if matched_lens:
            hub.lens = matched_lens
            hub.lens.current_focal_mm = float(info["focal_length_mm"])
    if info.get("fstop"):
        hub.lens.current_fstop = float(info["fstop"])
    _sync_auto_phone_spec()
    return {
        "exif": info,
        "matched_lens": matched_lens.model_dump() if matched_lens else None,
    }


@app.get("/api/calibration/devices")
def list_capture_devices() -> dict[str, Any]:
    return {"devices": camera_mgr.scan_devices()}


@app.post("/api/calibration/start")
def start_capture(req: CaptureStartReq) -> dict[str, Any]:
    if not camera_mgr.open(req.device_index):
        raise HTTPException(status_code=400, detail=f"Cannot open video device {req.device_index}")
    return {"status": "opened", "device_index": req.device_index}


class AutoCaptureToggle(BaseModel):
    enabled: bool


@app.post("/api/calibration/auto-capture")
def toggle_auto_capture(body: AutoCaptureToggle) -> dict[str, Any]:
    calibrator.auto_capture = body.enabled
    return {"auto_capture": calibrator.auto_capture, "frame_count": len(calibrator.obj_points_list)}


@app.post("/api/calibration/capture")
def capture_calibration_frame() -> dict[str, Any]:
    frame = camera_mgr.get_latest_frame()
    if frame is None and _capture_device is not None and _capture_device.isOpened():
        ok, f = _capture_device.read()
        if ok:
            frame = f
    if frame is None:
        raise HTTPException(status_code=400, detail="No active capture device. Open Camera in Camera & Lens or upload frames.")
    return calibrator.add_frame(frame, capture=True)


@app.post("/api/calibration/upload-frame")
async def upload_calibration_frame(file: UploadFile = File(...)) -> dict[str, Any]:
    raw = await file.read()
    arr = np.frombuffer(raw, dtype=np.uint8)
    frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if frame is None:
        raise HTTPException(status_code=400, detail="Invalid image file")
    return calibrator.add_frame(frame, capture=True)


@app.post("/api/calibration/solve")
def solve_calibration() -> dict[str, Any]:
    try:
        res = calibrator.solve(
            sensor_width_mm=hub.camera.sensor_width_mm,
            sensor_height_mm=hub.camera.sensor_height_mm,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    hub.lens.distortion = res["distortion"]
    hub.lens.calibrated = True
    hub.lens.calibrated_at = res["calibrated_at"]
    db.upsert_lens(hub.lens)
    return {
        "rms_error_px": res["rms_error_px"],
        "focal_length_mm": res["focal_length_mm"],
        "distortion": res["distortion"].model_dump(),
        "calibrated_at": res["calibrated_at"],
    }


@app.post("/api/calibration/reset")
async def reset_calibration() -> dict[str, str]:
    calibrator.reset()
    return {"status": "reset"}


@app.get("/api/targets/charuco.png")
def download_charuco() -> Response:
    png = generate_charuco_board_png()
    return Response(content=png, media_type="image/png")


@app.get("/api/targets/apriltags.png")
def download_apriltags() -> Response:
    png = generate_apriltag_sheet_png()
    return Response(content=png, media_type="image/png")


@app.get("/api/video/stream")
async def video_stream() -> StreamingResponse:
    async def gen():
        while True:
            jpg = calibrator.last_preview_jpeg or optical_tracker.last_annotated_jpeg
            if jpg is not None:
                yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpg + b"\r\n"
            await asyncio.sleep(0.05)

    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame")


@app.websocket("/ws/telemetry")
async def ws_telemetry(ws: WebSocket) -> None:
    await ws.accept()
    hub._ws_clients.add(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        hub._ws_clients.discard(ws)


@app.websocket("/ws/companion")
async def ws_companion(ws: WebSocket) -> None:
    await ws.accept()
    hub.companion_connected_count += 1
    hub.last_companion_seen_s = time.monotonic()
    try:
        while True:
            msg = json.loads(await ws.receive_text())
            hub.last_companion_seen_s = time.monotonic()
            cmd = msg.get("cmd")
            if cmd == "zero":
                hub.set_stage_zero()
                await ws.send_text(json.dumps({"ok": True, "cmd": "zero"}))
            elif cmd == "rec_start":
                meta = _start_recording_synced(
                    msg.get("name", ""), fps=float(hub.output_config.target_hz), source="manual"
                )
                await ws.send_text(json.dumps({"ok": True, "cmd": "rec_start", "take_id": meta.take_id}))
            elif cmd == "rec_stop":
                if recorder.recording:
                    meta = _stop_recording_synced(source="manual")
                    await ws.send_text(json.dumps({"ok": True, "cmd": "rec_stop", "take_id": meta.take_id}))
            elif cmd == "ping":
                await ws.send_text(json.dumps({"ok": True, "cmd": "ping"}))
            elif cmd == "pose":
                p = msg.get("pose", {})
                p_clean = {k: v for k, v in p.items() if k != "source"}
                if not p_clean.get("timestamp_s") or float(p_clean.get("timestamp_s", 0)) <= 0:
                    p_clean["timestamp_s"] = time.monotonic()
                src = p.get("source") or "iphone_companion"
                hub.active_source = src
                hub.simulator_enabled = False
                hub.ingest_pose(Pose6DoF(**p_clean, source=src))
            elif cmd == "vision_frame":
                b64 = msg.get("jpeg_b64", "")
                if "," in b64:
                    b64 = b64.split(",", 1)[1]
                raw = base64.b64decode(b64)
                arr = np.frombuffer(raw, dtype=np.uint8)
                frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
                pose = None
                if frame is not None:
                    fh, fw = frame.shape[:2]
                    fx = phone_spec.focal_length_mm * fw / max(1e-3, phone_spec.sensor_width_mm)
                    cam_K = np.array([[fx, 0.0, fw / 2.0], [0.0, fx, fh / 2.0], [0.0, 0.0, 1.0]], dtype=np.float64)
                    pose = await asyncio.to_thread(optical_tracker.process_frame, frame, cam_K)
                if pose is not None:
                    hub.active_source = "iphone_vision_6dof"
                    hub.simulator_enabled = False
                    pose.source = "iphone_vision_6dof"
                    hub.ingest_pose(pose)
                    await ws.send_text(json.dumps({
                        "ok": True, "cmd": "vision_ack", "locked": True,
                        "x": round(pose.x, 3), "y": round(pose.y, 3), "z": round(pose.z, 3),
                    }))
                else:
                    await ws.send_text(json.dumps({"ok": True, "cmd": "vision_ack", "locked": False}))
    except WebSocketDisconnect:
        pass
    finally:
        hub.companion_connected_count = max(0, hub.companion_connected_count - 1)


# --- Custom Camera/Lens Specs, Phone Viewport Match & Dual-View Rig Alignment ---

@app.post("/api/cameras/custom")
async def save_custom_camera(cam: CameraBodyProfile) -> dict[str, Any]:
    db.upsert_camera(cam)
    hub.camera = cam
    _sync_auto_phone_spec()
    return {"camera": cam.model_dump()}


@app.post("/api/lenses/custom")
async def save_custom_lens(lens: LensProfile) -> dict[str, Any]:
    db.upsert_lens(lens)
    hub.lens = lens
    _sync_auto_phone_spec()
    return {"lens": lens.model_dump()}


@app.get("/api/phone-presets")
async def get_phone_presets() -> dict[str, Any]:
    return {k: v.model_dump() for k, v in PHONE_PRESETS.items()}


class PhonePresetOrCustom(BaseModel):
    preset_id: Optional[str] = None
    spec: Optional[PhoneCameraSpec] = None


@app.post("/api/phone-spec")
async def set_phone_spec(body: PhonePresetOrCustom) -> dict[str, Any]:
    global phone_spec, auto_match_phone
    auto_match_phone = False
    if body.preset_id and body.preset_id in PHONE_PRESETS:
        phone_spec = PHONE_PRESETS[body.preset_id].model_copy()
    elif body.spec is not None:
        phone_spec = body.spec
    vm = compute_viewport_match(hub.camera, hub.lens, phone_spec)
    return {"phone_spec": phone_spec.model_dump(), "viewport_match": vm.model_dump()}


class AutoMatchToggle(BaseModel):
    enabled: bool


@app.post("/api/phone-auto-match")
async def toggle_phone_auto_match(body: AutoMatchToggle) -> dict[str, Any]:
    global auto_match_phone
    auto_match_phone = body.enabled
    _sync_auto_phone_spec()
    vm = compute_viewport_match(hub.camera, hub.lens, phone_spec)
    return {
        "auto_match_phone": auto_match_phone,
        "phone_spec": phone_spec.model_dump(),
        "viewport_match": vm.model_dump(),
    }


@app.get("/api/viewport-match")
async def get_viewport_match() -> dict[str, Any]:
    _sync_auto_phone_spec()
    return compute_viewport_match(hub.camera, hub.lens, phone_spec).model_dump()


@app.post("/api/calibration/align-phone-camera")
async def align_phone_camera(
    mirrorless_file: UploadFile = File(...),
    phone_file: UploadFile = File(...),
) -> dict[str, Any]:
    m_arr = np.frombuffer(await mirrorless_file.read(), dtype=np.uint8)
    p_arr = np.frombuffer(await phone_file.read(), dtype=np.uint8)
    m_img = cv2.imdecode(m_arr, cv2.IMREAD_COLOR)
    p_img = cv2.imdecode(p_arr, cv2.IMREAD_COLOR)
    if m_img is None or p_img is None:
        raise HTTPException(status_code=400, detail="Invalid image file(s)")

    mw, mh = m_img.shape[1], m_img.shape[0]
    m_fx = hub.lens.current_focal_mm * mw / max(1e-3, hub.camera.sensor_width_mm)
    m_K = np.array([[m_fx, 0.0, mw / 2.0], [0.0, m_fx, mh / 2.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    m_dist = np.zeros((5, 1), dtype=np.float64)

    pw, ph = p_img.shape[1], p_img.shape[0]
    p_fx = phone_spec.focal_length_mm * pw / max(1e-3, phone_spec.sensor_width_mm)
    p_K = np.array([[p_fx, 0.0, pw / 2.0], [0.0, p_fx, ph / 2.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    p_dist = np.zeros((5, 1), dtype=np.float64)

    try:
        res = solve_dual_camera_rig_offset(m_img, p_img, m_K, m_dist, p_K, p_dist)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    hub.rig_offset = res["rig_offset"]
    return {
        "rig_offset": res["rig_offset"].model_dump(),
        "mirrorless_corners": res["mirrorless_corners"],
        "phone_corners": res["phone_corners"],
    }


# --- Live Chroma Key & 3D Layering Compositor ---

@app.get("/api/compositor/config")
async def get_compositor_config() -> dict[str, Any]:
    return compositor.config.model_dump()


@app.post("/api/compositor/config")
async def set_compositor_config(cfg: ChromaKeyConfig) -> dict[str, Any]:
    compositor.config = cfg
    return compositor.config.model_dump()


@app.post("/api/compositor/start")
def start_compositor(req: CaptureStartReq) -> dict[str, Any]:
    if not camera_mgr.open(req.device_index):
        raise HTTPException(status_code=400, detail=f"Cannot open capture device {req.device_index}")
    return {"status": "started", "device_index": req.device_index}


@app.post("/api/compositor/stop")
def stop_compositor() -> dict[str, str]:
    camera_mgr.close()
    compositor.close_device()
    return {"status": "stopped"}


@app.get("/api/compositor/keyed.png")
def get_keyed_png() -> Response:
    frame = camera_mgr.get_latest_frame()
    if frame is not None:
        compositor.last_raw_frame = frame
    png = compositor.get_keyed_png_bytes()
    if png is None:
        raise HTTPException(status_code=404, detail="No live capture frame available")
    return Response(content=png, media_type="image/png")


# --- Take Recording & 3D / AI / Compositing Exports ---

class StartTakeReq(BaseModel):
    name: str = ""
    fps: float = 30.0
    record_video: bool = False


@app.post("/api/takes/start")
async def start_take(req: StartTakeReq) -> dict[str, Any]:
    meta = _start_recording_synced(
        req.name, fps=req.fps, record_video=req.record_video, source="manual"
    )
    return {"take": meta.model_dump()}


@app.post("/api/takes/stop")
async def stop_take() -> dict[str, Any]:
    try:
        meta = _stop_recording_synced(source="manual")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"take": meta.model_dump()}


# --- Mirrorless Camera Auto-Detect & Universal REC Trigger ---

@app.get("/api/camera-trigger/detect")
def api_camera_trigger_detect() -> dict[str, Any]:
    return detect_connected_cameras(camera_mgr)


@app.get("/api/camera-trigger/status")
def api_camera_trigger_status() -> dict[str, Any]:
    return rec_trigger.get_status()


@app.post("/api/camera-trigger/config")
def api_camera_trigger_config(cfg: CameraRecTriggerConfig) -> dict[str, Any]:
    rec_trigger.update_config(cfg)
    hub.trigger_status = rec_trigger.get_status()
    return hub.trigger_status


@app.get("/api/camera-trigger/tally-preview.jpg")
def api_camera_trigger_tally_preview() -> Response:
    jpg = rec_trigger.last_preview_jpeg
    if not jpg:
        frame = camera_mgr.get_latest_frame()
        if frame is not None:
            _, _, jpg = analyze_hdmi_tally_frame(frame, rec_trigger.config)
    if not jpg:
        raise HTTPException(status_code=404, detail="No HDMI capture frame available")
    return Response(content=jpg, media_type="image/jpeg")


@app.get("/api/takes")
async def list_takes() -> list[dict[str, Any]]:
    return [t.model_dump() for t in recorder.list_takes()]


@app.get("/api/takes/{take_id}/export/{fmt}")
async def export_take(take_id: str, fmt: str) -> FileResponse:
    try:
        if fmt == "blender":
            path = recorder.export_blender_script(take_id)
        elif fmt == "ue58":
            path = recorder.export_ue58_sequencer_script(take_id)
        elif fmt == "ai_json":
            path = recorder.export_ai_transforms_json(take_id)
        elif fmt == "chan":
            path = recorder.export_chan_file(take_id)
        elif fmt == "csv":
            path = recorder.recordings_dir / take_id / "track.csv"
        elif fmt == "json":
            path = recorder.recordings_dir / take_id / "take.json"
        else:
            raise HTTPException(status_code=400, detail=f"Unknown export format: {fmt}")
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"Take not found: {take_id}")
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"Export file missing: {path.name}")
    return FileResponse(path=str(path), filename=path.name)
