"""여러 물체 추적: 검출 자리(odom 틀)를 물체마다 등속 칼만 필터로 이어 속도와 2초 뒤 자리를 낸다 (ROS 없이 돈다).

출처: 작업 폴더의 `pinky_dynamic_v424.py`(v424)
- `_kalman_tracker`의 `CVKalman`(등속 칼만 필터)과 그 상수: 가속 표준편차 0.15 m/s², 처음 속도 표준편차 0.20 m/s,
  MAX_AGE 0.5 s, RESET_GAP 0.5 s, MIN_SAMPLES 5, MIN_DURATION 0.3 s, GATE 9.21(2차원 마할라노비스 제곱).
- `_trajectory_predictor_v416`(v416)의 등속 예측 `predict`: 지평 2.0 s, 간격 0.1 s, 측정 시각에서 지난 시간(age)만큼 앞으로.
가져오지 않은 것: 바퀴 명령, 길 계획, 절대 토픽 이름(`/human_tracking/...`), ROS 노드 부분.
바꾼 것:
- 물체 하나가 아니라 여럿을 따른다. 프레임마다 검출을 추적에 짝짓는다(종류가 어긋나지 않고 게이트 안인 짝 가운데
  가장 많이 잇고, 그다음 마할라노비스 비용 합이 가장 작게. 헝가리안). 짝이 없는 검출은 새 추적, `reset_gap_s` 넘게 못 본 추적은 버린다.
- 종류(YOLO 이름표)는 프레임마다 빠질 수 있어 추적을 끊지 않는다. 이름표 없는 라이다 덩어리(unknown)는 어느 추적과도
  짝지을 수 있고, 추적의 종류는 지난 `label_hold_s` 동안 `label_min`번 이상 붙은 이름표 가운데 가장 많은 것이다.
- 시각은 나노초 정수 대신 초(float)로 받는다.
- 측정 표준편차 기본값을 0.01 m(출처에 "provisional"로 적힘)에서 0.05 m로 바꿨다. 검출 자리는 라이다 덩어리의
  가장 가까운 점이라 걸음마다 몇 cm 흔들리고, 0.01이면 게이트 9.21에 자주 걸려 같은 사람이 새 추적으로 갈린다.
- REJECT(게이트 밖)인 검출은 그 추적을 바꾸지 않고(출처와 같음), 다른 추적과도 짝이 없으면 새 추적이 된다.
"""

import math
from collections import Counter
from dataclasses import dataclass

import numpy as np

UNKNOWN = "unknown"   # YOLO 이름표와 짝이 없는 라이다 덩어리


@dataclass(frozen=True)
class TrackParams:
    measurement_std: float = 0.05     # m (출처 0.01, 위 "바꾼 것")
    accel_std: float = 0.15           # m/s²
    initial_velocity_std: float = 0.20  # m/s
    max_age_s: float = 0.5            # 마지막 측정이 이보다 오래되면 유효하지 않음
    reset_gap_s: float = 0.5          # 이보다 오래 못 보면 추적을 버림
    min_samples: int = 5
    min_duration_s: float = 0.3
    gate: float = 9.21
    horizon_s: float = 2.0
    step_s: float = 0.1
    label_hold_s: float = 1.0         # 이름표를 이만큼 기억한다
    label_min: int = 2                # 그 사이 이만큼 붙어야 그 종류로 본다
    label_cost: float = 1.0           # 종류가 다른 짝(한쪽이 unknown)에 더하는 비용


class CVKalman:
    """상태 (x, y, vx, vy). 출처 `CVKalman`과 같은 식이고, 시각만 초로 받는다."""

    H = np.array([[1., 0., 0., 0.], [0., 1., 0., 0.]])

    def __init__(self, p: TrackParams):
        self.p = p
        self.x = self.P = self.stamp = self.start = None
        self.samples = 0
        self.R = np.eye(2) * p.measurement_std ** 2

    def initialize(self, z, stamp):
        p = self.p
        self.x = np.array([z[0], z[1], 0., 0.])
        self.P = np.diag([p.measurement_std ** 2] * 2 + [p.initial_velocity_std ** 2] * 2)
        self.stamp = self.start = stamp
        self.samples = 1

    def _predict(self, z, stamp):
        dt = stamp - self.stamp
        F = np.eye(4)
        F[0, 2] = F[1, 3] = dt
        G = np.array([[dt * dt / 2, 0.], [0., dt * dt / 2], [dt, 0.], [0., dt]])
        Q = self.p.accel_std ** 2 * (G @ G.T)
        xp = F @ self.x
        Pp = F @ self.P @ F.T + Q
        residual = np.asarray(z, dtype=float) - self.H @ xp
        S = self.H @ Pp @ self.H.T + self.R
        d2 = float(residual @ np.linalg.solve(S, residual))
        return xp, Pp, residual, S, d2

    def distance(self, z, stamp):
        """짝짓기 비용: 이 시각으로 예측한 자리와 z의 마할라노비스 제곱. 시각이 앞서지 않으면 inf."""
        if self.x is None or stamp <= self.stamp:
            return math.inf
        return self._predict(z, stamp)[4]

    def update(self, z, stamp):
        if self.x is None:
            self.initialize(z, stamp)
            return "INIT", 0., 0.
        dt = stamp - self.stamp
        if dt <= 0:
            return "OLD", dt, 0.
        if dt > self.p.reset_gap_s:
            self.initialize(z, stamp)
            return "RESET", dt, 0.
        xp, Pp, residual, S, d2 = self._predict(z, stamp)
        if d2 > self.p.gate:
            return "REJECT", dt, d2   # 마지막으로 받은 상태와 시각을 그대로 둔다
        K = np.linalg.solve(S, self.H @ Pp).T
        self.x = xp + K @ residual
        A = np.eye(4) - K @ self.H
        self.P = A @ Pp @ A.T + K @ self.R @ K.T
        self.P = (self.P + self.P.T) / 2
        self.stamp = stamp
        self.samples += 1
        return "UPDATE", dt, d2

    @property
    def ready(self):
        return (self.samples >= self.p.min_samples
                and self.stamp - self.start >= self.p.min_duration_s)


def predict(x, y, vx, vy, age, p: TrackParams):
    """출처 v416 `predict`: 측정 뒤 age초가 지난 지금부터 지평까지 간격마다 등속 자리."""
    return [(x + vx * (age + i * p.step_s), y + vy * (age + i * p.step_s))
            for i in range(round(p.horizon_s / p.step_s) + 1)]


FAR = 1e6   # 게이트 밖 · 종류 다름. 게이트 안 비용(9.21 이하)을 모두 더해도 이보다 작다


def _hungarian(a):
    """행 수 <= 열 수인 비용 표의 최소 합 할당(헝가리안, O(n²m)). {행: 열}."""
    n, m = len(a), len(a[0])
    u, v, p, way = [0.0] * (n + 1), [0.0] * (m + 1), [0] * (m + 1), [0] * (m + 1)
    for i in range(1, n + 1):
        p[0], j0 = i, 0
        minv, used = [math.inf] * (m + 1), [False] * (m + 1)
        while True:
            used[j0] = True
            i0, delta, j1 = p[j0], math.inf, 0
            for j in range(1, m + 1):
                if not used[j]:
                    cur = a[i0 - 1][j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j], way[j] = cur, j0
                    if minv[j] < delta:
                        delta, j1 = minv[j], j
            for j in range(m + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while j0:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
    return {p[j] - 1: j - 1 for j in range(1, m + 1) if p[j]}


def assign(cost):
    """비용 표(행 = 추적, 열 = 검출) → FAR가 아닌 짝 [(행, 열)]. 짝 수를 먼저 늘리고 그다음 합을 줄인다."""
    if not cost or not cost[0]:
        return []
    if len(cost) <= len(cost[0]):
        pairs = _hungarian(cost).items()
    else:
        pairs = ((r, c) for c, r in _hungarian([list(col) for col in zip(*cost, strict=True)]).items())
    return sorted((r, c) for r, c in pairs if cost[r][c] < FAR)


class Track:
    def __init__(self, track_id, kind, z, stamp, p):
        self.id, self.p, self.labels = track_id, p, []
        self.kf = CVKalman(p)
        self.kf.initialize(z, stamp)
        self.label(kind, stamp)

    def label(self, kind, stamp):
        """이번 프레임의 이름표를 더하고 추적의 종류를 다시 정한다."""
        self.labels = [(at, k) for at, k in self.labels if stamp - at <= self.p.label_hold_s]
        self.labels.append((stamp, kind))
        top = Counter(k for _, k in self.labels if k != UNKNOWN).most_common(1)
        # 막 생긴 추적은 잰 수가 label_min보다 적으므로 모두 같은 이름표면 그 종류로 본다
        enough = min(self.p.label_min, len(self.labels))
        self.kind = top[0][0] if top and top[0][1] >= enough else UNKNOWN


class Tracker:
    """프레임(한 스캔의 검출 묶음)을 받아 추적을 잇는다. 자리는 odom 틀, 시각은 초."""

    def __init__(self, params: TrackParams | None = None):
        self.p = params or TrackParams()
        self.tracks = []
        self.next_id = 1

    def prune(self, now):
        self.tracks = [t for t in self.tracks if now - t.kf.stamp <= self.p.reset_gap_s]

    def update(self, stamp, detections):
        """detections: [(종류, x, y)] (odom 틀). 종류가 어긋나지 않고 게이트 안인 짝 가운데, 가장 많이 잇고 비용 합이 가장 작게."""
        self.prune(stamp)
        cost = [[FAR] * len(detections) for _ in self.tracks]
        for ti, t in enumerate(self.tracks):
            for di, (kind, x, y) in enumerate(detections):
                if t.kind == kind or UNKNOWN in (t.kind, kind):
                    d2 = t.kf.distance((x, y), stamp)
                    if d2 <= self.p.gate:
                        cost[ti][di] = d2 + (0.0 if t.kind == kind else self.p.label_cost)
        used = set()
        for ti, di in assign(cost):
            used.add(di)
            kind, x, y = detections[di]
            self.tracks[ti].kf.update((x, y), stamp)
            self.tracks[ti].label(kind, stamp)
        for di, (kind, x, y) in enumerate(detections):
            if di not in used:
                self.tracks.append(Track(self.next_id, kind, (x, y), stamp, self.p))
                self.next_id += 1

    def snapshot(self, now):
        """지금(now) 남은 추적. x · y · vx · vy는 마지막 측정 시각의 추정, x2 · y2는 지금부터 지평 뒤 자리."""
        self.prune(now)
        out = []
        for t in self.tracks:
            x, y, vx, vy = (float(v) for v in t.kf.x)
            age = now - t.kf.stamp
            x2, y2 = predict(x, y, vx, vy, age, self.p)[-1]
            out.append({"id": t.id, "kind": t.kind, "x": x, "y": y, "vx": vx, "vy": vy,
                        "speed": math.hypot(vx, vy), "x2": x2, "y2": y2,
                        "valid": bool(t.kf.ready and 0.0 <= age <= self.p.max_age_s),
                        "age_s": age, "samples": t.kf.samples})
        return out


def moved(entries, tx, ty, yaw):
    """추적 목록을 다른 틀로: 자리는 돌리고 옮기고, 속도는 돌리기만 한다."""
    c, s = math.cos(yaw), math.sin(yaw)
    out = []
    for e in entries:
        e = dict(e)
        for kx, ky in (("x", "y"), ("x2", "y2")):
            e[kx], e[ky] = tx + c * e[kx] - s * e[ky], ty + s * e[kx] + c * e[ky]
        e["vx"], e["vy"] = c * e["vx"] - s * e["vy"], s * e["vx"] + c * e["vy"]
        out.append(e)
    return out
