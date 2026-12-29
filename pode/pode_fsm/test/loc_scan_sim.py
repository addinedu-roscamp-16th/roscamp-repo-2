"""시작 자리 시험용 가짜 라이다: 지도 칸과 다른 로봇(원)을 광선으로 쏘아 거리를 만든다."""
import math
import random

from pode_fsm.loc_trust import laser_pose, read_map_yaml

# Gazebo 라이다(tools/real_pode/scan_info.py GAZEBO_SCAN)와 같은 모양
BEAMS, RANGE_MIN, RANGE_MAX = 640, 0.05, 12.0
ANGLE_MIN, ANGLE_INC = -math.pi, 2 * math.pi / BEAMS
MOUNT = (-0.017, 0.0, 0.0)  # pinky_description rplidar_mount (base_link 기준 x)
ROBOT_R = 0.06  # 다른 로봇 몸통 반지름(추정)


class RayMap:
    def __init__(self, grid: dict):
        self.g = grid

    @classmethod
    def from_yaml(cls, path):
        return cls(read_map_yaml(path))

    def occupied(self, x, y) -> bool:
        g = self.g
        i = math.floor((x - g["origin_x"]) / g["resolution"])
        j = math.floor((y - g["origin_y"]) / g["resolution"])
        if not (0 <= i < g["width"] and 0 <= j < g["height"]):
            return True
        return g["data"][j * g["width"] + i] >= 65


def cast(ray_map: RayMap, base, peers=(), noise=0.0, scale=1.0, seed=0, mount=MOUNT):
    """base 자세의 로봇이 보는 거리 목록. peers는 다른 로봇 중심 (x, y)."""
    rnd = random.Random(seed)
    lx, ly, lyaw = laser_pose(base, mount)
    step = ray_map.g["resolution"] / 2
    out = []
    for k in range(BEAMS):
        a = lyaw + ANGLE_MIN + k * ANGLE_INC
        c, s = math.cos(a), math.sin(a)
        hit = math.inf
        for px, py in peers:
            # 광선과 원의 첫 교점
            fx, fy = lx - px, ly - py
            b = fx * c + fy * s
            disc = b * b - (fx * fx + fy * fy - ROBOT_R * ROBOT_R)
            if disc >= 0:
                t = -b - math.sqrt(disc)
                if t > 0:
                    hit = min(hit, t)
        r = RANGE_MIN
        while r < min(hit, RANGE_MAX):
            if ray_map.occupied(lx + r * c, ly + r * s):
                hit = r
                break
            r += step
        if hit >= RANGE_MAX:
            out.append(math.inf)
        else:
            out.append(hit * scale + rnd.gauss(0.0, noise))
    return out
