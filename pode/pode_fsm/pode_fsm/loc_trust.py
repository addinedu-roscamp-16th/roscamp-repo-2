# ---- 시작 자리 확인(G11): 라이다가 지도 벽과 맞는지 점수로 보고, 틀리면 IDLE 전에 멈춘다 ----
# ROS 없이 계산만 한다. 노드 쪽 연결은 loc_trust_ros.py.
from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

START_SUSPECT = "START_POSE_SUSPECT"
START_RECOVERED = "START_POSE_RECOVERED"

Pose = tuple[float, float, float]
Beam = tuple[float, float]  # (거리 m, 라이다 기준 각 rad)


# ---- 설정값 ----
@dataclass(frozen=True)
class TrustParams:
    hit_m: float = 0.08  # 잰 거리와 지도에서 쏜 거리 차가 이만큼 안이면 맞음
    near_min_m: float = 0.20  # 지도 벽이 이보다 가까운 빔은 뺀다(방향 오차에 둔하고 빔 수만 많다)
    use_max_m: float = 1.5  # 지도 벽이 이보다 먼 빔(빈 곳, 먼 곳)은 뺀다
    max_beams: int = 160  # 계산량 때문에 고르게 솎는다
    min_beams: int = 30  # 쓸 빔이 이보다 적으면 판정 못 함 = 통과 아님
    peer_clear_m: float = 0.10  # 다른 로봇 중심에서 이만큼 안의 끝점은 뺀다(지도에 없는 물체)
    threshold: float = 0.60  # 이 점수 이상이면 믿는다
    margin: float = 0.15  # 복구: 1등 자리가 2등 자리보다 이만큼 높아야 고른다
    slot_busy_m: float = 0.13  # 다른 로봇이 이만큼 안에 있는 자리는 후보에서 뺀다(간격 26 cm의 반)
    heading_offsets_deg: tuple[float, ...] = tuple(range(-40, 41, 5))
    xy_offsets_m: tuple[float, ...] = (-0.03, 0.0, 0.03)
    settle_s: float = 2.0  # 입력이 다 온 뒤, 또는 AMCL을 다시 놓은 뒤 기다리는 시간
    recheck_s: float = 1.0  # 의심 중 현재 자세를 다시 재는 간격(운영자가 고치면 풀린다)
    max_recoveries: int = 1  # AMCL을 다시 놓는 횟수 상한


@dataclass(frozen=True)
class Slot:
    name: str
    x: float
    y: float
    yaw: float  # rad


# ---- "P-1:0.12,0.10,90;P-2:..." (각도는 도) ----
def parse_slots(text: str) -> list[Slot]:
    slots = []
    for part in text.split(";"):
        part = part.strip()
        if not part:
            continue
        name, _, nums = part.partition(":")
        x, y, deg = (float(v) for v in nums.split(","))
        slots.append(Slot(name.strip(), x, y, math.radians(deg)))
    return slots


# ---- 벽 거리 지도: 칸마다 가장 가까운 벽 칸까지 거리(m), 지도 밖은 벽으로 본다 ----
class WallMap:
    def __init__(self, dist: list[float], width: int, height: int, resolution: float,
                 origin_x: float, origin_y: float):
        self._dist = dist
        self.width, self.height = width, height
        self.resolution = resolution
        self.origin_x, self.origin_y = origin_x, origin_y

    @classmethod
    def from_occupancy(cls, width: int, height: int, resolution: float, origin_x: float,
                       origin_y: float, data: Sequence[int], work_res: float = 0.01,
                       occupied_min: int = 65) -> WallMap:
        """data는 OccupancyGrid 순서(0행이 y 최소), 값 0~100, 미지 -1. 원점 회전은 0만.
        지도가 work_res보다 촘촘하면 work_res 칸으로 줄인다(칸 안에 벽이 하나라도 있으면 벽)."""
        res = max(resolution, work_res)
        w = max(1, math.ceil(width * resolution / res))
        h = max(1, math.ceil(height * resolution / res))
        far = float(w + h)
        dist = [far] * (w * h)
        for j in range(height):
            row = j * width
            for i in range(width):
                if data[row + i] >= occupied_min:
                    dist[int((j + 0.5) * resolution / res) * w
                         + int((i + 0.5) * resolution / res)] = 0.0
        _chamfer(dist, w, h)
        return cls([d * res for d in dist], w, h, res, origin_x, origin_y)

    @classmethod
    def from_yaml(cls, path: str | Path, work_res: float = 0.01) -> WallMap:
        g = read_map_yaml(path)
        return cls.from_occupancy(g["width"], g["height"], g["resolution"], g["origin_x"],
                                  g["origin_y"], g["data"], work_res)

    def dist(self, x: float, y: float) -> float:
        i = math.floor((x - self.origin_x) / self.resolution)
        j = math.floor((y - self.origin_y) / self.resolution)
        # 지도 밖은 벽: 닫힌 경기장에서 벽 너머에 떨어진 점은 자세가 틀렸다는 뜻이다
        if not (0 <= i < self.width and 0 <= j < self.height):
            return 0.0
        return self._dist[j * self.width + i]

    def cast(self, x: float, y: float, angle: float, max_r: float) -> float:
        """(x, y)에서 angle로 쏜 광선이 벽 칸에 닿는 거리. max_r 안에 없으면 inf."""
        c, s = math.cos(angle), math.sin(angle)
        res = self.resolution
        r = 0.0
        while r < max_r:
            d = self.dist(x + r * c, y + r * s)
            if d < res:
                return r
            r += max(0.9 * d - res, res / 2)  # 거리 변환이 조금 크게 재므로 덜 간다
        return math.inf


def _chamfer(d: list[float], w: int, h: int) -> None:
    """두 번 훑는 거리 변환(칸 단위, 대각 1.414). 제자리에서 고친다."""
    diag = math.sqrt(2.0)
    for j in range(h):
        row = j * w
        for i in range(w):
            k = row + i
            v = d[k]
            if i > 0:
                v = min(v, d[k - 1] + 1.0)
            if j > 0:
                v = min(v, d[k - w] + 1.0)
                if i > 0:
                    v = min(v, d[k - w - 1] + diag)
                if i < w - 1:
                    v = min(v, d[k - w + 1] + diag)
            d[k] = v
    for j in range(h - 1, -1, -1):
        row = j * w
        for i in range(w - 1, -1, -1):
            k = row + i
            v = d[k]
            if i < w - 1:
                v = min(v, d[k + 1] + 1.0)
            if j < h - 1:
                v = min(v, d[k + w] + 1.0)
                if i < w - 1:
                    v = min(v, d[k + w + 1] + diag)
                if i > 0:
                    v = min(v, d[k + w - 1] + diag)
            d[k] = v


# ---- map_server yaml + pgm(P5) 읽기, trinary, 회전 없는 원점 ----
def read_map_yaml(path: str | Path) -> dict:
    path = Path(path)
    meta = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if ":" in line:
            key, _, value = line.partition(":")
            meta[key.strip()] = value.strip()
    origin = [float(v) for v in meta["origin"].strip("[]").split(",")]
    width, height, pixels = _read_pgm(path.parent / meta["image"])
    negate = int(meta.get("negate", "0"))
    occ_t, free_t = float(meta["occupied_thresh"]), float(meta["free_thresh"])
    data = [0] * (width * height)
    for r in range(height):
        j = height - 1 - r  # pgm 첫 줄이 y 최대
        for i in range(width):
            p = pixels[r * width + i]
            occ = p / 255.0 if negate else (255 - p) / 255.0
            data[j * width + i] = 100 if occ > occ_t else (0 if occ < free_t else -1)
    return {"width": width, "height": height, "resolution": float(meta["resolution"]),
            "origin_x": origin[0], "origin_y": origin[1], "data": data}


def _read_pgm(path: Path) -> tuple[int, int, bytes]:
    raw = path.read_bytes()
    fields, pos = [], 0
    while len(fields) < 4:
        while raw[pos:pos + 1].isspace():
            pos += 1
        if raw[pos:pos + 1] == b"#":
            pos = raw.index(b"\n", pos) + 1
            continue
        end = pos
        while not raw[end:end + 1].isspace():
            end += 1
        fields.append(raw[pos:end])
        pos = end
    if fields[0] != b"P5":
        raise ValueError(f"{path}: only binary pgm (P5) is read")
    width, height = int(fields[1]), int(fields[2])
    return width, height, raw[pos + 1:pos + 1 + width * height]


# ---- 쓸 빔 고르기: 반사 없음(inf, nan, range_max 이상)은 뺀다. 고르게 솎는다 ----
def beams_from_scan(ranges: Sequence[float], angle_min: float, angle_increment: float,
                    range_min: float, range_max: float, p: TrustParams) -> list[Beam]:
    step = max(1, math.ceil(len(ranges) / p.max_beams))
    out = []
    for k in range(0, len(ranges), step):
        r = ranges[k]
        if math.isfinite(r) and range_min <= r < range_max:
            out.append((float(r), angle_min + k * angle_increment))
    return out


def laser_pose(base: Pose, mount: Pose) -> Pose:
    x, y, yaw = base
    mx, my, myaw = mount
    c, s = math.cos(yaw), math.sin(yaw)
    return (x + c * mx - s * my, y + s * mx + c * my, yaw + myaw)


# ---- 점수: 지도가 벽을 보는 빔 가운데 잰 거리가 지도 거리와 맞는 비율 ----
# 지도 벽이 near_min_m보다 가깝거나 use_max_m보다 먼 빔, 끝점이 다른 로봇 근처인 빔은 뺀다.
def score(wall_map: WallMap, laser: Pose, beams: Iterable[Beam], p: TrustParams,
          peers: Sequence[tuple[float, float]] = ()) -> tuple[float, int]:
    x, y, yaw = laser
    clear2 = p.peer_clear_m * p.peer_clear_m
    hits = used = 0
    for r, a in beams:
        angle = yaw + a
        expected = wall_map.cast(x, y, angle, p.use_max_m)
        if not (p.near_min_m <= expected <= p.use_max_m):
            continue
        ex, ey = x + r * math.cos(angle), y + r * math.sin(angle)
        if any((ex - px) ** 2 + (ey - py) ** 2 <= clear2 for px, py in peers):
            continue
        used += 1
        hits += abs(r - expected) <= p.hit_m
    return (hits / used if used else 0.0), used


def busy_slots(slots: Sequence[Slot], peers: Sequence[tuple[float, float]],
               busy_m: float) -> set[str]:
    return {s.name for s in slots
            if any(math.hypot(s.x - px, s.y - py) <= busy_m for px, py in peers)}


@dataclass(frozen=True)
class SlotPick:
    slot: str  # 고른 자리, 못 고르면 ""
    pose: Pose | None  # 고른 base 자세
    reason: str
    scores: dict = field(default_factory=dict)  # 자리 이름 -> (점수, base 자세)


# ---- 복구 후보 고르기: 문턱을 넘고 2등보다 margin 이상 높을 때만 ----
# 차지된 자리도 점수는 잰다: 고르지는 않지만 2등 비교에는 넣는다(보고 위치가 틀려 진짜 자리가
# 차지된 것으로 보이면, 같은 스캔의 틀린 자리를 고르지 않게).
def pick_slot(wall_map: WallMap, beams: Sequence[Beam], slots: Sequence[Slot],
              mount: Pose, peers: Sequence[tuple[float, float]], busy: set[str],
              p: TrustParams) -> SlotPick:
    scores = {}
    for s in slots:
        best = (-1.0, None)
        for deg in p.heading_offsets_deg:
            yaw = s.yaw + math.radians(deg)
            for dx in p.xy_offsets_m:
                for dy in p.xy_offsets_m:
                    base = (s.x + dx, s.y + dy, yaw)
                    sc, used = score(wall_map, laser_pose(base, mount), beams, p, peers)
                    if used >= p.min_beams and sc > best[0]:
                        best = (sc, base)
        scores[s.name] = best
    ranked = sorted(scores.items(), key=lambda kv: -kv[1][0])
    text = " ".join(f"{n}={v[0]:.2f}{' busy' if n in busy else ''}" for n, v in ranked)
    if not ranked:
        return SlotPick("", None, "no slot to try", scores)
    name, (top, pose) = ranked[0]
    second = ranked[1][1][0] if len(ranked) > 1 else 0.0
    if name in busy:
        return SlotPick("", None, f"best slot {name} is taken by another robot ({text})", scores)
    if pose is None or top < p.threshold:
        return SlotPick("", None, f"no slot above {p.threshold:.2f} ({text})", scores)
    if top - second < p.margin:
        return SlotPick("", None, f"ambiguous, margin {top - second:.2f} < {p.margin:.2f}"
                                  f" ({text})", scores)
    return SlotPick(name, pose, f"best {name} ({text})", scores)


# ---- 시작 확인 상태 기계 ----
@dataclass(frozen=True)
class InitialPose:
    x: float
    y: float
    yaw: float
    slot: str


@dataclass(frozen=True)
class Log:
    level: str  # "info" | "warn"
    text: str


WAIT, SETTLE, TRUSTED, SUSPECT, REINIT = "wait", "settle", "trusted", "suspect", "reinit"


class StartCheck:
    """켜져 있으면 처음부터 hold. 믿을 만하다고 한 번 판정하면 이 부팅 동안 다시 막지 않는다."""

    def __init__(self, p: TrustParams, slots: Sequence[Slot], recover: bool = True):
        self.p = p
        self.slots = list(slots)
        self.recover = recover
        self.phase = WAIT
        self.note = ""  # 막고 있는 동안 RobotState.detail에 싣는 글
        self.recoveries = 0
        self.last_score: float | None = None
        self._since = 0.0
        self._next_check = 0.0
        self._picked = False

    @property
    def hold(self) -> bool:
        return self.phase != TRUSTED

    def reinit_sent(self, now: float) -> None:
        """initialpose를 실제로 보낸 시각. settle_s는 여기서부터 센다."""
        if self.phase == REINIT:
            self._since = now

    def step(self, now: float, base: Pose | None, beams: Sequence[Beam] | None,
             wall_map: WallMap | None, mount: Pose | None,
             peers: Sequence[tuple[float, float]] = ()) -> list:
        if self.phase == TRUSTED:
            return []
        if base is None or beams is None or wall_map is None or mount is None:
            if self.phase == SETTLE:
                self.phase = WAIT
            return []
        if self.phase == WAIT:
            self.phase, self._since = SETTLE, now
            return []
        if self.phase in (SETTLE, REINIT) and now - self._since < self.p.settle_s:
            return []
        if self.phase == SUSPECT and now < self._next_check:
            return []
        sc, used = score(wall_map, laser_pose(base, mount), beams, self.p, peers)
        self.last_score = sc
        where = f"({base[0]:.2f}, {base[1]:.2f}, {math.degrees(base[2]):.0f} deg)"
        if used >= self.p.min_beams and sc >= self.p.threshold:
            out = [Log("info", f"start pose trusted: score {sc:.2f} over {used} beams at {where}")]
            if self.phase == REINIT or self.recoveries:
                out.append(Log("info", f"{START_RECOVERED} score={sc:.2f} at {where}"))
            self.phase, self.note = TRUSTED, ""
            return out
        out = []
        if self.phase != SUSPECT:
            why = (f"only {used} beams" if used < self.p.min_beams
                   else f"score={sc:.2f}<{self.p.threshold:.2f}")
            self.note = f"{START_SUSPECT} {why} at {where}"
            out.append(Log("warn", f"{self.note}; stays LOCALIZING, no goals"))
        self.phase, self._next_check = SUSPECT, now + self.p.recheck_s
        if self.recover and not self._picked and self.recoveries < self.p.max_recoveries:
            self._picked = True
            busy = busy_slots(self.slots, peers, self.p.slot_busy_m)
            pick = pick_slot(wall_map, beams, self.slots, mount, peers, busy, self.p)
            busy_text = f", busy {sorted(busy)}" if busy else ""
            if pick.slot:
                self.recoveries += 1
                self._picked = False  # 다시 놓은 뒤에도 틀리면 남은 횟수 안에서 다시 고른다
                self.phase, self._since = REINIT, now
                out.append(Log("warn", f"start pose recovery: AMCL set to {pick.slot} "
                                       f"({pick.pose[0]:.2f}, {pick.pose[1]:.2f}, "
                                       f"{math.degrees(pick.pose[2]):.0f} deg), "
                                       f"{pick.reason}{busy_text}"))
                out.append(InitialPose(*pick.pose, pick.slot))
            else:
                out.append(Log("warn", f"start pose recovery refused: {pick.reason}{busy_text};"
                                       f" stays stopped, operator must place it"))
        return out
