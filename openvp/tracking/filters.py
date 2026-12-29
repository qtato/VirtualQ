"""Real-time tracking filters, nodal offset math, and video-to-tracking sync buffers."""

from __future__ import annotations

import math
from collections import deque
from typing import Optional

import numpy as np

from openvp.models import Pose6DoF, RigOffset


def _smoothing_factor(t_e: float, cutoff: float) -> float:
    r = 2.0 * math.pi * cutoff * t_e
    return r / (r + 1.0)


def _exponential_smoothing(a: float, x: float, x_prev: float) -> float:
    return a * x + (1.0 - a) * x_prev


def _wrap_angle_deg(angle: float) -> float:
    return (angle + 180.0) % 360.0 - 180.0


class OneEuroFilter:
    """1-Euro adaptive low-pass filter (Casiez et al., CHI 2012)."""

    def __init__(self, min_cutoff: float = 1.5, beta: float = 0.05, d_cutoff: float = 1.0, is_angle: bool = False):
        self.min_cutoff = min_cutoff
        self.beta = beta
        self.d_cutoff = d_cutoff
        self.is_angle = is_angle
        self._x_prev: Optional[float] = None
        self._dx_prev: float = 0.0
        self._t_prev: Optional[float] = None

    def reset(self) -> None:
        self._x_prev = None
        self._dx_prev = 0.0
        self._t_prev = None

    def __call__(self, x: float, t: float) -> float:
        if self._t_prev is None or self._x_prev is None:
            self._x_prev = x
            self._t_prev = t
            return x

        t_e = max(1e-4, t - self._t_prev)
        if self.is_angle:
            # Unwrap relative to previous sample to prevent +/-180 deg jumps
            diff = _wrap_angle_deg(x - self._x_prev)
            x_unwrapped = self._x_prev + diff
        else:
            x_unwrapped = x

        a_d = _smoothing_factor(t_e, self.d_cutoff)
        dx = (x_unwrapped - self._x_prev) / t_e
        dx_hat = _exponential_smoothing(a_d, dx, self._dx_prev)

        cutoff = self.min_cutoff + self.beta * abs(dx_hat)
        a = _smoothing_factor(t_e, cutoff)
        x_hat = _exponential_smoothing(a, x_unwrapped, self._x_prev)

        self._x_prev = _wrap_angle_deg(x_hat) if self.is_angle else x_hat
        self._dx_prev = dx_hat
        self._t_prev = t
        return self._x_prev


class PoseOneEuroFilter:
    """Applies independent 1-Euro filters to 6DoF translation and rotation."""

    def __init__(self, min_cutoff: float = 1.5, beta: float = 0.05, d_cutoff: float = 1.0):
        self.fx = OneEuroFilter(min_cutoff, beta, d_cutoff, is_angle=False)
        self.fy = OneEuroFilter(min_cutoff, beta, d_cutoff, is_angle=False)
        self.fz = OneEuroFilter(min_cutoff, beta, d_cutoff, is_angle=False)
        self.fpan = OneEuroFilter(min_cutoff, beta, d_cutoff, is_angle=True)
        self.ftilt = OneEuroFilter(min_cutoff, beta, d_cutoff, is_angle=True)
        self.froll = OneEuroFilter(min_cutoff, beta, d_cutoff, is_angle=True)

    def update_params(self, min_cutoff: float, beta: float, d_cutoff: float) -> None:
        for f in (self.fx, self.fy, self.fz, self.fpan, self.ftilt, self.froll):
            f.min_cutoff = min_cutoff
            f.beta = beta
            f.d_cutoff = d_cutoff

    def reset(self) -> None:
        for f in (self.fx, self.fy, self.fz, self.fpan, self.ftilt, self.froll):
            f.reset()

    def filter(self, pose: Pose6DoF) -> Pose6DoF:
        t = pose.timestamp_s
        return Pose6DoF(
            x=self.fx(pose.x, t),
            y=self.fy(pose.y, t),
            z=self.fz(pose.z, t),
            pan=self.fpan(pose.pan, t),
            tilt=self.ftilt(pose.tilt, t),
            roll=self.froll(pose.roll, t),
            timestamp_s=t,
            source=pose.source,
            quality=pose.quality,
        )


class TimestampedDelayBuffer:
    """Ring buffer that delays tracking data by `delay_ms` to match HDMI capture latency."""

    def __init__(self, max_len: int = 240):
        self._buf: deque[Pose6DoF] = deque(maxlen=max_len)

    def push(self, pose: Pose6DoF) -> None:
        self._buf.append(pose)

    def clear(self) -> None:
        self._buf.clear()

    def sample_delayed(self, now_s: float, delay_ms: float) -> Optional[Pose6DoF]:
        if not self._buf:
            return None
        if delay_ms <= 0.5 or len(self._buf) == 1:
            return self._buf[-1]

        target_t = now_s - (delay_ms / 1000.0)
        if target_t <= self._buf[0].timestamp_s:
            return self._buf[0]
        if target_t >= self._buf[-1].timestamp_s:
            return self._buf[-1]

        # Linear interpolation between bracketing samples
        prev = self._buf[0]
        for cur in self._buf:
            if cur.timestamp_s >= target_t:
                dt = max(1e-6, cur.timestamp_s - prev.timestamp_s)
                alpha = max(0.0, min(1.0, (target_t - prev.timestamp_s) / dt))
                return Pose6DoF(
                    x=prev.x + alpha * (cur.x - prev.x),
                    y=prev.y + alpha * (cur.y - prev.y),
                    z=prev.z + alpha * (cur.z - prev.z),
                    pan=_wrap_angle_deg(prev.pan + alpha * _wrap_angle_deg(cur.pan - prev.pan)),
                    tilt=_wrap_angle_deg(prev.tilt + alpha * _wrap_angle_deg(cur.tilt - prev.tilt)),
                    roll=_wrap_angle_deg(prev.roll + alpha * _wrap_angle_deg(cur.roll - prev.roll)),
                    timestamp_s=target_t,
                    source=cur.source,
                    quality=cur.quality,
                )
            prev = cur
        return self._buf[-1]


class VelocityPredictor:
    """Short-horizon linear/angular velocity lookahead for LED/TV wall latency compensation."""

    def __init__(self):
        self._prev: Optional[Pose6DoF] = None
        self._vx = 0.0
        self._vy = 0.0
        self._vz = 0.0
        self._vpan = 0.0
        self._vtilt = 0.0
        self._vroll = 0.0

    def predict(self, pose: Pose6DoF, prediction_ms: float) -> Pose6DoF:
        if self._prev is not None:
            dt = pose.timestamp_s - self._prev.timestamp_s
            if 0.002 <= dt <= 0.2:
                a = 0.35
                self._vx = a * ((pose.x - self._prev.x) / dt) + (1 - a) * self._vx
                self._vy = a * ((pose.y - self._prev.y) / dt) + (1 - a) * self._vy
                self._vz = a * ((pose.z - self._prev.z) / dt) + (1 - a) * self._vz
                self._vpan = a * (_wrap_angle_deg(pose.pan - self._prev.pan) / dt) + (1 - a) * self._vpan
                self._vtilt = a * (_wrap_angle_deg(pose.tilt - self._prev.tilt) / dt) + (1 - a) * self._vtilt
                self._vroll = a * (_wrap_angle_deg(pose.roll - self._prev.roll) / dt) + (1 - a) * self._vroll
        self._prev = pose

        if prediction_ms <= 0.5:
            return pose
        dt_pred = min(0.04, prediction_ms / 1000.0)
        return Pose6DoF(
            x=pose.x + self._vx * dt_pred,
            y=pose.y + self._vy * dt_pred,
            z=pose.z + self._vz * dt_pred,
            pan=_wrap_angle_deg(pose.pan + self._vpan * dt_pred),
            tilt=_wrap_angle_deg(pose.tilt + self._vtilt * dt_pred),
            roll=_wrap_angle_deg(pose.roll + self._vroll * dt_pred),
            timestamp_s=pose.timestamp_s + dt_pred,
            source=pose.source,
            quality=pose.quality,
        )


def _rot_zxy(pan_deg: float, tilt_deg: float, roll_deg: float) -> np.ndarray:
    """Intrinsic ZXY rotation matrix (Pan around Z, Tilt around X, Roll around Y)."""
    pz = math.radians(pan_deg)
    tx = math.radians(tilt_deg)
    ry = math.radians(roll_deg)

    cz, sz = math.cos(pz), math.sin(pz)
    cx, sx = math.cos(tx), math.sin(tx)
    cy, sy = math.cos(ry), math.sin(ry)

    Rz = np.array([[cz, -sz, 0.0], [sz, cz, 0.0], [0.0, 0.0, 1.0]])
    Rx = np.array([[1.0, 0.0, 0.0], [0.0, cx, -sx], [0.0, sx, cx]])
    Ry = np.array([[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]])
    return Rz @ Rx @ Ry


def _mat_to_zxy_deg(R: np.ndarray) -> tuple[float, float, float]:
    """Extract intrinsic ZXY Euler angles (pan, tilt, roll) in degrees from 3x3 rotation matrix."""
    sx = max(-1.0, min(1.0, float(R[2, 1])))
    tilt = math.asin(sx)
    if abs(abs(sx) - 1.0) > 1e-6:
        pan = math.atan2(-float(R[0, 1]), float(R[1, 1]))
        roll = math.atan2(-float(R[2, 0]), float(R[2, 2]))
    else:
        pan = math.atan2(float(R[1, 0]), float(R[0, 0]))
        roll = 0.0
    return math.degrees(pan), math.degrees(tilt), math.degrees(roll)


def _pose_to_mat(x: float, y: float, z: float, pan: float, tilt: float, roll: float) -> np.ndarray:
    T = np.eye(4, dtype=np.float64)
    T[:3, :3] = _rot_zxy(pan, tilt, roll)
    T[:3, 3] = [x, y, z]
    return T


def apply_stage_zero_and_nodal_offset(
    raw_pose: Pose6DoF,
    zero_pose: Optional[Pose6DoF],
    rig_offset: RigOffset,
) -> Pose6DoF:
    """Transform tracker pose into stage origin and apply rigid physical offset to mirrorless nodal point."""
    T_raw = _pose_to_mat(
        raw_pose.x, raw_pose.y, raw_pose.z, raw_pose.pan, raw_pose.tilt, raw_pose.roll
    )
    if zero_pose is not None:
        T_zero = _pose_to_mat(
            zero_pose.x, zero_pose.y, zero_pose.z, zero_pose.pan, zero_pose.tilt, zero_pose.roll
        )
        T_stage = np.linalg.inv(T_zero) @ T_raw
    else:
        T_stage = T_raw

    T_rig = _pose_to_mat(
        rig_offset.dx_cm / 100.0,
        rig_offset.dy_cm / 100.0,
        rig_offset.dz_cm / 100.0,
        rig_offset.dpan_deg,
        rig_offset.dtilt_deg,
        rig_offset.droll_deg,
    )
    T_cam = T_stage @ T_rig
    pan, tilt, roll = _mat_to_zxy_deg(T_cam[:3, :3])
    return Pose6DoF(
        x=float(T_cam[0, 3]),
        y=float(T_cam[1, 3]),
        z=float(T_cam[2, 3]),
        pan=pan,
        tilt=tilt,
        roll=roll,
        timestamp_s=raw_pose.timestamp_s,
        source=raw_pose.source,
        quality=raw_pose.quality,
    )
