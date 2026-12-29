"""Central real-time Tracking Fusion Hub & UDP/WebSocket broadcaster."""

from __future__ import annotations

import asyncio
import json
import math
import socket
import time
from typing import Any, Optional

from openvp.models import (
    CameraBodyProfile,
    LensProfile,
    OutputConfig,
    Pose6DoF,
    RigOffset,
    SyncFilterConfig,
)
from openvp.protocols.freed import decode_freed_d1, encode_freed_d1
from openvp.protocols.opentrackio import decode_opentrackio_packet, encode_opentrackio_packet
from openvp.tracking.filters import (
    PoseOneEuroFilter,
    TimestampedDelayBuffer,
    VelocityPredictor,
    apply_stage_zero_and_nodal_offset,
)


class _UdpReceiverProtocol(asyncio.DatagramProtocol):
    def __init__(self, handler):
        self._handler = handler

    def datagram_received(self, data: bytes, addr):
        self._handler(data, addr)


class TrackingHub:
    """Ingests iPhone/Optical/Simulator poses, applies zero-lag sync & nodal offsets,
    and broadcasts simultaneously to UE 5.8 (OpenTrackIO + FreeD) and Blender."""

    def __init__(
        self,
        camera: CameraBodyProfile,
        lens: LensProfile,
    ):
        self.camera = camera
        self.lens = lens
        self.rig_offset = RigOffset()
        self.sync_config = SyncFilterConfig()
        self.output_config = OutputConfig()

        self.active_source: str = "simulator"
        self.simulator_enabled: bool = True
        self.zero_pose: Optional[Pose6DoF] = None
        self.latest_raw_pose: Pose6DoF = Pose6DoF(timestamp_s=time.monotonic())
        self.latest_output_pose: Pose6DoF = Pose6DoF(timestamp_s=time.monotonic())

        self._filter = PoseOneEuroFilter()
        self._delay_buffer = TimestampedDelayBuffer()
        self._predictor = VelocityPredictor()
        self._udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

        self._seq_num = 1
        self._in_count = 0
        self._out_count = 0
        self._last_stats_t = time.monotonic()
        self.in_hz: float = 0.0
        self.out_hz: float = 0.0
        self.jitter_ms: float = 0.0
        self.packet_count: int = 0
        self._last_out_t: Optional[float] = None

        self._ws_clients: set[Any] = set()
        self._running = False
        self._tasks: list[asyncio.Task] = []
        self._transports: list[asyncio.DatagramTransport] = []
        self.on_step_callback = None
        self.companion_connected_count: int = 0
        self.last_companion_seen_s: float = 0.0
        self.is_recording: bool = False
        self.active_take_name: str = ""
        self.recorded_frame_idx: int = 0
        self.trigger_status: dict[str, Any] = {}

    def ingest_pose(self, pose: Pose6DoF) -> None:
        self.latest_raw_pose = pose
        self._in_count += 1

    def set_stage_zero(self) -> None:
        self.zero_pose = self.latest_raw_pose.model_copy()
        self._filter.reset()
        self._delay_buffer.clear()

    def clear_stage_zero(self) -> None:
        self.zero_pose = None

    def _on_freed_udp(self, data: bytes, _addr) -> None:
        try:
            d = decode_freed_d1(data)
            self.active_source = "iphone_freed"
            self.simulator_enabled = False
            self.ingest_pose(
                Pose6DoF(
                    x=d["x"],
                    y=d["y"],
                    z=d["z"],
                    pan=d["pan"],
                    tilt=d["tilt"],
                    roll=d["roll"],
                    timestamp_s=time.monotonic(),
                    source="iphone_freed",
                )
            )
        except Exception:
            pass

    def _on_opentrackio_udp(self, data: bytes, _addr) -> None:
        try:
            if data[:4] == b"OTrk":
                pkt = decode_opentrackio_packet(data)
                xf = pkt.get("transforms", [{}])[0]
                tr = xf.get("translation", {})
                rot = xf.get("rotation", {})
            else:
                pkt = json.loads(data.decode("utf-8"))
                tr = pkt.get("translation", pkt)
                rot = pkt.get("rotation", pkt)
            self.active_source = "iphone_opentrackio"
            self.simulator_enabled = False
            self.ingest_pose(
                Pose6DoF(
                    x=float(tr.get("x", 0.0)),
                    y=float(tr.get("y", 0.0)),
                    z=float(tr.get("z", 1.5)),
                    pan=float(rot.get("pan", 0.0)),
                    tilt=float(rot.get("tilt", 0.0)),
                    roll=float(rot.get("roll", 0.0)),
                    timestamp_s=time.monotonic(),
                    source="iphone_opentrackio",
                )
            )
        except Exception:
            pass

    def _on_fiz_udp(self, data: bytes, _addr) -> None:
        try:
            text = data.decode("utf-8").strip()
            if text.startswith("{"):
                obj = json.loads(text)
                if "focal_mm" in obj:
                    self.lens.current_focal_mm = float(obj["focal_mm"])
                if "focus_m" in obj:
                    self.lens.current_focus_m = float(obj["focus_m"])
            else:
                for part in text.split(","):
                    if part.startswith("F:"):
                        raw_f = int(part[2:])
                        self.lens.current_focus_m = round(0.4 + (raw_f / 4095.0) * 9.6, 2)
                    elif part.startswith("Z:"):
                        raw_z = int(part[2:])
                        span = max(0.0, self.lens.max_focal_mm - self.lens.min_focal_mm)
                        self.lens.current_focal_mm = round(
                            self.lens.min_focal_mm + (raw_z / 4095.0) * span, 1
                        )
        except Exception:
            pass

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        loop = asyncio.get_running_loop()

        for port, handler in (
            (40001, self._on_freed_udp),
            (55550, self._on_opentrackio_udp),
            (55552, self._on_fiz_udp),
        ):
            try:
                transport, _ = await loop.create_datagram_endpoint(
                    lambda h=handler: _UdpReceiverProtocol(h),
                    local_addr=("0.0.0.0", port),
                )
                self._transports.append(transport)
            except OSError:
                pass

        self._tasks.append(asyncio.create_task(self._broadcast_loop()))
        self._tasks.append(asyncio.create_task(self._ws_telemetry_loop()))

    async def stop(self) -> None:
        self._running = False
        for t in self._tasks:
            t.cancel()
        self._tasks.clear()
        for tr in self._transports:
            tr.close()
        self._transports.clear()

    def step_once(self, now_s: Optional[float] = None) -> Pose6DoF:
        """Process one frame of tracking, filtering, sync, and UDP broadcast."""
        now = now_s if now_s is not None else time.monotonic()

        if self.simulator_enabled and self.active_source == "simulator":
            t = now
            self.ingest_pose(
                Pose6DoF(
                    x=1.2 * math.sin(t * 0.6),
                    y=-2.5 + 0.4 * math.cos(t * 0.9),
                    z=1.55 + 0.12 * math.sin(t * 1.2),
                    pan=18.0 * math.sin(t * 0.45),
                    tilt=-5.0 + 4.0 * math.cos(t * 0.7),
                    roll=2.5 * math.sin(t * 0.8),
                    timestamp_s=now,
                    source="simulator",
                )
            )

        pose = apply_stage_zero_and_nodal_offset(
            self.latest_raw_pose, self.zero_pose, self.rig_offset
        )

        if self.sync_config.one_euro_enabled:
            self._filter.update_params(
                self.sync_config.min_cutoff,
                self.sync_config.beta,
                self.sync_config.d_cutoff,
            )
            pose = self._filter.filter(pose)

        self._delay_buffer.push(pose)
        if self.sync_config.video_delay_ms > 0.5:
            delayed = self._delay_buffer.sample_delayed(now, self.sync_config.video_delay_ms)
            if delayed is not None:
                pose = delayed
        elif self.sync_config.prediction_ms > 0.5:
            pose = self._predictor.predict(pose, self.sync_config.prediction_ms)

        self.latest_output_pose = pose

        # Broadcast OpenTrackIO to UE 5.8
        if self.output_config.opentrackio_enabled:
            otio_pkt = encode_opentrackio_packet(
                pose,
                self.camera,
                self.lens,
                self._seq_num,
                self.output_config.target_hz,
                recording=self.is_recording,
                take_name=self.active_take_name,
                rec_frame=self.recorded_frame_idx,
            )
            self._udp_sock.sendto(
                otio_pkt, (self.output_config.opentrackio_host, self.output_config.opentrackio_port)
            )

        # Broadcast OpenTrackIO to Blender Add-on
        if self.output_config.blender_enabled:
            bl_pkt = encode_opentrackio_packet(
                pose,
                self.camera,
                self.lens,
                self._seq_num,
                self.output_config.target_hz,
                recording=self.is_recording,
                take_name=self.active_take_name,
                rec_frame=self.recorded_frame_idx,
            )
            self._udp_sock.sendto(
                bl_pkt, (self.output_config.blender_host, self.output_config.blender_port)
            )

        # Broadcast FreeD D1
        if self.output_config.freed_enabled:
            span = max(1e-3, self.lens.max_focal_mm - self.lens.min_focal_mm)
            zoom_norm = (
                (self.lens.current_focal_mm - self.lens.min_focal_mm) / span
                if self.lens.is_zoom
                else 0.5
            )
            focus_norm = max(0.0, min(1.0, (self.lens.current_focus_m - 0.3) / 10.0))
            fd_pkt = encode_freed_d1(
                pose.x,
                pose.y,
                pose.z,
                pose.pan,
                pose.tilt,
                pose.roll,
                zoom_norm=zoom_norm,
                focus_norm=focus_norm,
                fstop=self.lens.current_fstop,
                camera_id=self.output_config.freed_camera_id,
            )
            self._udp_sock.sendto(
                fd_pkt, (self.output_config.freed_host, self.output_config.freed_port)
            )

        self._seq_num = (self._seq_num % 65535) + 1
        self._out_count += 1
        self.packet_count += 1

        if self._last_out_t is not None:
            dt_ms = (now - self._last_out_t) * 1000.0
            expected_ms = 1000.0 / max(1, self.output_config.target_hz)
            self.jitter_ms = round(0.9 * self.jitter_ms + 0.1 * abs(dt_ms - expected_ms), 2)
        self._last_out_t = now

        if now - self._last_stats_t >= 1.0:
            elapsed = now - self._last_stats_t
            self.in_hz = round(self._in_count / elapsed, 1)
            self.out_hz = round(self._out_count / elapsed, 1)
            self._in_count = 0
            self._out_count = 0
            self._last_stats_t = now

        if self.on_step_callback is not None:
            try:
                self.on_step_callback(pose, self.lens)
            except Exception:
                pass

        return pose

    async def _broadcast_loop(self) -> None:
        next_t = time.monotonic()
        while self._running:
            now = time.monotonic()
            self.step_once(now)
            interval = 1.0 / max(24, self.output_config.target_hz)
            next_t += interval
            if next_t < now - 0.1:
                next_t = now + interval
            sleep_s = max(0.0005, next_t - time.monotonic())
            await asyncio.sleep(sleep_s)

    async def _ws_telemetry_loop(self) -> None:
        while self._running:
            if self._ws_clients:
                payload = json.dumps(self.get_telemetry_snapshot())
                dead = []
                for ws in list(self._ws_clients):
                    try:
                        await asyncio.wait_for(ws.send_text(payload), timeout=0.5)
                    except Exception:
                        dead.append(ws)
                for ws in dead:
                    self._ws_clients.discard(ws)
            await asyncio.sleep(1.0 / 60.0)

    def get_telemetry_snapshot(self) -> dict[str, Any]:
        is_comp = (self.companion_connected_count > 0) or ((time.monotonic() - self.last_companion_seen_s) < 10.0)
        return {
            "active_source": self.active_source,
            "simulator_enabled": self.simulator_enabled,
            "companion_connected": is_comp,
            "in_hz": self.in_hz,
            "out_hz": self.out_hz,
            "jitter_ms": self.jitter_ms,
            "packet_count": self.packet_count,
            "pose": self.latest_output_pose.model_dump(),
            "camera": self.camera.model_dump(),
            "lens": self.lens.model_dump(),
            "rig_offset": self.rig_offset.model_dump(),
            "sync_config": self.sync_config.model_dump(),
            "output_config": self.output_config.model_dump(),
            "recording": self.is_recording,
            "active_take_name": self.active_take_name,
            "recorded_frames": self.recorded_frame_idx,
            "camera_trigger": self.trigger_status,
        }
