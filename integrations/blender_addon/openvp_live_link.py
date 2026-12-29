bl_info = {
    "name": "VirtualQ Live Link (OpenTrackIO + FreeD)",
    "author": "VirtualQ",
    "version": (1, 5, 1),
    "blender": (4, 2, 0),
    "location": "View3D > N-Panel > VirtualQ",
    "description": "Zero-cost real-time OpenTrackIO & FreeD camera tracking + lens distortion for Blender",
    "category": "Camera",
}

import json
import math
import socket
import struct
import threading
import urllib.request
import bpy
from mathutils import Matrix, Vector

_STATE = {
    "running": False,
    "thread": None,
    "sock": None,
    "latest": None,
    "packets": 0,
    "record": False,
    "remote_rec": False,
    "last_take_name": "",
}


def _set_blender_playback(playing: bool) -> None:
    wm = getattr(bpy.context, "window_manager", None)
    if not wm or not wm.windows:
        return
    win = wm.windows[0]
    scr = win.screen
    if bool(scr.is_animation_playing) == bool(playing):
        return
    try:
        with bpy.context.temp_override(window=win, screen=scr):
            bpy.ops.screen.animation_play()
    except Exception:
        pass


def _pose_to_blender_matrix(
    pan_deg: float, tilt_deg: float, roll_deg: float, roll_offset_deg: float = 0.0
) -> Matrix:
    R_ot = (
        Matrix.Rotation(math.radians(pan_deg), 3, "Z")
        @ Matrix.Rotation(math.radians(tilt_deg), 3, "X")
        @ Matrix.Rotation(math.radians(roll_deg + roll_offset_deg), 3, "Y")
    )
    # Blender camera looks down -Z with +Y up; +90 deg X aligns OpenTrackIO (+Y fwd, +Z up)
    return R_ot @ Matrix.Rotation(math.radians(90.0), 3, "X")


def _parse_packet(data: bytes):
    if len(data) >= 16 and data[:4] == b"OTrk":
        _, _, enc, _, _, seg_len, _ = struct.unpack(">4sBBHIHH", data[:16])
        if enc == 1:
            plen = seg_len & 0x7FFF
            return json.loads(data[16 : 16 + plen].decode("utf-8"))
    elif len(data) == 29 and data[0] == 0xD1:
        def s24(b0, b1, b2, scale):
            v = (b0 << 16) | (b1 << 8) | b2
            if b0 & 0x80:
                v -= 0x1000000
            return v / scale
        return {
            "transforms": [{
                "translation": {
                    "x": s24(data[11], data[12], data[13], 64000.0),
                    "y": s24(data[14], data[15], data[16], 64000.0),
                    "z": s24(data[17], data[18], data[19], 64000.0),
                },
                "rotation": {
                    "pan": s24(data[2], data[3], data[4], 32768.0),
                    "tilt": s24(data[5], data[6], data[7], 32768.0),
                    "roll": s24(data[8], data[9], data[10], 32768.0),
                },
            }],
            "lens": {"pinholeFocalLength": 35.0, "focusDistance": 2.5, "fStop": 2.8},
        }
    return None


def _udp_worker(port: int):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("0.0.0.0", port))
    sock.settimeout(0.2)
    _STATE["sock"] = sock
    while _STATE["running"]:
        try:
            data, _ = sock.recvfrom(8192)
            parsed = _parse_packet(data)
            if parsed:
                _STATE["latest"] = parsed
                _STATE["packets"] += 1
        except socket.timeout:
            continue
        except OSError:
            break
    sock.close()


def _ensure_camera():
    cam_obj = bpy.context.scene.camera
    if cam_obj is None:
        cam_data = bpy.data.cameras.new(name="VirtualQ_Camera")
        cam_obj = bpy.data.objects.new(name="VirtualQ_Camera", object_data=cam_data)
        bpy.context.scene.collection.objects.link(cam_obj)
        bpy.context.scene.camera = cam_obj
    return cam_obj


def _capture_anchor_from_camera(scene, cam_obj):
    if cam_obj is None:
        return
    scene.openvp_anchor_loc = cam_obj.location.copy()
    fwd = cam_obj.matrix_world.to_3x3() @ Vector((0.0, 0.0, -1.0))
    scene.openvp_anchor_yaw = math.degrees(math.atan2(-fwd.x, fwd.y))


def _apply_timer():
    if not _STATE["running"]:
        return None
    pkt = _STATE["latest"]
    scene = bpy.context.scene
    cam_obj = _ensure_camera()
    if pkt and cam_obj:
        xf = pkt.get("transforms", [{}])[0]
        tr = xf.get("translation", {})
        rot = xf.get("rotation", {})

        unit_scale = max(1e-6, scene.unit_settings.scale_length)
        scale = scene.openvp_scale / unit_scale
        raw_pos = Vector((tr.get("x", 0.0), tr.get("y", 0.0), tr.get("z", 0.0))) * scale

        if scene.openvp_use_anchor:
            R_anchor = Matrix.Rotation(math.radians(scene.openvp_anchor_yaw), 3, "Z")
            cam_obj.location = Vector(scene.openvp_anchor_loc) + (R_anchor @ raw_pos)
        else:
            R_anchor = Matrix.Identity(3)
            cam_obj.location = raw_pos

        roll_off = float(scene.openvp_roll_offset)
        R_cam = R_anchor @ _pose_to_blender_matrix(
            rot.get("pan", 0.0), rot.get("tilt", 0.0), rot.get("roll", 0.0), roll_off
        )
        cam_obj.rotation_mode = "XYZ"
        prev_e = cam_obj.rotation_euler.copy()
        cam_obj.rotation_euler = R_cam.to_euler("XYZ", prev_e)

        lens = pkt.get("lens", {})
        if scene.openvp_sync_lens and cam_obj.data:
            cam_obj.data.lens = float(lens.get("pinholeFocalLength", cam_obj.data.lens))
            cam_obj.data.dof.focus_distance = float(lens.get("focusDistance", 2.5))
            cam_obj.data.dof.aperture_fstop = float(lens.get("fStop", 2.8))
            sdim = pkt.get("static", {}).get("camera", {}).get("activeSensorPhysicalDimensions", {})
            if sdim.get("width"):
                cam_obj.data.sensor_fit = "HORIZONTAL"
                cam_obj.data.sensor_width = float(sdim["width"])
            if sdim.get("height"):
                cam_obj.data.sensor_height = float(sdim["height"])

        trk = pkt.get("tracker", {})
        remote_rec = bool(trk.get("recording", False))
        take_name = str(trk.get("takeName", "") or "")
        if scene.openvp_auto_rec_sync:
            if remote_rec and not _STATE["remote_rec"]:
                _STATE["remote_rec"] = True
                _STATE["record"] = True
                _STATE["last_take_name"] = take_name
                if scene.openvp_new_action_per_take:
                    act = bpy.data.actions.new(name=f"VirtualQ_{take_name or 'Take'}")
                    cam_obj.animation_data_create().action = act
                if scene.openvp_rewind_on_rec:
                    scene.frame_set(scene.frame_start)
                _set_blender_playback(True)
            elif not remote_rec and _STATE["remote_rec"]:
                _STATE["remote_rec"] = False
                _STATE["record"] = False
                _set_blender_playback(False)

        if _STATE["record"] and bpy.context.screen.is_animation_playing:
            f = scene.frame_current
            cam_obj.keyframe_insert(data_path="location", frame=f)
            cam_obj.keyframe_insert(data_path="rotation_euler", frame=f)
            if cam_obj.data:
                cam_obj.data.keyframe_insert(data_path="lens", frame=f)
                cam_obj.data.dof.keyframe_insert(data_path="focus_distance", frame=f)
    return 1.0 / 90.0


class OPENVP_OT_Start(bpy.types.Operator):
    bl_idname = "openvp.start"
    bl_label = "Start VirtualQ Listener"

    def execute(self, context):
        scene = context.scene
        if scene.openvp_use_anchor and tuple(scene.openvp_anchor_loc) == (0.0, 0.0, 0.0) and scene.openvp_anchor_yaw == 0.0:
            _capture_anchor_from_camera(scene, scene.camera)
        if not _STATE["running"]:
            _STATE["running"] = True
            port = scene.openvp_port
            t = threading.Thread(target=_udp_worker, args=(port,), daemon=True)
            t.start()
            _STATE["thread"] = t
            bpy.app.timers.register(_apply_timer, first_interval=0.01)
        return {"FINISHED"}


class OPENVP_OT_Stop(bpy.types.Operator):
    bl_idname = "openvp.stop"
    bl_label = "Stop"

    def execute(self, context):
        _STATE["running"] = False
        return {"FINISHED"}


class OPENVP_OT_ToggleRecord(bpy.types.Operator):
    bl_idname = "openvp.toggle_record"
    bl_label = "Toggle Take Recording"

    def execute(self, context):
        _STATE["record"] = not _STATE["record"]
        return {"FINISHED"}


class OPENVP_OT_AnchorHere(bpy.types.Operator):
    bl_idname = "openvp.anchor_here"
    bl_label = "Anchor Here"

    def execute(self, context):
        scene = context.scene
        _capture_anchor_from_camera(scene, scene.camera)
        scene.openvp_use_anchor = True
        return {"FINISHED"}


class OPENVP_OT_ResetOrigin(bpy.types.Operator):
    bl_idname = "openvp.reset_origin"
    bl_label = "World (0,0,0)"

    def execute(self, context):
        scene = context.scene
        scene.openvp_anchor_loc = (0.0, 0.0, 0.0)
        scene.openvp_anchor_yaw = 0.0
        scene.openvp_use_anchor = False
        return {"FINISHED"}


class OPENVP_OT_ZeroPC(bpy.types.Operator):
    bl_idname = "openvp.zero_pc"
    bl_label = "Zero Tracker (PC)"

    def execute(self, context):
        def _do():
            try:
                req = urllib.request.Request("http://127.0.0.1:8865/api/zero", method="POST")
                urllib.request.urlopen(req, timeout=1.0).close()
            except Exception:
                pass
        threading.Thread(target=_do, daemon=True).start()
        return {"FINISHED"}


class OPENVP_OT_ToggleRecSync(bpy.types.Operator):
    bl_idname = "openvp.toggle_rec_sync"
    bl_label = "REC / Stop (Sync PC)"

    def execute(self, context):
        want_start = not _STATE["record"]
        def _do():
            try:
                if want_start:
                    data = json.dumps({"name": "BlenderTake", "fps": 30.0}).encode("utf-8")
                    req = urllib.request.Request(
                        "http://127.0.0.1:8865/api/takes/start",
                        data=data,
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                else:
                    req = urllib.request.Request("http://127.0.0.1:8865/api/takes/stop", method="POST")
                urllib.request.urlopen(req, timeout=1.5).close()
            except Exception:
                pass
        threading.Thread(target=_do, daemon=True).start()
        return {"FINISHED"}


class OPENVP_PT_Panel(bpy.types.Panel):
    bl_label = "VirtualQ Live Link"
    bl_idname = "OPENVP_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "VirtualQ"

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        layout.prop(scene, "openvp_port")
        row = layout.row(align=True)
        row.operator("openvp.start", icon="PLAY")
        row.operator("openvp.stop", icon="PAUSE")
        layout.operator("openvp.toggle_record", text=f"Record Take: {'ON' if _STATE['record'] else 'OFF'}")

        box = layout.box()
        box.label(text="Scale & Orientation", icon="ORIENTATION_GLOBAL")
        box.prop(scene, "openvp_scale")
        box.prop(scene, "openvp_roll_offset")
        box.prop(scene, "openvp_sync_lens")
        box.prop(scene, "openvp_use_anchor")
        r2 = box.row(align=True)
        r2.operator("openvp.anchor_here", icon="PINNED")
        r2.operator("openvp.reset_origin", icon="WORLD")
        box.operator("openvp.zero_pc", icon="FILE_REFRESH")

        box2 = layout.box()
        rec_lbl = "● RECORDING (SYNCED)" if _STATE["record"] else "Ready"
        box2.label(text=f"REC Sync: {rec_lbl}", icon="REC" if _STATE["record"] else "RADIOBUT_OFF")
        box2.prop(scene, "openvp_auto_rec_sync")
        box2.prop(scene, "openvp_rewind_on_rec")
        box2.prop(scene, "openvp_new_action_per_take")
        box2.operator("openvp.toggle_rec_sync", icon="REC")

        layout.label(text=f"Packets: {_STATE['packets']}")
        pkt = _STATE["latest"]
        if pkt:
            xf = pkt.get("transforms", [{}])[0]
            tr = xf.get("translation", {})
            rot = xf.get("rotation", {})
            lens = pkt.get("lens", {})
            layout.label(text=f"XYZ: {tr.get('x',0):.2f}, {tr.get('y',0):.2f}, {tr.get('z',0):.2f}")
            layout.label(text=f"PTR: {rot.get('pan',0):.1f}, {rot.get('tilt',0):.1f}, {rot.get('roll',0):.1f}")
            layout.label(text=f"Focal: {lens.get('pinholeFocalLength',35.0):.1f} mm")


classes = (
    OPENVP_OT_Start,
    OPENVP_OT_Stop,
    OPENVP_OT_ToggleRecord,
    OPENVP_OT_AnchorHere,
    OPENVP_OT_ResetOrigin,
    OPENVP_OT_ZeroPC,
    OPENVP_OT_ToggleRecSync,
    OPENVP_PT_Panel,
)


def register():
    bpy.types.Scene.openvp_port = bpy.props.IntProperty(name="UDP Port", default=55556, min=1024, max=65535)
    bpy.types.Scene.openvp_scale = bpy.props.FloatProperty(
        name="World Scale",
        default=1.0,
        min=0.001,
        max=1000.0,
        description="1.0 = exact 1:1 real-world meters",
    )
    bpy.types.Scene.openvp_use_anchor = bpy.props.BoolProperty(
        name="Anchor to Scene Camera", default=True
    )
    bpy.types.Scene.openvp_anchor_loc = bpy.props.FloatVectorProperty(
        name="Anchor Location", size=3, default=(0.0, 0.0, 0.0)
    )
    bpy.types.Scene.openvp_anchor_yaw = bpy.props.FloatProperty(
        name="Anchor Yaw (deg)", default=0.0
    )
    bpy.types.Scene.openvp_roll_offset = bpy.props.EnumProperty(
        name="Phone Mount",
        items=[
            ("0", "Auto / Landscape Right (0°)", "Default for v1.4.4+ iOS app and Landscape Right"),
            ("-90", "Portrait (v1.4.3 App -90°)", "Use if holding phone upright with v1.4.3 iOS app"),
            ("180", "Landscape Left (180°)", "Phone rotated 180 deg"),
            ("90", "Portrait Flip (+90°)", "Phone upside-down portrait"),
        ],
        default="0",
    )
    bpy.types.Scene.openvp_sync_lens = bpy.props.BoolProperty(
        name="Sync Lens & Sensor", default=True
    )
    bpy.types.Scene.openvp_auto_rec_sync = bpy.props.BoolProperty(
        name="Auto-Play & Record on REC", default=True
    )
    bpy.types.Scene.openvp_rewind_on_rec = bpy.props.BoolProperty(
        name="Rewind to Frame 1 on REC", default=False
    )
    bpy.types.Scene.openvp_new_action_per_take = bpy.props.BoolProperty(
        name="New Action Per Take", default=True
    )
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    _STATE["running"] = False
    if _STATE["sock"] is not None:
        try:
            _STATE["sock"].close()
        except Exception:
            pass
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
    for prop in (
        "openvp_port",
        "openvp_scale",
        "openvp_use_anchor",
        "openvp_anchor_loc",
        "openvp_anchor_yaw",
        "openvp_roll_offset",
        "openvp_sync_lens",
        "openvp_auto_rec_sync",
        "openvp_rewind_on_rec",
        "openvp_new_action_per_take",
    ):
        if hasattr(bpy.types.Scene, prop):
            delattr(bpy.types.Scene, prop)


if __name__ == "__main__":
    register()
