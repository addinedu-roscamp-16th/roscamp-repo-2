"""도킹 시험 도우미. ROS 없이 돈다.

Sim: 로봇을 명령대로 움직이고(바퀴 미끄럼 없음, 지연 없음) 카메라가 볼 마커 자세를 만든다.
카메라 좌표는 지금 도킹 코드의 약속을 따른다:
z 앞, lateral(-x) 오른쪽 +, heading은 wall_yaw = yaw - h.
"""
import math
import sys
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]
REPO = PKG.parents[1]
sys.path.insert(0, str(PKG))

from pode_dock import fsm as F  # noqa: E402
from pode_dock import geometry as g  # noqa: E402
from pode_dock.params import DockParams  # noqa: E402

CONTRACT = REPO / "interfaces" / "fleet_interfaces" / "contract.yaml"
DT = 0.05
FOV = math.radians(35)


def make_pose(marker_id, forward, lateral, heading_rad):
    """지금 코드 값(앞 거리, lateral, heading)이 되는 카메라 자세. 쿼터니언은 카메라 y축 회전."""
    theta = math.pi - heading_rad
    return g.MarkerPose(marker_id, -lateral, 0.0, forward,
                        0.0, math.sin(theta / 2), 0.0, math.cos(theta / 2))


class Marker:
    def __init__(self, marker_id, x, y, facing_yaw):
        """facing_yaw: 마커 면이 바라보는 방향(로봇은 그 반대 방향을 보며 다가간다)."""
        self.id, self.x, self.y, self.facing = marker_id, x, y, facing_yaw


class Sim:
    def __init__(self, markers, x=0.0, y=0.0, yaw=0.0, params=None, dock_id="WORK", t0=100.0):
        self.markers = list(markers)
        self.x, self.y, self.yaw = x, y, yaw
        self.v = self.w = 0.0
        self.t = t0
        self.p = params or DockParams()
        self.fsm = F.DockFsm(self.p, dock_id, t0)
        self.camera_on = True
        self.odom_on = True
        self._odom = None
        self._frame = None
        self.log = []          # (t, phase, cmd)
        self.min_forward = math.inf

    def visible(self):
        out = []
        for m in self.markers:
            dx, dy = m.x - self.x, m.y - self.y
            fwd = math.cos(self.yaw) * dx + math.sin(self.yaw) * dy
            left = -math.sin(self.yaw) * dx + math.cos(self.yaw) * dy
            h = g.wrap(self.yaw - (m.facing + math.pi))
            if fwd > 0.03 and abs(math.atan2(left, fwd)) < FOV and abs(h) < math.radians(60):
                out.append(make_pose(m.id, fwd, -left, h))
        return tuple(out)

    def tick(self, cancel=False):
        if self.odom_on:
            self._odom = F.Odom(self.t, self.x, self.y, self.yaw, self.v, self.w)
        if self.camera_on:
            self._frame = F.Frame(self.t, self.visible())
            for pose in self._frame.markers:
                self.min_forward = min(self.min_forward, pose.z)
        step = self.fsm.step(self.t, self._odom, self._frame, cancel)
        self.log.append((self.t, step.phase, step.cmd))
        if step.cmd is not None:
            self.v, self.w = step.cmd.v, step.cmd.w
        self.x += self.v * math.cos(self.yaw) * DT
        self.y += self.v * math.sin(self.yaw) * DT
        self.yaw = g.wrap(self.yaw + self.w * DT)
        self.t += DT
        return step

    def run(self, seconds=200.0, cancel_at=None):
        end = self.t + seconds
        while self.t < end:
            cancel = cancel_at is not None and self.t >= cancel_at
            step = self.tick(cancel)
            if step.result is not None:
                return step.result
        return None

    def phases(self):
        out = []
        for _, phase, _ in self.log:
            if not out or out[-1] != phase:
                out.append(phase)
        return out

    def forward_to(self, marker_id):
        m = next(m for m in self.markers if m.id == marker_id)
        dx, dy = m.x - self.x, m.y - self.y
        return math.cos(self.yaw) * dx + math.sin(self.yaw) * dy


def facing_marker(marker_id, forward, heading_deg=0.0, left_offset=0.0):
    """마커(원점, 면은 -x 방향)를 보는 로봇.

    heading_deg만큼 반시계로 돌아 있고, left_offset만큼 왼쪽.
    """
    marker = Marker(marker_id, 0.0, 0.0, math.pi)
    h = math.radians(heading_deg)
    yaw = h   # 벽 수직 방향(0) + h
    x = -forward * math.cos(yaw)
    y = -forward * math.sin(yaw) + left_offset
    return marker, x, y, yaw
