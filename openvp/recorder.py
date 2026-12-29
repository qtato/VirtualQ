"""Take Recorder & Multi-Format 3D / AI / Compositing Exporters."""

from __future__ import annotations

import csv
import json
import math
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

from openvp.models import CameraBodyProfile, LensProfile, Pose6DoF, TakeFrame, TakeMetadata
from openvp.tracking.filters import _rot_zxy


def _format_timecode(time_s: float, fps: float) -> str:
    fps_i = max(1, int(round(fps)))
    total_frames = int(round(time_s * fps_i))
    ff = total_frames % fps_i
    ss = (total_frames // fps_i) % 60
    mm = (total_frames // (fps_i * 60)) % 60
    hh = (total_frames // (fps_i * 3600)) % 24
    return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"


class TakeRecorder:
    """Records live 3D camera movement + lens metadata (+ optional video) and exports to Blender, UE 5.8, AI, and .chan."""

    def __init__(self, recordings_dir: Path):
        self.recordings_dir = recordings_dir
        self.recordings_dir.mkdir(parents=True, exist_ok=True)
        self.recording: bool = False
        self.current_take: Optional[TakeMetadata] = None
        self.frames: list[TakeFrame] = []
        self._t0: float = 0.0
        self._video_writer: Optional[cv2.VideoWriter] = None
        self._video_size: tuple[int, int] = (1280, 720)

    def start_take(
        self,
        name: str,
        camera: CameraBodyProfile,
        lens: LensProfile,
        fps: float = 30.0,
        record_video: bool = False,
        video_size: tuple[int, int] = (1280, 720),
    ) -> TakeMetadata:
        if self.recording:
            self.stop_take()

        now_dt = datetime.now(timezone.utc)
        take_id = f"take_{now_dt.strftime('%Y%m%d_%H%M%S')}"
        take_dir = self.recordings_dir / take_id
        take_dir.mkdir(parents=True, exist_ok=True)

        self.frames = []
        self._t0 = time.monotonic()
        self._video_size = video_size
        video_filename = "camera_footage.mp4" if record_video else None

        if record_video:
            fourcc = cv2.VideoWriter_fourcc(*"mp4v")
            self._video_writer = cv2.VideoWriter(
                str(take_dir / video_filename), fourcc, fps, video_size
            )

        self.current_take = TakeMetadata(
            take_id=take_id,
            name=name or take_id,
            created_at=now_dt.isoformat(),
            fps=fps,
            frame_count=0,
            duration_s=0.0,
            camera=camera.model_copy(),
            lens=lens.model_copy(),
            has_video=record_video,
            video_filename=video_filename,
        )
        self.recording = True
        return self.current_take

    def record_sample(
        self,
        pose: Pose6DoF,
        lens: LensProfile,
        frame_bgr: Optional[np.ndarray] = None,
    ) -> None:
        if not self.recording or self.current_take is None:
            return

        elapsed = max(0.0, time.monotonic() - self._t0)
        idx = len(self.frames)
        tc = _format_timecode(elapsed, self.current_take.fps)
        d = lens.distortion

        self.frames.append(
            TakeFrame(
                frame_idx=idx,
                time_s=round(elapsed, 4),
                timecode=tc,
                x=round(pose.x, 5),
                y=round(pose.y, 5),
                z=round(pose.z, 5),
                pan=round(pose.pan, 4),
                tilt=round(pose.tilt, 4),
                roll=round(pose.roll, 4),
                focal_length_mm=round(lens.current_focal_mm, 3),
                focus_distance_m=round(lens.current_focus_m, 3),
                fstop=round(lens.current_fstop, 2),
                k1=round(d.k1, 6),
                k2=round(d.k2, 6),
                k3=round(d.k3, 6),
                p1=round(d.p1, 6),
                p2=round(d.p2, 6),
            )
        )

        if self._video_writer is not None and frame_bgr is not None:
            if (frame_bgr.shape[1], frame_bgr.shape[0]) != self._video_size:
                frame_bgr = cv2.resize(frame_bgr, self._video_size)
            self._video_writer.write(frame_bgr)

    def stop_take(self) -> TakeMetadata:
        if not self.recording or self.current_take is None:
            raise ValueError("No active take recording")

        self.recording = False
        if self._video_writer is not None:
            self._video_writer.release()
            self._video_writer = None

        meta = self.current_take
        meta.frame_count = len(self.frames)
        meta.duration_s = round(self.frames[-1].time_s, 3) if self.frames else 0.0

        take_dir = self.recordings_dir / meta.take_id
        take_dir.mkdir(parents=True, exist_ok=True)
        (take_dir / "take.json").write_text(
            json.dumps(
                {"metadata": meta.model_dump(), "frames": [f.model_dump() for f in self.frames]},
                indent=2,
            ),
            encoding="utf-8",
        )

        with (take_dir / "track.csv").open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                [
                    "frame", "time_s", "timecode", "x", "y", "z",
                    "pan", "tilt", "roll", "focal_mm", "focus_m", "fstop",
                    "k1", "k2", "k3", "p1", "p2",
                ]
            )
            for f in self.frames:
                writer.writerow(
                    [
                        f.frame_idx, f.time_s, f.timecode, f.x, f.y, f.z,
                        f.pan, f.tilt, f.roll, f.focal_length_mm, f.focus_distance_m,
                        f.fstop, f.k1, f.k2, f.k3, f.p1, f.p2,
                    ]
                )

        self.current_take = None
        return meta

    def list_takes(self) -> list[TakeMetadata]:
        takes: list[TakeMetadata] = []
        for p in sorted(self.recordings_dir.glob("*/take.json"), reverse=True):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                takes.append(TakeMetadata(**data["metadata"]))
            except Exception:
                continue
        return takes

    def load_take(self, take_id: str) -> tuple[TakeMetadata, list[TakeFrame]]:
        p = self.recordings_dir / take_id / "take.json"
        if not p.exists():
            raise FileNotFoundError(f"Take not found: {take_id}")
        data = json.loads(p.read_text(encoding="utf-8"))
        return TakeMetadata(**data["metadata"]), [TakeFrame(**f) for f in data["frames"]]

    def _export_dir(self, take_id: str) -> Path:
        d = self.recordings_dir / take_id / "exports"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def export_blender_script(self, take_id: str) -> Path:
        meta, frames = self.load_take(take_id)
        out_path = self._export_dir(take_id) / f"{take_id}_blender_ai_passes.py"
        frames_json = json.dumps([f.model_dump() for f in frames])
        script = f'''"""VirtualQ Recorded Take -> Blender 5.x Animated Camera + AI Passes (Beauty, Depth, Normal).
Run in Blender Scripting workspace or: blender --python {out_path.name}
"""
import json
import math
import bpy
from mathutils import Matrix

TAKE_ID = {json.dumps(take_id)}
FPS = {int(round(meta.fps))}
SENSOR_W = {meta.camera.sensor_width_mm}
SENSOR_H = {meta.camera.sensor_height_mm}
FRAMES = json.loads({json.dumps(frames_json)})

scene = bpy.context.scene
scene.render.fps = FPS
scene.frame_start = 1
scene.frame_end = max(1, len(FRAMES))

cam_data = bpy.data.cameras.new(name="VirtualQ_RecordedCam")
cam_data.sensor_fit = "HORIZONTAL"
cam_data.sensor_width = SENSOR_W
cam_data.sensor_height = SENSOR_H
cam_data.dof.use_dof = True
cam_obj = bpy.data.objects.new("VirtualQ_RecordedCam", cam_data)
scene.collection.objects.link(cam_obj)
scene.camera = cam_obj
cam_obj.rotation_mode = "XYZ"

for f in FRAMES:
    fr = f["frame_idx"] + 1
    cam_obj.location = (f["x"], f["y"], f["z"])
    r_ot = (
        Matrix.Rotation(math.radians(f["pan"]), 3, "Z")
        @ Matrix.Rotation(math.radians(f["tilt"]), 3, "X")
        @ Matrix.Rotation(math.radians(f["roll"]), 3, "Y")
    )
    r_cam = r_ot @ Matrix.Rotation(math.radians(90.0), 3, "X")
    cam_obj.rotation_euler = r_cam.to_euler("XYZ", cam_obj.rotation_euler.copy())
    cam_data.lens = f["focal_length_mm"]
    cam_data.dof.focus_distance = f["focus_distance_m"]
    cam_data.dof.aperture_fstop = f["fstop"]
    cam_obj.keyframe_insert(data_path="location", frame=fr)
    cam_obj.keyframe_insert(data_path="rotation_euler", frame=fr)
    cam_data.keyframe_insert(data_path="lens", frame=fr)

# Enable AI & Compositing Passes (Depth, Mist, Normal, Vector)
vl = bpy.context.view_layer
vl.use_pass_z = True
vl.use_pass_mist = True
vl.use_pass_normal = True
vl.use_pass_vector = True

scene.use_nodes = True
tree = scene.node_tree
tree.nodes.clear()
rl = tree.nodes.new("CompositorNodeRLayers")
comp = tree.nodes.new("CompositorNodeComposite")
dist = tree.nodes.new("CompositorNodeLensdist")
dist.inputs["Distort"].default_value = FRAMES[0]["k1"] if FRAMES else 0.0
out_file = tree.nodes.new("CompositorNodeOutputFile")
out_file.base_path = f"//virtualq_passes_{{TAKE_ID}}/"
out_file.file_slots.new("depth")
out_file.file_slots.new("normal")

tree.links.new(rl.outputs["Image"], dist.inputs["Image"])
tree.links.new(dist.outputs["Image"], comp.inputs["Image"])
tree.links.new(dist.outputs["Image"], out_file.inputs["Image"])
tree.links.new(rl.outputs["Mist"], out_file.inputs["depth"])
tree.links.new(rl.outputs["Normal"], out_file.inputs["normal"])
print(f"VirtualQ: Loaded {{len(FRAMES)}} frames for {{TAKE_ID}} with AI passes.")
'''
        out_path.write_text(script, encoding="utf-8")
        return out_path

    def export_ue58_sequencer_script(self, take_id: str) -> Path:
        meta, frames = self.load_take(take_id)
        out_path = self._export_dir(take_id) / f"{take_id}_ue58_sequencer.py"
        frames_json = json.dumps([f.model_dump() for f in frames])
        script = f'''"""VirtualQ Recorded Take -> Unreal Engine 5.8 LevelSequence + CineCameraActor.
Run inside UE 5.8: Tools -> Execute Python Script
"""
import json
import unreal

TAKE_ID = {json.dumps(take_id)}
FPS = {int(round(meta.fps))}
SENSOR_W = {meta.camera.sensor_width_mm}
SENSOR_H = {meta.camera.sensor_height_mm}
FRAMES = json.loads({json.dumps(frames_json)})

asset_tools = unreal.AssetToolsHelpers.get_asset_tools()
seq = asset_tools.create_asset(
    f"Seq_{{TAKE_ID}}", "/Game/VirtualQ_Takes", unreal.LevelSequence, unreal.LevelSequenceFactoryNew()
)
seq.set_display_rate(unreal.FrameRate(FPS, 1))
seq.set_playback_end(max(1, len(FRAMES)))

editor_sub = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
cam = editor_sub.spawn_actor_from_class(unreal.CineCameraActor, unreal.Vector(0, 0, 150))
cam.set_actor_label(f"VirtualQ_Cam_{{TAKE_ID}}")
filmback = cam.get_cine_camera_component().filmback
filmback.sensor_width = SENSOR_W
filmback.sensor_height = SENSOR_H
cam.get_cine_camera_component().filmback = filmback

binding = seq.add_possessable(cam)
xf_track = binding.add_track(unreal.MovieScene3DTransformTrack)
xf_sec = xf_track.add_section()
xf_sec.set_range(0, max(1, len(FRAMES)))
channels = xf_sec.get_all_channels()

for f in FRAMES:
    fn = unreal.FrameNumber(f["frame_idx"])
    # OpenTrackIO (X right, Y forward, Z up) -> UE (X forward, Y right, Z up) in cm
    channels[0].add_key(fn, f["y"] * 100.0)
    channels[1].add_key(fn, f["x"] * 100.0)
    channels[2].add_key(fn, f["z"] * 100.0)
    channels[3].add_key(fn, f["roll"])
    channels[4].add_key(fn, f["tilt"])
    channels[5].add_key(fn, f["pan"])

unreal.log(f"VirtualQ: Created UE 5.8 LevelSequence /Game/VirtualQ_Takes/Seq_{{TAKE_ID}} with {{len(FRAMES)}} keyframes.")
'''
        out_path.write_text(script, encoding="utf-8")
        return out_path

    def export_ai_transforms_json(self, take_id: str) -> Path:
        """Export Nerfstudio / 3DGS / ComfyUI CameraCtrl compatible transforms.json."""
        meta, frames = self.load_take(take_id)
        out_path = self._export_dir(take_id) / f"{take_id}_transforms_ai.json"
        w = meta.camera.res_width
        h = meta.camera.res_height
        sw = meta.camera.sensor_width_mm
        sh = meta.camera.sensor_height_mm
        focal = frames[0].focal_length_mm if frames else meta.lens.current_focal_mm
        d = meta.lens.distortion

        out_frames = []
        for f in frames:
            R_ot = _rot_zxy(f.pan, f.tilt, f.roll)
            # OpenGL / Nerfstudio camera: +X right, +Y up, -Z forward
            # OpenTrackIO: +X right, +Y forward, +Z up -> swap Y/-Z
            T_c2w = np.eye(4, dtype=np.float64)
            T_c2w[:3, 0] = R_ot[:, 0]
            T_c2w[:3, 1] = R_ot[:, 2]
            T_c2w[:3, 2] = -R_ot[:, 1]
            T_c2w[:3, 3] = [f.x, f.y, f.z]
            out_frames.append(
                {
                    "frame_index": f.frame_idx,
                    "time_s": f.time_s,
                    "timecode": f.timecode,
                    "focal_length_mm": f.focal_length_mm,
                    "file_path": f"frames/frame_{f.frame_idx:05d}.png",
                    "transform_matrix": [[round(float(v), 6) for v in row] for row in T_c2w.tolist()],
                }
            )

        payload = {
            "camera_model": "OPENCV",
            "w": w,
            "h": h,
            "fl_x": round(focal * w / sw, 4),
            "fl_y": round(focal * h / sh, 4),
            "cx": w / 2.0,
            "cy": h / 2.0,
            "k1": d.k1,
            "k2": d.k2,
            "p1": d.p1,
            "p2": d.p2,
            "fps": meta.fps,
            "frames": out_frames,
        }
        out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return out_path

    def export_chan_file(self, take_id: str) -> Path:
        """Export Nuke / Houdini / After Effects .chan camera file."""
        meta, frames = self.load_take(take_id)
        out_path = self._export_dir(take_id) / f"{take_id}_camera.chan"
        sh = meta.camera.sensor_height_mm
        lines = []
        for f in frames:
            vfov = 2.0 * math.degrees(math.atan(sh / (2.0 * max(1.0, f.focal_length_mm))))
            lines.append(
                f"{f.frame_idx + 1}\t{f.x}\t{f.y}\t{f.z}\t{f.tilt}\t{f.pan}\t{f.roll}\t{vfov:.4f}"
            )
        out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return out_path
