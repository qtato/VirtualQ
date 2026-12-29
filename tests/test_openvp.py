"""Automated verification suite for OpenVP-Studio."""

from __future__ import annotations

import py_compile
import socket
import time
from pathlib import Path

import cv2
import numpy as np
from fastapi.testclient import TestClient

from openvp.lens.calibration import (
    CameraCalibratorSession,
    generate_apriltag_sheet_png,
    generate_charuco_board_png,
)
from openvp.lens.database import ProfileDatabase
from openvp.lens.detector import match_lens_by_focal_length
from openvp.models import CameraBodyProfile, DistortionModel, LensProfile, Pose6DoF, RigOffset, ZoomStopCalibration
from openvp.protocols.freed import calculate_freed_checksum, decode_freed_d1, encode_freed_d1
from openvp.protocols.opentrackio import (
    decode_opentrackio_packet,
    encode_opentrackio_packet,
    fletcher16_mod256,
)
from openvp.server import app
from openvp.tracking.filters import (
    PoseOneEuroFilter,
    TimestampedDelayBuffer,
    apply_stage_zero_and_nodal_offset,
)
from openvp.tracking.hub import TrackingHub
from openvp.tracking.optical_tracker import OpticalAprilTagTracker


def test_freed_d1_byte_exactness():
    pkt = encode_freed_d1(
        x_m=1.5,
        y_m=2.0,
        z_m=1.2,
        pan_deg=45.0,
        tilt_deg=-15.0,
        roll_deg=5.0,
        zoom_norm=0.5,
        focus_norm=0.25,
        fstop=2.8,
        camera_id=1,
    )
    assert len(pkt) == 29
    assert pkt[0] == 0xD1
    assert pkt[28] == calculate_freed_checksum(pkt[:28])

    dec = decode_freed_d1(pkt)
    assert abs(dec["x"] - 1.5) < 0.001
    assert abs(dec["y"] - 2.0) < 0.001
    assert abs(dec["z"] - 1.2) < 0.001
    assert abs(dec["pan"] - 45.0) < 0.001
    assert abs(dec["tilt"] - (-15.0)) < 0.001
    assert abs(dec["roll"] - 5.0) < 0.001
    assert abs(dec["fstop"] - 2.8) < 0.02


def test_opentrackio_ue58_byte_exactness():
    cam = CameraBodyProfile(id="c1", make="Sony", model="A7IV")
    lens = LensProfile(
        id="l1",
        make="Sony",
        model="35mm",
        distortion=DistortionModel(k1=-0.08, k2=0.015, p1=0.001, p2=-0.001),
    )
    pose = Pose6DoF(x=1.0, y=-2.0, z=1.5, pan=30.0, tilt=-5.0, roll=2.0, timestamp_s=100.0)
    pkt = encode_opentrackio_packet(pose, cam, lens, seq_num=42, target_hz=60)

    assert pkt[:4] == b"OTrk"
    assert pkt[5] == 0x01  # JSON encoding
    assert len(pkt) < 1472  # Single UDP datagram
    payload = decode_opentrackio_packet(pkt)
    assert payload["protocol"]["name"] == "OpenTrackIO"
    assert payload["protocol"]["version"] == [1, 0, 0]
    assert payload["transforms"][0]["translation"]["x"] == 1.0
    assert payload["lens"]["distortion"][0]["model"] == "Brown-Conrady D-U"
    assert fletcher16_mod256(pkt[:14] + pkt[16:]) == int.from_bytes(pkt[14:16], "big")


def test_filters_delay_and_nodal_offset():
    f = PoseOneEuroFilter(min_cutoff=1.0, beta=0.01)
    # Angle wraparound 179 -> -179 should not jump across 0
    p1 = f.filter(Pose6DoF(pan=179.0, timestamp_s=1.0))
    p2 = f.filter(Pose6DoF(pan=-179.0, timestamp_s=1.016))
    assert abs(abs(p2.pan) - 180.0) < 3.0

    # Delay buffer 50ms
    buf = TimestampedDelayBuffer()
    for i in range(20):
        t = 10.0 + i * 0.01
        buf.push(Pose6DoF(x=float(i) * 0.1, timestamp_s=t))
    delayed = buf.sample_delayed(10.19, 50.0)
    assert delayed is not None
    assert abs(delayed.x - 1.4) < 0.02

    # Nodal offset: 10cm up, rotated 90 deg roll/pan
    raw = Pose6DoF(x=0.0, y=0.0, z=1.0, pan=90.0, tilt=0.0, roll=0.0)
    out = apply_stage_zero_and_nodal_offset(raw, None, RigOffset(dx_cm=10.0, dy_cm=0.0, dz_cm=0.0))
    assert abs(out.y - 0.10) < 0.01


def test_charuco_calibration_and_target_generation():
    charuco_png = generate_charuco_board_png()
    april_png = generate_apriltag_sheet_png()
    assert len(charuco_png) > 10_000
    assert len(april_png) > 5_000

    # Synthetic 3D-projected ChArUco calibration recovery
    cal = CameraCalibratorSession(squares_x=7, squares_y=5, square_mm=35.0, marker_mm=26.0)
    board_img = cv2.imdecode(np.frombuffer(charuco_png, np.uint8), cv2.IMREAD_COLOR)
    h_b, w_b = board_img.shape[:2]

    w, h = 1280, 720
    K_true = np.array([[1000.0, 0.0, 640.0], [0.0, 1000.0, 360.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    dist_true = np.array([-0.15, 0.03, 0.0, 0.0, 0.0], dtype=np.float64)

    # Generate 10 diverse perspective warps of the ChArUco board
    src_pts = np.array([[0, 0], [w_b, 0], [w_b, h_b], [0, h_b]], dtype=np.float32)
    rng = np.random.default_rng(42)
    for i in range(10):
        margin_x = 180 + (i % 3) * 40
        margin_y = 90 + (i // 3) * 20
        jitter = rng.uniform(-35, 35, size=(4, 2)).astype(np.float32)
        dst_pts = np.array(
            [[margin_x, margin_y], [w - margin_x, margin_y], [w - margin_x, h - margin_y], [margin_x, h - margin_y]],
            dtype=np.float32,
        ) + jitter
        H, _ = cv2.findHomography(src_pts, dst_pts)
        warped = cv2.warpPerspective(board_img, H, (w, h), borderValue=(220, 220, 220))
        res = cal.add_frame(warped, capture=True)
        assert res["detected_corners"] >= 6

    solved = cal.solve(sensor_width_mm=36.0, sensor_height_mm=20.25)
    assert solved["rms_error_px"] < 2.0
    assert solved["fx"] > 200.0


def test_optical_apriltag_tracker():
    tracker = OpticalAprilTagTracker(tag_size_m=0.12)
    sheet_png = generate_apriltag_sheet_png([0], tag_px=240)
    img = cv2.imdecode(np.frombuffer(sheet_png, np.uint8), cv2.IMREAD_COLOR)
    pose = tracker.process_frame(img)
    assert pose is not None
    assert pose.source == "optical_apriltag"


def test_lens_database_and_matching(tmp_path: Path):
    db = ProfileDatabase(tmp_path / "profiles.json")
    matched = match_lens_by_focal_length(34.5, list(db.lenses.values()))
    assert matched is not None
    assert matched.nominal_focal_mm == 35.0

    zoom_lens = LensProfile(
        id="z1",
        make="Test",
        model="24-70",
        is_zoom=True,
        min_focal_mm=24.0,
        max_focal_mm=70.0,
        zoom_stops=[
            ZoomStopCalibration(focal_length_mm=24.0, distortion=DistortionModel(k1=-0.10)),
            ZoomStopCalibration(focal_length_mm=70.0, distortion=DistortionModel(k1=0.02)),
        ],
    )
    interp = db.interpolate_distortion(zoom_lens, 47.0)
    assert abs(interp.k1 - (-0.04)) < 0.005


def test_fastapi_and_udp_loopback():
    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        assert client.get("/companion").status_code == 200
        st = client.get("/api/state").json()
        assert "pose" in st
        assert client.post("/api/zero").status_code == 200
        assert client.get("/api/targets/charuco.png").status_code == 200

    # Verify TrackingHub sends valid OpenTrackIO + FreeD UDP packets
    rx_otio = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx_otio.bind(("127.0.0.1", 0))
    rx_otio.settimeout(1.0)
    otio_port = rx_otio.getsockname()[1]

    rx_freed = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx_freed.bind(("127.0.0.1", 0))
    rx_freed.settimeout(1.0)
    freed_port = rx_freed.getsockname()[1]

    hub = TrackingHub(
        camera=CameraBodyProfile(id="c", make="Sony", model="FX3"),
        lens=LensProfile(id="l", make="Sony", model="35mm"),
    )
    hub.output_config.opentrackio_port = otio_port
    hub.output_config.freed_port = freed_port
    hub.output_config.blender_enabled = False
    hub.step_once(time.monotonic())

    otio_data, _ = rx_otio.recvfrom(4096)
    freed_data, _ = rx_freed.recvfrom(4096)
    rx_otio.close()
    rx_freed.close()

    assert decode_opentrackio_packet(otio_data)["protocol"]["name"] == "OpenTrackIO"
    assert decode_freed_d1(freed_data)["camera_id"] == 1


def test_integration_scripts_compile():
    root = Path(__file__).resolve().parent.parent
    py_compile.compile(str(root / "integrations" / "blender_addon" / "openvp_live_link.py"), doraise=True)
    py_compile.compile(str(root / "integrations" / "unreal_ue58" / "setup_openvp_ue58.py"), doraise=True)


def test_viewport_match_math():
    from openvp.lens.viewport_match import PHONE_PRESETS, auto_select_phone_spec, compute_viewport_match

    cam = CameraBodyProfile(id="ff", make="Sony", model="A7IV", sensor_width_mm=36.0, sensor_height_mm=24.0)
    lens = LensProfile(id="l50", make="Sony", model="50mm", current_focal_mm=50.0)
    phone = PHONE_PRESETS["iphone17_main_24mm"]

    vm = compute_viewport_match(cam, lens, phone)
    assert 38.0 < vm.mirrorless_hfov_deg < 41.0
    assert 0.45 < vm.crop_scale_x < 0.60
    assert vm.warning is None

    assert auto_select_phone_spec(cam, LensProfile(id="l16", make="S", model="16", current_focal_mm=16.0))[0] == "iphone17_ultrawide_13mm"
    assert auto_select_phone_spec(cam, LensProfile(id="l35", make="S", model="35", current_focal_mm=35.0))[0] == "iphone17_main_24mm"
    assert auto_select_phone_spec(cam, LensProfile(id="l100", make="S", model="100", current_focal_mm=100.0))[0] == "iphone17_tele_100mm"


def test_dual_camera_rig_alignment():
    from openvp.lens.viewport_match import solve_dual_camera_rig_offset

    charuco_png = generate_charuco_board_png()
    board_img = cv2.imdecode(np.frombuffer(charuco_png, np.uint8), cv2.IMREAD_COLOR)
    h_b, w_b = board_img.shape[:2]

    w, h = 1280, 720
    K = np.array([[1000.0, 0.0, w / 2.0], [0.0, 1000.0, h / 2.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    dist = np.zeros((5, 1), dtype=np.float64)

    # Render synthetic board views: phone is 10cm ABOVE mirrorless (so mirrorless is at Y_cv = +0.10m, dz_cm = -10.0)
    src_pts = np.array([[0, 0], [w_b, 0], [w_b, h_b], [0, h_b]], dtype=np.float32)
    dst_m = np.array([[340, 160], [940, 160], [940, 560], [340, 560]], dtype=np.float32)
    Hm, _ = cv2.findHomography(src_pts, dst_m)
    m_img = cv2.warpPerspective(board_img, Hm, (w, h), borderValue=(220, 220, 220))

    # Shift board down in phone image by ~50px (simulating phone mounted higher)
    dst_p = dst_m + np.array([[0.0, 50.0]], dtype=np.float32)
    Hp, _ = cv2.findHomography(src_pts, dst_p)
    p_img = cv2.warpPerspective(board_img, Hp, (w, h), borderValue=(220, 220, 220))

    res = solve_dual_camera_rig_offset(m_img, p_img, K, dist, K, dist)
    assert res["mirrorless_corners"] >= 6
    assert res["phone_corners"] >= 6
    assert res["rig_offset"].dz_cm < 0.0


def test_chroma_key_compositor():
    from openvp.compositor import LiveCompositor
    from openvp.models import ChromaKeyConfig

    fg = np.zeros((100, 100, 3), dtype=np.uint8)
    fg[:, :] = (0, 200, 0)  # Pure green screen
    fg[30:70, 30:70] = (40, 40, 220)  # Red subject in center

    bg = np.full((100, 100, 3), 255, dtype=np.uint8)
    cfg = ChromaKeyConfig(enabled=True, key_color="green", feather_px=0)
    bgra = LiveCompositor.chroma_key_rgba(fg, cfg)
    assert bgra[10, 10, 3] == 0  # Green keyed out
    assert bgra[50, 50, 3] == 255  # Subject opaque

    comp = LiveCompositor.composite_over_background(fg, bg, cfg)
    assert comp[10, 10, 0] == 255  # Background shows through


def test_take_recorder_and_all_exports(tmp_path: Path):
    import json
    from openvp.recorder import TakeRecorder

    rec = TakeRecorder(tmp_path / "recordings")
    cam = CameraBodyProfile(id="c", make="Sony", model="A7IV")
    lens = LensProfile(id="l", make="Sony", model="35mm", current_focal_mm=35.0)
    meta = rec.start_take("TestTake", cam, lens, fps=30.0, record_video=False)
    for i in range(5):
        rec.record_sample(Pose6DoF(x=i * 0.1, y=-2.0, z=1.5, pan=i * 2.0), lens)
    done = rec.stop_take()
    assert done.frame_count == 5

    bl_py = rec.export_blender_script(meta.take_id)
    ue_py = rec.export_ue58_sequencer_script(meta.take_id)
    ai_json = rec.export_ai_transforms_json(meta.take_id)
    chan = rec.export_chan_file(meta.take_id)

    py_compile.compile(str(bl_py), doraise=True)
    py_compile.compile(str(ue_py), doraise=True)
    ai_data = json.loads(ai_json.read_text(encoding="utf-8"))
    assert len(ai_data["frames"]) == 5
    assert "transform_matrix" in ai_data["frames"][0]
    assert len(chan.read_text(encoding="utf-8").strip().splitlines()) == 5

    with TestClient(app) as client:
        assert client.get("/api/viewport-match").status_code == 200
        assert client.post("/api/takes/start", json={"name": "ApiTake"}).status_code == 200
        r_stop = client.post("/api/takes/stop")
        assert r_stop.status_code == 200
        tid = r_stop.json()["take"]["take_id"]
        assert client.get(f"/api/takes/{tid}/export/ai_json").status_code == 200


def test_office_release_endpoints():
    with TestClient(app) as client:
        h = client.get("/api/health")
        assert h.status_code == 200
        assert h.json()["status"] == "ok"

        d = client.get("/api/diagnostics")
        assert d.status_code == 200
        assert "ports" in d.json()
        assert "opencv_version" in d.json()

        qr = client.get("/api/qr/companion.png")
        assert qr.status_code == 200
        assert qr.content[:4] == b"\x89PNG"

        guide = client.get("/docs-guide")
        assert guide.status_code == 200
        assert "VirtualQ" in guide.text

        # Test take delete & path traversal protection
        assert client.post("/api/takes/start", json={"name": "DelTest"}).status_code == 200
        tid = client.post("/api/takes/stop").json()["take"]["take_id"]
        assert client.delete(f"/api/takes/{tid}").status_code == 200
        assert client.delete("/api/takes/..%2F..%2Fetc").status_code in (400, 404)


def test_github_updater_semver_and_api(tmp_path: Path, monkeypatch):
    import io
    import json
    from openvp.updater import GitHubUpdater, parse_semver

    assert parse_semver("v1.2.0") > parse_semver("1.0.0")
    assert parse_semver("1.0.10") > parse_semver("1.0.2")

    u = GitHubUpdater(tmp_path / "updater_config.json")
    u.save_config(github_repo="diqin/VirtualQ", github_token="secret-tok")
    pub = u.public_config()
    assert pub["has_token"] is True
    assert "secret-tok" not in str(pub)

    fake_resp = json.dumps({
        "tag_name": "v9.9.9",
        "name": "VirtualQ v9.9.9",
        "body": "Faster tracking",
        "assets": [{"name": "VirtualQ-v9.9.9-Windows-Portable.zip", "browser_download_url": "https://example.com/vq.zip"}],
    }).encode("utf-8")

    class _FakeResp(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): pass

    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=10: _FakeResp(fake_resp))
    res = u.check_for_updates()
    assert res["update_available"] is True
    assert res["asset_name"] == "VirtualQ-v9.9.9-Windows-Portable.zip"


def test_detailed_guide_endpoint():
    with TestClient(app) as client:
        r = client.get("/docs-guide")
        assert r.status_code == 200
        for kw in ("PART 0", "PART 4", "PART 6", "PART 7", "CorridorKey", "Blender", "Unreal Engine 5.8", "Print / Save as PDF"):
            assert kw in r.text


def test_qr_multi_nic_and_companion_connection():
    with TestClient(app) as client:
        qr = client.get("/api/qr/companion.png?ip=192.168.100.207")
        assert qr.status_code == 200
        assert qr.content[:4] == b"\x89PNG"

        comp = client.get("/companion")
        assert comp.status_code == 200
        assert "ZERO" in comp.text

        st = client.get("/api/state").json()
        assert isinstance(st["lan_ips"], list)
        assert st["companion_connected"] is True


def test_tls_cert_generation(tmp_path: Path):
    from cryptography import x509
    from cryptography.x509.oid import ExtendedKeyUsageOID
    from openvp.tls import ensure_self_signed_cert, get_root_ca_path

    crt, key = ensure_self_signed_cert(tmp_path / "certs", ["192.168.100.215", "192.168.100.207"])
    ca_crt = get_root_ca_path(tmp_path / "certs")
    assert crt.exists() and crt.stat().st_size > 500
    assert key.exists() and key.stat().st_size > 500
    assert ca_crt.exists()

    ca_obj = x509.load_pem_x509_certificate(ca_crt.read_bytes())
    assert ca_obj.extensions.get_extension_for_class(x509.BasicConstraints).value.ca is True
    assert ca_obj.extensions.get_extension_for_class(x509.KeyUsage).value.key_cert_sign is True

    leaf_obj = x509.load_pem_x509_certificate(crt.read_bytes())
    assert leaf_obj.extensions.get_extension_for_class(x509.BasicConstraints).value.ca is False
    eku = leaf_obj.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    assert ExtendedKeyUsageOID.SERVER_AUTH in eku
    san = leaf_obj.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    dns_names = san.get_values_for_type(x509.DNSName)
    ip_strs = [str(ip) for ip in san.get_values_for_type(x509.IPAddress)]
    assert "localhost" in dns_names
    assert "192.168.100.215" in ip_strs
    assert (leaf_obj.not_valid_after_utc - leaf_obj.not_valid_before_utc).days <= 397


def test_highres_charuco_and_pwa_endpoints():
    # High-res 2400x1600 ChArUco auto-downscale test
    png = generate_charuco_board_png()
    board = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
    hi_res = cv2.resize(board, (2400, 1600), interpolation=cv2.INTER_CUBIC)
    cal = CameraCalibratorSession()
    res = cal.add_frame(hi_res, capture=True)
    assert res["detected_corners"] >= 6

    with TestClient(app) as client:
        h = client.get("/api/health").json()
        assert h["version"] == "1.5.1"
        assert h["app"] == "VirtualQ"
        am = client.post("/api/phone-auto-match", json={"enabled": True})
        assert am.status_code == 200 and am.json()["auto_match_phone"] is True
        mc = client.get("/api/certs/virtualq.mobileconfig")
        assert mc.status_code == 200
        assert "application/x-apple-aspen-config" in mc.headers.get("content-type", "")
        assert b"com.apple.security.root" in mc.content
        ca_resp = client.get("/api/certs/root-ca.crt")
        assert ca_resp.status_code == 200
        assert b"BEGIN CERTIFICATE" in ca_resp.content
        ac_resp = client.post("/api/calibration/auto-capture", json={"enabled": True})
        assert ac_resp.status_code == 200 and ac_resp.json()["auto_capture"] is True
        client.post("/api/calibration/auto-capture", json={"enabled": False})
        with client.websocket_connect("/ws/companion") as ws:
            ws.send_json({"cmd": "pose", "pose": {"x": 0.1, "y": -2.0, "z": 1.5, "pan": 15.0, "tilt": -2.0, "roll": 0.0, "source": "iphone_pwa"}})
            ws.send_json({"cmd": "ping"})
            assert ws.receive_json()["ok"] is True
            import base64
            tag_png = generate_apriltag_sheet_png([0], tag_px=240)
            ws.send_json({"cmd": "vision_frame", "jpeg_b64": base64.b64encode(tag_png).decode("ascii")})
            ack = ws.receive_json()
            assert ack["cmd"] == "vision_ack" and ack["locked"] is True
        assert client.get("/manifest.json").json()["name"] == "VirtualQ"
        assert client.get("/apple-touch-icon.png").content[:4] == b"\x89PNG"
        assert client.get("/api/qr/companion.png?https=1").content[:4] == b"\x89PNG"
        r_pose = client.post("/api/tracking/pose", json={"x": 0.5, "y": -1.5, "z": 1.4, "pan": 12.0, "tilt": -3.0, "roll": 1.0, "source": "iphone_pwa"})
        assert r_pose.status_code == 200


def test_ios_native_project_complete():
    ios_dir = Path(__file__).resolve().parent.parent / "VirtualQ-iOS"
    for fname in ("VirtualQApp.swift", "QRScannerView.swift", "ARTrackingEngine.swift", "DirectorHUDView.swift", "QuickGuideView.swift", "Info.plist", "project.yml"):
        assert (ios_dir / fname).exists(), f"Missing {fname}"


def test_find_free_port_skips_loopback_listener():
    from openvp.desktop import _find_free_port

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    busy_port = srv.getsockname()[1]
    try:
        chosen = _find_free_port(busy_port)
        assert chosen != busy_port
        assert chosen > busy_port
    finally:
        srv.close()


def test_stage_zero_preserves_gravity():
    zero = Pose6DoF(x=0.0, y=0.0, z=1.0, pan=0.0, tilt=-22.0, roll=71.0)
    moved = Pose6DoF(x=1.0, y=0.0, z=1.0, pan=0.0, tilt=-22.0, roll=71.0)
    out = apply_stage_zero_and_nodal_offset(moved, zero, RigOffset())
    assert abs(out.x - 1.0) < 1e-4
    assert abs(out.y - 0.0) < 1e-4
    assert abs(out.z - 0.0) < 1e-4


def test_optical_apriltag_upright_pose():
    tracker = OpticalAprilTagTracker(tag_size_m=0.12)
    sheet_png = generate_apriltag_sheet_png([0], tag_px=240)
    img = cv2.imdecode(np.frombuffer(sheet_png, np.uint8), cv2.IMREAD_COLOR)
    pose = tracker.process_frame(img)
    assert pose is not None
    assert abs(pose.pan) < 15.0
    assert abs(pose.tilt) < 15.0
    assert abs(pose.roll) < 15.0


def test_opentrackio_remote_rec_flag():
    cam = CameraBodyProfile(id="c1", make="Sony", model="A7IV")
    lens = LensProfile(id="l1", make="Sony", model="35mm")
    pose = Pose6DoF(x=0.0, y=0.0, z=1.5, timestamp_s=100.0)
    pkt = encode_opentrackio_packet(
        pose, cam, lens, seq_num=7, target_hz=60, recording=True, take_name="ShotA", rec_frame=42
    )
    assert len(pkt) < 1472
    dec = decode_opentrackio_packet(pkt)
    assert dec["tracker"]["recording"] is True
    assert dec["tracker"]["takeName"] == "ShotA"
    assert dec["tracker"]["recFrame"] == 42


def test_camera_rec_trigger_hdmi_tally_and_detect():
    import json
    from openvp.camera_trigger import (
        CameraRecTriggerConfig,
        CameraRecTriggerManager,
        analyze_hdmi_tally_frame,
    )

    cfg = CameraRecTriggerConfig(enabled=True, mode="hdmi_tally", debounce_on=2, debounce_off=2)
    red_frame = np.zeros((200, 320, 3), dtype=np.uint8)
    red_frame[4:24, 6:44] = (0, 0, 255)  # Bright red REC dot in top-left ROI
    is_red, ratio, jpg = analyze_hdmi_tally_frame(red_frame, cfg)
    assert is_red is True
    assert ratio > 0.2
    assert jpg[:2] == b"\xff\xd8"

    dark_frame = np.zeros((200, 320, 3), dtype=np.uint8)
    is_red2, ratio2, _ = analyze_hdmi_tally_frame(dark_frame, cfg)
    assert is_red2 is False
    assert ratio2 == 0.0

    events = []
    mgr = CameraRecTriggerManager(None, on_rec_change=lambda a, r: events.append((a, r)))
    mgr.update_config(cfg)
    mgr.process_tally_sample(True, "hdmi_tally")
    assert events == []
    mgr.process_tally_sample(True, "hdmi_tally")
    assert events == [(True, "hdmi_tally")]
    mgr.process_tally_sample(False, "hdmi_tally")
    mgr.process_tally_sample(False, "hdmi_tally")
    assert events == [(True, "hdmi_tally"), (False, "hdmi_tally")]
    mgr.stop()

    with TestClient(app) as client:
        det = client.get("/api/camera-trigger/detect")
        assert det.status_code == 200
        data = det.json()
        assert len(data["guides"]) == 5

    alt = json.loads((Path(__file__).resolve().parent.parent / "altstore-source.json").read_text(encoding="utf-8"))
    assert alt["apps"][0]["bundleIdentifier"] == "com.diqin.virtualq"
    assert alt["apps"][0]["versions"][0]["version"] == "1.5.1"
